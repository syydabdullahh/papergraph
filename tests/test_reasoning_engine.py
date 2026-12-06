"""Check each approved rule using synthetic and validated OpenAlex graphs."""

import json
import unittest
from dataclasses import replace
from itertools import pairwise
from pathlib import Path

import networkx as nx

from src.graph_schema import GraphValidationError
from src.knowledge_graph import (
    build_graph,
    graph_json,
    load_graph,
    resolve_pointer,
    sha256_bytes,
)
from src.reasoning_engine import (
    RULES,
    AssertedFact,
    CitationVerification,
    Inference,
    ReasoningEngine,
    verify_citation_result,
    verify_inference,
)
from src.run_reasoning import CLEANED_PATH, GRAPH_PATH, real_examples

ROOT = Path(__file__).resolve().parents[1]
OA = "https://openalex.org/"
P1, P2, P3, P4 = (OA + f"W{i}" for i in range(1, 5))
A1, A2, A3 = (OA + f"A{i}" for i in range(1, 4))
I1, I2, I3 = (OA + f"I{i}" for i in range(1, 4))
T1, T2 = OA + "T1", OA + "T2"
SUB1, SUB2 = (OA + f"subfields/{i}" for i in (1, 2))
FIELD, DOMAIN = OA + "fields/1", OA + "domains/1"
RESEARCH_PAPER, WORK, ENTITY = (("class", name) for name in ("ResearchPaper", "Work", "Entity"))


def author(key=None, *institutions):
    return {"id": key, "name": "Same label", "institutions": [
        {"id": institution, "name": "Institution"} for institution in institutions
    ]}


def topic(key=T1, subfield=SUB1):
    return {
        "id": key, "name": "Topic",
        "subfield": {"id": subfield, "name": "Subfield"} if subfield else None,
        "field": {"id": FIELD, "name": "Field"},
        "domain": {"id": DOMAIN, "name": "Domain"},
    }


def paper(key, *, citations=(), authors=(), topics=(), keywords=()):
    return {
        "id": key, "type": "article", "title": key, "authors": list(authors), "topics": list(topics),
        "keywords": list(keywords), "publication_sources": [], "referenced_work_ids": list(citations),
    }


def fixture(*rows):
    data = json.dumps(rows).encode()
    return build_graph(list(rows), sha256_bytes(data))


def arguments(result):
    return {item.arguments for item in result.conclusions}


def citation_claim(graph, *path):
    proof = tuple(
        AssertedFact(source, "CITES", target, tuple(sorted(graph.edges[source, target, "CITES"]["evidence"])))
        for source, target in pairwise(path)
    )
    predicate, limits = RULES["R6"]
    return Inference("R6", predicate, (path[0], path[-1]), (proof,), limits,
                     graph.nodes[path[-1]]["collection_role"] == "external_stub")


class RuleTests(unittest.TestCase):
    def setUp(self):
        self.graph = fixture(
            paper(P1, citations=(P2, P4), authors=(author(A1, I1), author(A2, I1), author(None, I2)),
                  topics=(topic(), topic(T2, SUB2))),
            paper(P2, citations=(P3, P4), authors=(author(A1, I3), author(A3))),
            paper(P3),
        )
        self.engine = ReasoningEngine(self.graph)

    def test_r1_direct_and_transitive_superclasses_are_strict(self):
        result = self.engine.subclass_ancestors(RESEARCH_PAPER)
        self.assertEqual(arguments(result), {(RESEARCH_PAPER, WORK), (RESEARCH_PAPER, ENTITY)})
        self.assertEqual(self.engine.subclass_ancestors(ENTITY).conclusions, ())
        transitive = next(item for item in result.conclusions if item.arguments[-1] == ENTITY)
        self.assertEqual([fact.target for fact in transitive.proofs[0]], [WORK, ENTITY])
        self.assertFalse(self.graph.has_edge(RESEARCH_PAPER, ENTITY, "IS_A"))

    def test_r1_rejects_cycle_and_wrong_class_family(self):
        for parent, message in ((RESEARCH_PAPER, "cycle"), (("class", "Author"), "subclass declaration")):
            self.graph.add_edge(WORK, parent, key="IS_A", evidence=[])
            with self.subTest(parent=parent), self.assertRaisesRegex(GraphValidationError, message):
                ReasoningEngine(self.graph)
            self.graph.remove_edge(WORK, parent, "IS_A")

    def test_r2_inherits_membership_without_reversing_or_copying_direct_type(self):
        inherited = self.engine.inherited_classes(P1)
        self.assertEqual(arguments(inherited), {(P1, WORK), (P1, ENTITY)})
        self.assertEqual(arguments(self.engine.inherited_classes(P4)), {(P4, ENTITY)})
        self.assertFalse(self.graph.has_edge(P1, WORK, "INSTANCE_OF"))
        self.assertNotIn((P4, RESEARCH_PAPER), arguments(self.engine.inherited_classes(P4)))
        self.graph.add_edge(P1, ("class", "Author"), key="INSTANCE_OF", evidence=["openalex:/0"])
        with self.assertRaisesRegex(GraphValidationError, "invalid direct class membership"):
            ReasoningEngine(self.graph)

    def test_r3_taxonomy_walk_stops_at_domain_and_does_not_inherit_types(self):
        self.assertEqual(arguments(self.engine.broader_taxonomy(T1)), {(T1, SUB1), (T1, FIELD), (T1, DOMAIN)})
        self.assertEqual(self.engine.broader_taxonomy(DOMAIN).conclusions, ())
        self.assertNotIn((T1, ("class", "Field")), arguments(self.engine.inherited_classes(T1)))

    def test_r3_missing_and_disputed_parents_are_not_crossed(self):
        graph = fixture(paper(P1, topics=(topic(), topic(T2, None))), paper(P2, topics=(topic(T1, SUB2),)))
        engine = ReasoningEngine(graph)
        self.assertTrue(any(row["kind"] == "taxonomy_parent" for row in graph.graph["conflicts"]))
        for concept in (T1, T2):
            with self.subTest(concept=concept):
                self.assertEqual(engine.broader_taxonomy(concept).conclusions, ())
        self.assertEqual(engine.indexed_categories(P1).conclusions, ())

    def test_r4_joins_topic_chains_and_keeps_each_proof_for_one_category(self):
        result = self.engine.indexed_categories(P1)
        self.assertEqual(arguments(result), {(P1, SUB1), (P1, SUB2), (P1, FIELD), (P1, DOMAIN)})
        domain = next(item for item in result.conclusions if item.arguments[-1] == DOMAIN)
        self.assertEqual(len(domain.proofs), 2)
        self.assertEqual({proof[0].target for proof in domain.proofs}, {T1, T2})
        self.assertEqual(self.engine.indexed_categories(P3).conclusions, ())
        self.assertFalse(self.graph.has_edge(P1, DOMAIN, "HAS_TOPIC"))

    def test_r5_credits_resolved_ids_only_and_stays_on_the_paper(self):
        self.assertEqual(arguments(self.engine.credited_authors(P1)), {(P1, A1), (P1, A2)})
        self.assertEqual(arguments(self.engine.credited_authors(P2)), {(P2, A1), (P2, A3)})
        self.assertEqual(self.engine.credited_authors(P3).conclusions, ())
        graph = fixture(paper(P1, authors=(author(),)), paper(P2, authors=(author(),)))
        engine = ReasoningEngine(graph)
        self.assertEqual(engine.credited_authors(P1).conclusions, ())
        self.assertEqual(engine.credited_authors(P2).conclusions, ())

    def test_r7_institutions_are_scoped_and_an_unresolved_credit_can_supply_evidence(self):
        result = self.engine.represented_institutions(P1)
        self.assertEqual(arguments(result), {(I1, P1), (I2, P1)})
        self.assertEqual(len(next(item for item in result.conclusions if item.subject == I1).proofs), 2)
        unresolved = next(item for item in result.conclusions if item.subject == I2)
        self.assertEqual(unresolved.proofs[0][0].target, ("authorship", P1, "row", 2))
        self.assertEqual(arguments(self.engine.represented_institutions(P2)), {(I3, P2)})
        self.assertEqual(self.engine.represented_institutions(P3).conclusions, ())

    def test_r8_symmetric_distinct_coauthors_are_bound_to_one_paper(self):
        result = self.engine.coauthors(P1, A1)
        self.assertEqual(arguments(result), {(A1, A2, P1)})
        self.assertEqual(result, self.engine.coauthors(P1, A2))
        self.assertEqual(self.engine.coauthors(P1, A3).conclusions, ())
        self.assertEqual(arguments(self.engine.coauthors(P2, A1)), {(A1, A3, P2)})

    def test_r8_reports_work_and_result_limits(self):
        graph = fixture(paper(P1, authors=(author(A1), author(A2), author(A3))))
        engine = ReasoningEngine(graph)
        self.assertEqual(engine.coauthors(P1, A1, edge_limit=1).stop_reasons, ("edge_limit",))
        result = engine.coauthors(P1, A1, result_limit=1)
        self.assertEqual(result.stop_reasons, ("result_limit",))
        self.assertEqual(arguments(result), {(A1, A2, P1)})

    def test_r9_symmetric_sharing_uses_both_direct_citations_and_distinct_papers(self):
        result = self.engine.shared_references(P1, P2)
        self.assertEqual(arguments(result), {(P1, P2, P4)})
        self.assertEqual(result, self.engine.shared_references(P2, P1))
        self.assertEqual(self.engine.shared_references(P1, P1).conclusions, ())
        self.assertEqual(self.engine.shared_references(P1, P3).conclusions, ())
        self.assertNotIn((P1, P2, P3), arguments(result))  # P1 reaches P3 only indirectly.

    def test_r9_internal_and_external_common_targets_and_budget(self):
        seed, other, internal, external = P1, P2, P3, P4
        engine = ReasoningEngine(fixture(
            paper(seed, citations=(external, internal)), paper(other, citations=(internal, external)), paper(internal),
        ))
        self.assertEqual(arguments(engine.shared_references(seed, other)), {
            (seed, other, internal), (seed, other, external),
        })
        self.assertEqual(engine.shared_references(seed, other, edge_limit=1).stop_reasons, ("edge_limit",))
        self.assertEqual(engine.shared_references(seed, other, result_limit=1).stop_reasons, ("result_limit",))

    def test_wrong_query_types_and_missing_identifiers_raise_actionable_errors(self):
        for operation, key in (
            (self.engine.subclass_ancestors, T1), (self.engine.inherited_classes, ENTITY),
            (self.engine.broader_taxonomy, WORK), (self.engine.indexed_categories, P4),
            (self.engine.credited_authors, A1), (self.engine.represented_institutions, OA + "W99"),
            (self.engine.citation_reachability, ["class", "Work"]),
        ):
            with self.subTest(operation=operation.__name__), self.assertRaises(GraphValidationError):
                operation(key)
        with self.assertRaises(GraphValidationError):
            self.engine.coauthors(P1, ("authorship", P1, "row", 2))
        with self.assertRaises(GraphValidationError):
            self.engine.shared_references(P1, P4)

    def test_graph_is_immutable_and_no_method_or_affiliation_claims_are_invented(self):
        graph = fixture(
            paper(P1, authors=(author(A1, I1), author(A2)), topics=(topic(),),
                  keywords=({"id": OA + "keywords/method", "name": "method"},), citations=(P2, P4)),
            paper(P2, citations=(P4,)),
        )
        engine = ReasoningEngine(graph)
        before = graph_json(graph)
        results = (
            engine.subclass_ancestors(RESEARCH_PAPER), engine.inherited_classes(P1), engine.broader_taxonomy(T1),
            engine.indexed_categories(P1), engine.credited_authors(P1), engine.citation_reachability(P1),
            engine.represented_institutions(P1), engine.coauthors(P1, A1), engine.shared_references(P1, P2),
        )
        for result in results:
            for conclusion in result.conclusions:
                verify_inference(graph, conclusion)
                self.assertIn(conclusion.predicate, {predicate for predicate, _ in RULES.values()})
        self.assertFalse(graph.has_edge(A1, I1))
        self.assertFalse(any(key == "USES_METHOD" for _, _, key in graph.edges(keys=True)))
        self.assertEqual(graph_json(graph), before)

    def test_verifier_rejects_a_forged_conclusion_wrong_order_and_missing_provenance(self):
        result = self.engine.credited_authors(P1).conclusions[0]
        original = result.proofs[0]
        for altered in (
            replace(result, arguments=(P2, A1)),
            replace(result, proofs=(original[::-1],)),
            replace(result, proofs=((replace(original[0], evidence=()), original[1]),)),
        ):
            with self.subTest(altered=altered), self.assertRaises(GraphValidationError):
                verify_inference(self.graph, altered)


class CitationTests(unittest.TestCase):
    def test_r6_verifier_rejects_a_valid_longer_path_without_supplied_alternatives(self):
        graph = fixture(paper(P1, citations=(P2, P3)), paper(P2, citations=(P3,)))
        claim = citation_claim(graph, P1, P2, P3)
        with self.assertRaisesRegex(GraphValidationError, "shortest canonical path in the graph"):
            verify_inference(graph, claim)

    def test_r6_verifier_rejects_a_valid_wrong_tie_break_without_supplied_alternatives(self):
        graph = fixture(paper(P1, citations=(P3, P2)), paper(P2, citations=(P4,)), paper(P3, citations=(P4,)))
        with self.assertRaisesRegex(GraphValidationError, "shortest canonical path in the graph"):
            verify_inference(graph, citation_claim(graph, P1, P3, P4))
        self.assertEqual(verify_inference(graph, citation_claim(graph, P1, P2, P4)),
                         CitationVerification(True, 3))

    def test_r6_verifier_rejects_out_of_scope_primary_and_alternative_proofs(self):
        chain = [OA + f"W{i}" for i in range(10, 17)]
        graph = fixture(*(paper(source, citations=(target,)) for source, target in pairwise(chain)))
        with self.assertRaisesRegex(GraphValidationError, "exceeds depth limit 5"):
            verify_inference(graph, citation_claim(graph, *chain))
        five = citation_claim(graph, *chain[:-1])
        self.assertEqual(verify_inference(graph, five), CitationVerification(True, 5))
        with self.assertRaisesRegex(GraphValidationError, "exceeds depth limit 4"):
            verify_inference(graph, five, depth=4)
        graph = fixture(paper(P1, citations=(P1,)))
        primary = citation_claim(graph, P1, P1)
        long_cycle = citation_claim(graph, *([P1] * 7))
        with self.assertRaisesRegex(GraphValidationError, "exceeds depth limit 5"):
            verify_inference(graph, replace(primary, alternative_proofs=long_cycle.proofs))

    def test_r6_verifier_certifies_at_exact_budget_and_leaves_unreached_path_unverified(self):
        graph = fixture(paper(P1, citations=(P2,)), paper(P2, citations=(P3,)))
        claim = citation_claim(graph, P1, P2, P3)
        self.assertEqual(verify_inference(graph, claim, edge_limit=1), CitationVerification(False, 1))
        self.assertEqual(verify_inference(graph, claim, edge_limit=2), CitationVerification(True, 2))
        with self.assertRaisesRegex(GraphValidationError, "edge_limit must be an integer"):
            verify_inference(graph, claim, edge_limit=5001)
        with self.assertRaisesRegex(GraphValidationError, "depth must be an integer"):
            verify_inference(graph, claim, depth=6)

    def test_r6_verifier_accepts_positive_length_cycles_and_prefers_a_self_loop(self):
        graph = fixture(paper(P1, citations=(P2,)), paper(P2, citations=(P1,)))
        self.assertEqual(verify_inference(graph, citation_claim(graph, P1, P2, P1)),
                         CitationVerification(True, 2))
        graph = fixture(paper(P1, citations=(P2, P1)), paper(P2, citations=(P1,)))
        self.assertEqual(verify_inference(graph, citation_claim(graph, P1, P1), edge_limit=1),
                         CitationVerification(True, 1))
        with self.assertRaisesRegex(GraphValidationError, "shortest canonical path in the graph"):
            verify_inference(graph, citation_claim(graph, P1, P2, P1))

    def test_r6_result_verifier_checks_truncation_result_order_and_exact_boundaries(self):
        graph = fixture(paper(P1, citations=(P2, P3)), paper(P2, citations=(P4,)))
        engine = ReasoningEngine(graph)
        for settings, reasons in (
            ({"depth": 1}, ("depth_limit",)),
            ({"edge_limit": 2}, ("edge_limit",)),
            ({"result_limit": 2}, ("result_limit",)),
            ({"edge_limit": 3, "result_limit": 3}, ()),
            ({"edge_limit": 2, "result_limit": 1}, ("edge_limit", "result_limit")),
        ):
            with self.subTest(settings=settings):
                result = engine.citation_reachability(P1, **settings)
                self.assertEqual(result.stop_reasons, reasons)
                verify_citation_result(graph, P1, result, **settings)
                if reasons:
                    with self.assertRaisesRegex(GraphValidationError, "truncation disagree"):
                        verify_citation_result(graph, P1, replace(result, stop_reasons=()), **settings)
        result = engine.citation_reachability(P1, result_limit=2)
        with self.assertRaisesRegex(GraphValidationError, "canonical result page"):
            verify_citation_result(graph, P1, replace(result, conclusions=result.conclusions[::-1]), result_limit=2)

    def test_r6_verifier_enforces_the_5000_edge_and_100_result_caps(self):
        targets = tuple(OA + f"W{i}" for i in range(10000, 15001))
        graph = fixture(paper(P1, citations=targets))
        result = ReasoningEngine(graph).citation_reachability(P1)
        self.assertEqual((result.examined_edges, len(result.conclusions)), (5000, 100))
        self.assertEqual(result.stop_reasons, ("edge_limit", "result_limit"))
        verify_citation_result(graph, P1, result)
        self.assertEqual(verify_inference(graph, citation_claim(graph, P1, targets[4999])),
                         CitationVerification(True, 5000))
        self.assertEqual(verify_inference(graph, citation_claim(graph, P1, targets[5000])),
                         CitationVerification(False, 5000))

    def test_r6_shortest_tie_breaks_external_and_direct_status(self):
        near, far = OA + "W8", OA + "W9"
        graph = fixture(paper(P1, citations=(P3, near, P2)), paper(P3, citations=(far, near)),
                        paper(P2, citations=(far, near)))
        engine = ReasoningEngine(graph)
        result = engine.citation_reachability(P1)
        self.assertEqual([item.arguments[1] for item in result.conclusions], [P2, P3, near, far])
        earlier, later = result.conclusions[-2:]
        self.assertEqual([fact.target for fact in earlier.proofs[0]], [near])
        self.assertEqual([fact.target for fact in later.proofs[0]], [P2, far])
        self.assertEqual([fact.target for fact in later.alternative_proofs[0]], [P3, far])
        self.assertTrue(later.external_target)
        self.assertFalse(graph.has_edge(P1, far, "CITES"))
        verify_inference(graph, later)
        external = engine.citation_reachability(far)
        self.assertTrue(external.external_seed)
        self.assertEqual(external.conclusions, ())
        self.assertFalse(external.truncated)

    def test_r6_positive_length_cycle_and_self_loop(self):
        engine = ReasoningEngine(fixture(paper(P1, citations=(P2,)), paper(P2, citations=(P1, P3))))
        result = engine.citation_reachability(P1)
        self.assertEqual(arguments(result), {(P1, P2), (P1, P3), (P1, P1)})
        self.assertEqual(result.examined_edges, 3)
        seed = next(item for item in result.conclusions if item.arguments == (P1, P1))
        self.assertEqual([fact.target for fact in seed.proofs[0]], [P2, P1])
        loop = ReasoningEngine(fixture(paper(P1, citations=(P1,)))).citation_reachability(P1)
        self.assertEqual(len(loop.conclusions[0].proofs[0]), 1)
        self.assertEqual(loop.examined_edges, 1)

    def test_r6_reports_each_budget_without_false_truncation_at_exact_limit(self):
        engine = ReasoningEngine(fixture(paper(P1, citations=(P2,)), paper(P2, citations=(P3,))))
        self.assertEqual(engine.citation_reachability(P1, depth=1).stop_reasons, ("depth_limit",))
        result = engine.citation_reachability(P1, edge_limit=1)
        self.assertEqual(result.stop_reasons, ("edge_limit",))
        self.assertEqual(result.examined_edges, 1)
        self.assertEqual(engine.citation_reachability(P1, result_limit=1).stop_reasons, ("result_limit",))
        exact = engine.citation_reachability(P1, edge_limit=2, result_limit=2)
        self.assertFalse(exact.truncated)
        self.assertEqual(exact.examined_edges, 2)

    def test_r6_enforces_depth_and_work_limits_and_returns_empty_for_no_evidence(self):
        engine = ReasoningEngine(fixture(paper(P1)))
        for settings in ({"depth": 0}, {"depth": 6}, {"depth": True}, {"depth": 1.0},
                         {"edge_limit": 5001}, {"result_limit": 101}, {"result_limit": 0}):
            with self.subTest(settings=settings), self.assertRaises(GraphValidationError):
                engine.citation_reachability(P1, **settings)
        result = engine.citation_reachability(P1, depth=5)
        self.assertEqual(result.conclusions, ())
        self.assertFalse(result.truncated)

    def test_r6_is_deterministic_across_graph_insertion_order(self):
        graph = fixture(paper(P1, citations=(P3, P2)), paper(P2, citations=(P4,)), paper(P3, citations=(P4,)))
        reversed_graph = nx.MultiDiGraph(**graph.graph)
        reversed_graph.add_nodes_from(reversed(list(graph.nodes(data=True))))
        reversed_graph.add_edges_from(reversed(list(graph.edges(keys=True, data=True))))
        self.assertEqual(ReasoningEngine(graph).citation_reachability(P1),
                         ReasoningEngine(reversed_graph).citation_reachability(P1))

    def test_r6_keeps_all_original_evidence_references_on_each_premise(self):
        graph = fixture(paper(P1, citations=(P2, P2)))
        result = ReasoningEngine(graph).citation_reachability(P1).conclusions[0]
        self.assertEqual(result.proofs[0][0].evidence, ("openalex:/0/referenced_work_ids/0",
                                                       "openalex:/0/referenced_work_ids/1"))
        verify_inference(graph, result)


class SnapshotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graph = load_graph(ROOT / GRAPH_PATH, snapshot_path=ROOT / CLEANED_PATH)
        cls.snapshot = json.loads((ROOT / CLEANED_PATH).read_bytes())
        cls.examples = real_examples(cls.graph, ReasoningEngine(cls.graph))

    def test_all_real_demonstrations_are_independently_supported_by_snapshot_facts(self):
        self.assertEqual(set(self.examples), set(RULES))
        for rule, demo in self.examples.items():
            with self.subTest(rule=rule):
                self.assertIsNotNone(demo)
                conclusion = demo.conclusion
                self.assertEqual(conclusion.rule_id, rule)
                verify_inference(self.graph, conclusion)
                for proof in conclusion.proofs + conclusion.alternative_proofs:
                    for fact in proof:
                        self.check_asserted_provenance(fact)
                self.assertEqual(demo.operation(), demo.operation())

    def check_asserted_provenance(self, fact):
        attrs = self.graph.edges[fact.source, fact.target, fact.predicate]
        self.assertEqual(set(fact.evidence), set(attrs["evidence"]))
        for reference in fact.evidence:
            evidence = self.graph.graph["evidence"][reference]
            if fact.predicate == "IS_A":
                self.assertEqual(evidence["definition"], f"{fact.source[1]}/IS_A/{fact.target[1]}")
                continue
            row = resolve_pointer(self.snapshot, evidence["pointer"])
            if fact.predicate == "CITES":
                self.assertEqual((evidence["work_id"], row), (fact.source, fact.target))
            elif fact.predicate == "INSTANCE_OF":
                self.assertEqual(row["id"], fact.source)
                self.assertEqual((row["type"], fact.target), ("article", RESEARCH_PAPER))
            elif fact.predicate == "PART_OF":
                chain = [row["id"], row["subfield"]["id"], row["field"]["id"], row["domain"]["id"]]
                self.assertIn((fact.source, fact.target), pairwise(chain))
            elif fact.predicate == "HAS_AUTHORSHIP":
                self.assertEqual(evidence["work_id"], fact.source)
                self.assertEqual(self.graph.nodes[fact.target]["observed_name"], row["name"])
            else:
                self.assertEqual(row["id"], fact.target)


if __name__ == "__main__":
    unittest.main()
