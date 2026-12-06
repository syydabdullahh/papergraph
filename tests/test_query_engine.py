"""Independent fact checks for the real dataset and controlled synthetic queries."""

import json
import unittest
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import networkx as nx

from src.graph_schema import GraphValidationError, decode_id
from src.knowledge_graph import CLEANED_PATH, build_graph, graph_json, sha256_bytes
from src.method_evidence import RAW_PATH, snapshot_sources
from src.method_integration import (
    integrate,
    load_current_integration,
    vocabulary_content_sha256,
)
from src.query_engine import (
    AmbiguousEntityError,
    EntityNotFoundError,
    InvalidIdentifierError,
    QueryEngine,
    QueryInputError,
    Search,
)
from src.reasoning_engine import AssertedFact
from src.run_queries import RESULTS_PATH, REVIEW_PATH, VALIDATION_PATH

ROOT = Path(__file__).resolve().parents[1]
OA = "https://openalex.org/"
P1, P2, P3, X, Y = (OA + f"W{index}" for index in (1, 2, 3, 90, 91))
A1, A2, A3 = (OA + f"A{index}" for index in (1, 2, 3))
I1, I2, I3 = (OA + f"I{index}" for index in (1, 2, 3))
T1, T2, S1, S2 = (OA + value for value in ("T1", "T2", "S1", "S2"))
FIELD, DOMAIN = OA + "fields/1", OA + "domains/1"
KEYWORD = OA + "keywords/logistic-regression"
METHOD = ("method", "m0003")


def _author(key, name, institution):
    return {"id": key, "name": name, "institutions": [{"id": institution, "name": institution.rsplit("/", 1)[1]}]}


def _topic(key, index):
    return {
        "id": key, "name": f"Topic {index}",
        **{role: {"id": f"{OA}{role}s/{index}", "name": f"{role} {index}"}
           for role in ("subfield", "field", "domain")},
    }


def _source(key):
    return {"id": key, "name": key.rsplit("/", 1)[1], "is_primary": True, "has_published_location": True}


def synthetic_integration():
    """Create a private, independently approved fixture with no real scholarly claims."""
    keyword = {"id": KEYWORD, "name": "logistic regression"}
    local_keyword = {"id": None, "name": "unlinked descriptor"}
    rows = [
        {"id": P1, "authors": [_author(A1, "Álice", I1), _author(A2, "Alex", I2), _author(None, "Unresolved", I3)],
         "topics": [_topic(T1, 1)], "publication_sources": [_source(S1)],
         "keywords": [keyword, local_keyword], "referenced_work_ids": [P2, P3, X]},
        {"id": P2, "authors": [_author(A1, "Álice", I2), _author(A3, "Alex", I3)],
         "topics": [_topic(T1, 1), _topic(T2, 2)], "publication_sources": [_source(S2)],
         "keywords": [keyword, local_keyword], "referenced_work_ids": [P1, P3, X, Y]},
        {"id": P3, "authors": [_author(A3, "Alex", I3)], "topics": [_topic(T1, 1)],
         "publication_sources": [_source(S1), _source(S2)], "keywords": [],
         "referenced_work_ids": [Y]},
    ]
    for index, row in enumerate(rows, 1):
        row.update(title=f"Synthetic paper {index}", type="article")
    raw = []
    for paper, text in (
        (P1, "We applied logistic regression to our training data."),
        (P2, "Logistic regression is discussed in earlier studies."),
    ):
        indexed = defaultdict(list)
        for index, token in enumerate(text.split()):
            indexed[token].append(index)
        raw.append({"id": paper, "abstract_inverted_index": dict(indexed)})
    raw.append({"id": P3, "abstract_inverted_index": None})
    raw_hash, clean_hash = (sha256_bytes(json.dumps(value).encode()) for value in (raw, rows))
    graph = build_graph(rows, clean_hash)
    sources, _ = snapshot_sources(raw, rows, raw_hash, clean_hash, CLEANED_PATH)
    method = {"id": METHOD[1], "preferred_label": "Logistic regression",
              "definition": "Synthetic specification", "include": "Full method name", "exclude": "Generic regression",
              "aliases": ["logit regression"], "ambiguous_terms": ["regression"], "approval_status": "approved"}
    release = "test-1"
    digest = vocabulary_content_sha256(release, method)
    reviewed = {"reviewer": "Synthetic fixture reviewer", "review_date": "2026-01-01",
                "rationale": "Synthetic fixture only", "vocabulary_release": release}
    method["approval"] = {**reviewed, "review_id": "fixture-vocabulary", "reference": "Synthetic vocabulary",
                          "content_sha256": digest}
    records = []
    for paper, predicate, location, context in (
        (P1, "DESCRIBES_METHOD", (CLEANED_PATH, "/0/keywords/0/name"), "background"),
        (P1, "USES_METHOD", (RAW_PATH, "/0/abstract_inverted_index"), "own_performed"),
        (P2, "MENTIONS_METHOD", (RAW_PATH, "/1/abstract_inverted_index"), "prior_work"),
    ):
        material = sources[location]
        records.append({
            **reviewed, "review_id": f"fixture-{predicate}", "status": "accepted", "paper_id": paper,
            "method_id": METHOD[1], "vocabulary_content_sha256": digest, "predicate": predicate,
            "source": material.locate(0, len(material.text)), "scope": "synthetic model fitting", "context": context,
            "attribution": "Synthetic fixture authors", "access_date": "2026-01-01",
            "text_kind": "excerpt", "passage_or_paraphrase": material.text,
        })
    return integrate(graph, {"version": release, "entries": [method]}, {"origin": "synthetic", "records": records}, sources)


def match_keys(result, *roles):
    return {tuple(decode_id(row["entities"][role]) for role in roles) for row in result["matches"]}


class QueryProofChecks(unittest.TestCase):
    def assert_graph_fact(self, graph, fact, provenance):
        key = (decode_id(fact["source"]), decode_id(fact["target"]), fact["predicate"])
        self.assertTrue(graph.has_edge(*key), key)
        self.assertCountEqual(fact["evidence"], graph.edges[key]["evidence"])
        for reference in fact["evidence"]:
            self.assertEqual(provenance[reference], graph.graph["evidence"][reference])

    def assert_witnesses(self, graph, result):
        for row in result["matches"]:
            for path in row["paths"]:
                end = path["start"]
                for step in path["steps"]:
                    self.assert_graph_fact(graph, step, result["provenance"])
                    start_field, end_field = ("target", "source") if step["direction"] == "reverse" else ("source", "target")
                    self.assertEqual(end, step[start_field])
                    end = step[end_field]
                self.assertEqual(path["end"], end)
                self.assertEqual(path["hop_count"], len(path["steps"]))
            for inference in row["inferences"]:
                for proof in inference["proofs"] + inference["alternative_proofs"]:
                    self.assertEqual(proof["hop_count"], len(proof["premises"]))
                    for fact in proof["premises"]:
                        self.assert_graph_fact(graph, fact, result["provenance"])


class SyntheticQueryTests(QueryProofChecks):
    @classmethod
    def setUpClass(cls):
        cls.fixture = synthetic_integration()
        cls.graph = cls.fixture.graph
        cls.engine = QueryEngine(cls.graph, approved_methods=cls.fixture.methods, approved_reviews=cls.fixture.approvals)

    def query(self, query_id, **kwargs):
        result = self.engine.execute(query_id, **kwargs)
        self.assert_witnesses(self.graph, result)
        self.assertEqual(result["result_count"], len(result["matches"]))
        return result

    def test_q1_field_and_domain_include_the_real_taxonomy_chain(self):
        for category, depth in ((FIELD, 3), (DOMAIN, 4)):
            result = self.query("Q1", category=category)
            self.assertEqual(match_keys(result, "paper", "topic"), {(P1, T1), (P2, T1), (P3, T1)})
            for row in result["matches"]:
                self.assertEqual(row["paths"][0]["hop_count"], depth)
                self.assertEqual(row["inferences"][0]["rule_id"], "R4")

    def test_q2_follows_the_same_author_row_on_each_publication(self):
        self.assertEqual(match_keys(self.query("Q2", author="A\u0301LICE", institution=I1), "paper"), {(P1,)})
        self.assertEqual(match_keys(self.query("Q2", author=A1, institution=I2), "paper"), {(P2,)})
        empty = self.query("Q2", author=A1, institution=I3)
        self.assertEqual(empty["matches"], [])
        self.assertFalse(empty["search"]["truncated"])

    def test_q3_preserves_affiliations_of_unresolved_authorships(self):
        result = self.query("Q3", topic=T1)
        witnesses = match_keys(result, "paper", "authorship", "institution")
        self.assertIn((P1, ("authorship", P1, "row", 2), I3), witnesses)
        self.assertEqual(len(witnesses), 6)
        self.assertEqual({row["inferences"][0]["rule_id"] for row in result["matches"]}, {"R7"})

    def test_q4_filters_the_same_publication_and_does_not_resolve_by_name(self):
        result = self.query("Q4", author=A1, source=S1)
        self.assertEqual(match_keys(result, "paper", "coauthor"), {(P1, A2)})
        self.assertEqual(result["matches"][0]["paths"][0]["hop_count"], 4)
        self.assertEqual(result["matches"][0]["inferences"][0]["rule_id"], "R8")

    def test_q5_uses_only_shared_direct_external_citations(self):
        result = self.query("Q5", paper=P1)
        self.assertEqual(match_keys(result, "other_paper", "external_reference"), {(P2, X)})
        self.assertEqual(result["matches"][0]["inferences"][0]["rule_id"], "R9")

    def test_q6_retains_positive_cycles_canonical_ties_and_external_stops(self):
        result = self.query("Q6", work=P1, depth=2)
        self.assertEqual([row["entities"]["target"] for row in result["matches"]], [P2, P3, X, P1, Y])
        final = result["matches"][-1]
        self.assertEqual([step["target"] for step in final["paths"][0]["steps"]], [P2, Y])
        self.assertTrue(final["inferences"][0]["alternative_proofs"])
        self.assertEqual(result["matches"][-2]["paths"][0]["hop_count"], 2)
        external = self.query("Q6", work=X)
        self.assertEqual(external["matches"], [])
        self.assertTrue(external["search"]["external_seed"])

    def test_q6_reports_exact_citation_limits(self):
        cases = (({"depth": 1}, "depth_limit"), ({"edge_limit": 1}, "edge_limit"),
                 ({"result_limit": 1}, "result_limit"))
        for options, reason in cases:
            with self.subTest(options=options):
                result = self.query("Q6", work=P1, **options)
                self.assertIn(reason, result["search"]["stop_reasons"])
                self.assertTrue(result["search"]["canonical_paths_verified"])
        self.assertEqual(self.query("Q6", work=P1, edge_limit=1)["search"]["examined_steps"], 1)

    def test_q7_excludes_disputed_primary_sources_only_when_requested(self):
        self.assertEqual(match_keys(self.query("Q7", source=S1), "paper", "topic"), {(P1, T1), (P3, T1)})
        primary = self.query("Q7", source=S1, topic=DOMAIN, primary_only=True)
        self.assertEqual(match_keys(primary, "paper", "topic"), {(P1, T1)})
        self.assertEqual(primary["matches"][0]["paths"][-1]["hop_count"], 4)
        self.assertTrue(primary["matches"][0]["source_flags"]["is_primary"])

    def test_q8_distinguishes_direct_external_and_inherited_collected_works(self):
        result = self.query("Q8")
        self.assertEqual({row["entities"]["work"]: row["membership"] for row in result["matches"]},
                         {P1: "inherited", P2: "inherited", P3: "inherited", X: "direct", Y: "direct"})
        self.assertEqual(match_keys(self.query("Q8", collection_role="external_stub"), "work"), {(X,), (Y,)})

    def test_q9_joins_identifiers_and_preserves_scoped_observations(self):
        result = self.query("Q9", paper=P1)
        self.assertEqual(match_keys(result, "other_paper", "keyword"), {(P2, KEYWORD)})
        with self.assertRaises(AmbiguousEntityError):
            self.engine.execute("Q9", paper=P1, keyword="unlinked descriptor")
        local = ["observation", "keyword", P1, 1]
        self.assertEqual(self.query("Q9", paper=P1, keyword=local)["matches"], [])

    def test_q10_returns_credited_authors_of_the_usage_paper_only(self):
        result = self.query("Q10", method=" logit REGRESSION ")
        self.assertEqual(match_keys(result, "paper", "author"), {(P1, A1), (P1, A2)})
        self.assertEqual(result["method_usage_coverage"], {"collected_articles": 3, "articles_with_accepted_usage": 1})

    def test_q11_requires_method_topic_and_affiliation_on_the_same_paper(self):
        broad = self.query("Q11", method=METHOD, topic=DOMAIN)
        self.assertEqual(match_keys(broad, "paper", "institution"), {(P1, I1), (P1, I2), (P1, I3)})
        self.assertTrue(all(row["inferences"][0]["rule_id"] == "R4" for row in broad["matches"]))
        self.assertEqual(self.query("Q11", method=METHOD, topic=T2)["matches"], [])

    def test_q12_requires_author_specific_affiliation_and_verified_use(self):
        self.assertEqual(match_keys(self.query("Q12", author=A1, institution=I1, method=METHOD, topic=T1), "paper"),
                         {(P1,)})
        self.assertEqual(self.query("Q12", author=A1, institution=I2, method=METHOD)["matches"], [])

    def test_q13_distinguishes_descriptor_mention_use_and_unknown(self):
        result = self.query("Q13", method=METHOD, topic=T1)
        rows = {row["entities"]["paper"]: row for row in result["matches"]}
        self.assertEqual([rows[paper]["usage_status"] for paper in (P1, P2, P3)], ["verified", "unknown", "unknown"])
        self.assertEqual(rows[P2]["evidence_levels"], {
            "DESCRIBES_METHOD": "supported", "MENTIONS_METHOD": "supported", "USES_METHOD": "unobserved",
        })
        self.assertEqual(set(rows[P3]["evidence_levels"].values()), {"unobserved"})

    def test_validates_ambiguous_missing_invalid_and_unsupported_inputs(self):
        with self.assertRaises(AmbiguousEntityError) as error:
            self.engine.execute("Q2", author="Alex", institution=I1)
        self.assertEqual([row["id"] for row in error.exception.candidates], [A2, A3])
        for query, arguments, error_type in (
            ("Q0", {}, QueryInputError),
            ("Q2", {"author": A1}, QueryInputError),
            ("Q8", {"source": S1}, QueryInputError),
            ("Q7", {"source": S1, "primary_only": "true"}, QueryInputError),
            ("Q8", {"collection_role": "article"}, QueryInputError),
            ("Q6", {"work": P1, "depth": True}, QueryInputError),
            ("Q6", {"work": P1, "depth": 6}, QueryInputError),
            ("Q6", {"work": P1, "edge_limit": 5001}, QueryInputError),
            ("Q8", {"result_limit": 101}, QueryInputError),
            ("Q6", {"work": "https://openalex.org/Wxyz"}, InvalidIdentifierError),
            ("Q2", {"author": P1, "institution": I1}, InvalidIdentifierError),
            ("Q10", {"method": ["method", "invalid"]}, InvalidIdentifierError),
            ("Q6", {"work": "W404"}, EntityNotFoundError),
            ("Q10", {"method": "missing method"}, EntityNotFoundError),
        ):
            with self.subTest(query=query, arguments=arguments), self.assertRaises(error_type):
                self.engine.execute(query, **arguments)

    def test_join_budget_returns_completed_rows_and_reports_partial_search(self):
        result = self.query("Q2", author=A1, institution=I1, edge_limit=3)
        self.assertEqual(match_keys(result, "paper"), {(P1,)})
        self.assertEqual(result["search"]["examined_steps"], 3)
        self.assertEqual(result["search"]["stop_reasons"], ["edge_limit"])
        incomplete = self.query("Q13", method=METHOD, topic=T1, edge_limit=1)
        self.assertEqual(incomplete["matches"], [])
        self.assertTrue(incomplete["search"]["truncated"])

    def test_serialization_and_order_are_stable_and_do_not_mutate_the_graph(self):
        reverse = nx.MultiDiGraph()
        reverse.graph.update(self.graph.graph)
        reverse.add_nodes_from(reversed(list(self.graph.nodes(data=True))))
        reverse.add_edges_from(reversed(list(self.graph.edges(keys=True, data=True))))
        engine = QueryEngine(reverse, approved_methods=self.fixture.methods, approved_reviews=self.fixture.approvals)
        original = graph_json(self.graph)
        for query, inputs in (("Q6", {"work": P1}), ("Q13", {"method": METHOD, "topic": T1})):
            result = self.query(query, **inputs)
            self.assertEqual(result, json.loads(json.dumps(result, ensure_ascii=False)))
            self.assertEqual(result, engine.execute(query, **inputs))
            next(iter(result["provenance"].values())).clear()
        self.assertEqual(graph_json(self.graph), original)

    def test_query_rejects_a_path_with_removed_edge_evidence(self):
        original = Search._fact

        def omit_evidence(search, source, target, predicate):
            fact = original(search, source, target, predicate)
            if predicate == "HAS_KEYWORD":
                return AssertedFact(fact.source, fact.predicate, fact.target, ())
            return fact

        with patch.object(Search, "_fact", omit_evidence), self.assertRaisesRegex(GraphValidationError, "provenance"):
            self.engine.execute("Q9", paper=P1)


class RealQueryTests(QueryProofChecks):
    @classmethod
    def setUpClass(cls):
        current = load_current_integration(ROOT, ROOT / REVIEW_PATH)
        cls.graph = current.graph
        cls.engine = QueryEngine(cls.graph, approved_methods=current.methods, approved_reviews=current.approvals)
        cls.facts = defaultdict(set)
        for source, target, predicate in cls.graph.edges(keys=True):
            cls.facts[predicate].add((source, target))

    def assert_matches(self, query, roles, expected, **inputs):
        result = self.engine.execute(query, **inputs)
        self.assertFalse(result["search"]["truncated"], result["search"])
        self.assertEqual(match_keys(result, *roles), expected)
        self.assertEqual(result["result_count"], len(expected))
        self.assert_witnesses(self.graph, result)
        return result

    def test_real_queries_match_independent_taxonomy_authorship_and_source_joins(self):
        field_id, topic = OA + "fields/14", OA + "T11653"
        author, institution, source = (OA + key for key in ("A5090500337", "I150729083", "S13144211"))
        parent = dict(self.facts["PART_OF"])
        works = {paper for paper, concept in self.facts["HAS_TOPIC"] if concept == topic}
        ownership = {credit: paper for paper, credit in self.facts["HAS_AUTHORSHIP"]}
        by_author = {credit for credit, person in self.facts["HAS_AUTHOR"] if person == author}
        sources = self.facts["HAS_SOURCE"]
        self.assert_matches("Q1", ("paper", "topic"), {
            (paper, concept) for paper, concept in self.facts["HAS_TOPIC"] if parent.get(parent.get(concept)) == field_id
        }, category=field_id)
        self.assert_matches("Q2", ("paper", "authorship"), {
            (ownership[credit], credit) for credit, organization in self.facts["HAS_AFFILIATION"]
            if credit in by_author and organization == institution
        }, author=author, institution=institution)
        self.assert_matches("Q3", ("paper", "authorship", "institution"), {
            (ownership[credit], credit, organization) for credit, organization in self.facts["HAS_AFFILIATION"]
            if ownership[credit] in works
        }, topic=topic)
        self.assert_matches("Q4", ("paper", "coauthor"), {
            (ownership[credit], person) for credit, person in self.facts["HAS_AUTHOR"] if person != author
            and ownership[credit] in {ownership[key] for key in by_author} and (ownership[credit], source) in sources
        }, author=author, source=source)
        primary_sources = defaultdict(set)
        for paper, venue in sources:
            if self.graph.edges[paper, venue, "HAS_SOURCE"].get("is_primary") is True:
                primary_sources[paper].add(venue)
        self.assert_matches("Q7", ("paper", "topic"), {
            (paper, concept) for paper, concept in self.facts["HAS_TOPIC"] if primary_sources[paper] == {source}
        }, source=source, primary_only=True)

    def test_real_queries_match_citations_work_memberships_and_keyword_facts(self):
        paper = OA + "W2606916050"
        cites = self.facts["CITES"]
        shared = {reference for work, reference in cites if work == paper
                  and self.graph.nodes[reference]["collection_role"] == "external_stub"}
        self.assert_matches("Q5", ("other_paper", "external_reference"), {
            (other, reference) for other, reference in cites if reference in shared and other != paper
        }, paper=paper)
        seed = OA + "W2889976627"
        direct = {target for origin, target in cites if origin == seed}
        second = {target for origin, target in cites if origin in direct}
        reached = self.engine.execute("Q6", work=seed, depth=2)
        self.assertEqual(match_keys(reached, "target"), {(target,) for target in direct | second})
        self.assertEqual({row["entities"]["target"] for row in reached["matches"] if row["paths"][0]["hop_count"] == 2},
                         second - direct)
        self.assert_witnesses(self.graph, reached)
        self.assert_matches("Q8", ("work",), {
            (work,) for work, membership in self.facts["INSTANCE_OF"] if membership == ("class", "ResearchPaper")
        }, collection_role="collected_article")
        keyword = OA + "keywords/machine-learning"
        self.assert_matches("Q9", ("other_paper", "keyword"), {
            (other, marker) for other, marker in self.facts["HAS_KEYWORD"] if other != paper and marker == keyword
        }, paper=paper, keyword=keyword)

    def test_real_queries_respect_approved_method_assertions_and_provenance(self):
        forest, pca = ("method", "m0004"), ("method", "m0005")
        ownership = {credit: paper for paper, credit in self.facts["HAS_AUTHORSHIP"]}
        forest_papers = {paper for paper, method in self.facts["USES_METHOD"] if method == forest}
        pca_papers = {paper for paper, method in self.facts["USES_METHOD"] if method == pca}
        topic, bankruptcy = OA + "T11948", OA + "T11653"
        self.assert_matches("Q10", ("paper", "author"), {
            (ownership[credit], author) for credit, author in self.facts["HAS_AUTHOR"] if ownership[credit] in forest_papers
        }, method=forest)
        self.assert_matches("Q11", ("paper", "authorship", "institution"), {
            (ownership[credit], credit, institution) for credit, institution in self.facts["HAS_AFFILIATION"]
            if ownership[credit] in pca_papers and (ownership[credit], topic) in self.facts["HAS_TOPIC"]
        }, method=pca, topic=topic)
        author, institution = OA + "A5090500337", OA + "I150729083"
        self.assert_matches("Q12", ("paper",), {
            (ownership[credit],) for credit, person in self.facts["HAS_AUTHOR"] if person == author
            and (credit, institution) in self.facts["HAS_AFFILIATION"] and ownership[credit] in forest_papers
        }, author=author, institution=institution, method=forest)
        compared = self.assert_matches("Q13", ("paper",), {
            (paper,) for paper, concept in self.facts["HAS_TOPIC"] if concept == bankruptcy
        }, method=METHOD, topic=bankruptcy)
        self.assertTrue(all(row["usage_status"] == "unknown" for row in compared["matches"]))
        self.assertTrue(all(row["evidence_levels"]["MENTIONS_METHOD"] == "unobserved" for row in compared["matches"]))
        self.assertTrue(any(row["evidence_levels"]["DESCRIBES_METHOD"] == "supported" for row in compared["matches"]))
        self.assertEqual(compared["method_usage_coverage"], {"collected_articles": 100, "articles_with_accepted_usage": 0})
        self.assertEqual(self.engine.execute("Q10", method=METHOD)["matches"], [])

    def test_missing_or_stale_approval_authority_refuses_backend_startup(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        ledger = folder / "ledger.json"
        with self.assertRaises(FileNotFoundError):
            QueryEngine.from_enrichment(ROOT, ledger)
        ledger.write_bytes((ROOT / REVIEW_PATH).read_bytes() + b"\n")
        with self.assertRaisesRegex(GraphValidationError, "authority inputs"):
            QueryEngine.from_enrichment(ROOT, ledger)
        data = json.loads(ledger.read_bytes())
        data["records"][0]["status"] = "unavailable"
        ledger.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(GraphValidationError, "No current accepted method assessments"):
            QueryEngine.from_enrichment(ROOT, ledger)

    def test_published_query_results_bind_the_verified_graph_and_report(self):
        data = (ROOT / RESULTS_PATH).read_bytes()
        report = json.loads((ROOT / VALIDATION_PATH).read_bytes())
        results = json.loads(data)
        self.assertEqual(report["results_artifact"]["sha256"], sha256_bytes(data))
        self.assertEqual(results["graph_sha256"], sha256_bytes(graph_json(self.graph)))
        self.assertEqual(report["existing_reasoning"]["total_proofs_verified"], 116)
        self.assertEqual({row["query_id"] for row in results["demonstrations"]}, {f"Q{i}" for i in range(1, 14)})
        for row in results["demonstrations"]:
            with self.subTest(scenario=row["scenario"]):
                self.assert_witnesses(self.graph, row)


if __name__ == "__main__":
    unittest.main()
