"""Step 45 tests for construction, evidence, validation and JSON persistence."""

import copy
import io
import json
import unittest
from collections import defaultdict
from contextlib import redirect_stderr
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import networkx as nx

from src import build_graph as command
from src.graph_schema import (
    GraphValidationError,
    decode_id,
    encode_id,
    validate_method_evidence,
)
from src.knowledge_graph import (
    build_graph,
    graph_json,
    graph_statistics,
    load_graph,
    parse_json,
    primary_source,
    resolve_pointer,
    save_graph,
    sha256_bytes,
    validate_graph,
)

ROOT = Path(__file__).resolve().parent.parent
OA = "https://openalex.org/"


def item(identifier, name="Label", **attrs):
    return {"id": OA + identifier if identifier else None, "name": name, **attrs}


def paper(work_id="W1", **attrs):
    return {
        "id": OA + work_id, "title": "Article", "type": "article", "authors": [],
        "topics": [], "keywords": [], "publication_sources": [], "referenced_work_ids": [],
        **attrs,
    }


def topic(subfield="subfields/1", field="fields/1"):
    return item("T1", subfield=item(subfield) if subfield else None,
                field=item(field), domain=item("domains/1"))


def source(identifier, primary=False):
    return item(identifier, is_primary=primary, has_published_location=False, issns=[])


def fixture(*papers):
    digest = sha256_bytes(json.dumps(papers, ensure_ascii=False).encode())
    return build_graph(list(papers), digest)


def fixture_report(data):
    payload = json.loads(data)
    return {
        "nodes": len(payload["nodes"]), "edges": len(payload["edges"]),
        "execution": {"graph_sha256": sha256_bytes(data), "graph_bytes": len(data)},
        "validation": {"status": "passed"},
    }


class ConstructionTests(unittest.TestCase):
    def test_valid_graph_declares_direct_classes_and_taxonomy(self):
        graph = fixture(paper(topics=[topic()], keywords=[item("keywords/learning", "learning")]))
        self.assertIsInstance(graph, nx.MultiDiGraph)
        self.assertTrue(graph.has_edge(OA + "W1", ("class", "ResearchPaper"), "INSTANCE_OF"))
        self.assertTrue(graph.has_edge(("class", "ResearchPaper"), ("class", "Work"), "IS_A"))
        self.assertTrue(graph.has_edge(OA + "T1", OA + "subfields/1", "PART_OF"))
        self.assertTrue(graph.has_edge(OA + "subfields/1", OA + "fields/1", "PART_OF"))
        self.assertTrue(graph.has_edge(OA + "fields/1", OA + "domains/1", "PART_OF"))
        self.assertFalse(graph.has_edge(OA + "T1", OA + "fields/1"))

    def test_invalid_work_author_and_reference_identifiers(self):
        fixtures = [
            paper(id="https://example.org/W1"),
            paper(authors=[item("I1", institutions=[])]),
            paper(referenced_work_ids=[OA + "W\u0661"]),
        ]
        for row in fixtures:
            with self.subTest(row=row), self.assertRaisesRegex(GraphValidationError, "(?i)id"):
                fixture(row)

    def test_invalid_article_and_optional_attribute_types(self):
        for row in (paper(type="book"), paper(title=None), paper(doi="bad"), paper(publication_year=True)):
            with self.subTest(row=row), self.assertRaises(GraphValidationError):
                fixture(row)

    def test_endpoint_type_is_enforced(self):
        graph = fixture(paper(topics=[topic()], authors=[item("A1", institutions=[])]))
        graph.add_edge(OA + "T1", OA + "A1", key="HAS_AUTHOR", evidence=["openalex:/0/authors/0"])
        with self.assertRaisesRegex(GraphValidationError, "invalid endpoint"):
            validate_graph(graph)

    def test_duplicate_entities_and_facts_union_evidence(self):
        one = paper(authors=[item("A1", institutions=[]),
                             item("A1", institutions=[])],
                    referenced_work_ids=[OA + "W2", OA + "W2"])
        graph = fixture(one)
        key = ("authorship", OA + "W1", "author", OA + "A1")
        self.assertEqual(graph.nodes[key]["row_index"], 0)
        self.assertEqual(len(graph.nodes[OA + "A1"]["evidence"]), 2)
        self.assertEqual(graph.edges[OA + "W1", OA + "W2", "CITES"]["evidence"],
                         ["openalex:/0/referenced_work_ids/0", "openalex:/0/referenced_work_ids/1"])
        self.assertEqual(graph_statistics(graph)["edges_by_predicate"]["HAS_AUTHORSHIP"], 1)

    def test_affiliation_is_specific_to_each_publication(self):
        graph = fixture(paper(authors=[item("A1", institutions=[item("I1")])]),
                        paper("W2", authors=[item("A1", institutions=[item("I2")])]))
        for work, institution in (("W1", "I1"), ("W2", "I2")):
            key = ("authorship", OA + work, "author", OA + "A1")
            self.assertTrue(graph.has_edge(key, OA + institution, "HAS_AFFILIATION"))
            self.assertFalse(graph.has_edge(OA + "A1", OA + institution))
        self.assertEqual(graph_statistics(graph)["edges_by_predicate"]["HAS_AFFILIATION"], 2)

    def test_unresolved_authorships_keep_separate_keys_and_institutions(self):
        graph = fixture(paper(authors=[item(None, "Same name", institutions=[item("I1")])]),
                        paper("W2", authors=[item(None, "Same name", institutions=[])]))
        one = ("authorship", OA + "W1", "row", 0)
        two = ("authorship", OA + "W2", "row", 0)
        self.assertIn(one, graph)
        self.assertIn(two, graph)
        self.assertTrue(graph.has_edge(one, OA + "I1", "HAS_AFFILIATION"))
        self.assertFalse(graph.has_edge(two, OA + "I1"))
        self.assertEqual(graph_statistics(graph)["edges_by_predicate"]["HAS_AUTHOR"], 0)

    def test_missing_optional_fields_create_no_placeholder_facts(self):
        graph = fixture(paper(doi=None, authors=[item("A1", institutions=[])]))
        self.assertNotIn("doi", graph.nodes[OA + "W1"])
        self.assertIsNone(primary_source(graph, OA + "W1"))
        stats = graph_statistics(graph)
        self.assertEqual(stats["missing_information"]["papers_without_sources"], 1)
        self.assertEqual(stats["missing_information"]["authorships_without_institutions"], 1)

    def test_internal_and_external_citations_share_work_identity(self):
        graph = fixture(paper(referenced_work_ids=[OA + "W2", OA + "W3"]), paper("W2"))
        self.assertEqual(graph_statistics(graph)["work_roles"], {"collected_article": 2, "external_stub": 1})
        self.assertTrue(graph.has_edge(OA + "W3", ("class", "Work"), "INSTANCE_OF"))
        self.assertFalse(graph.has_edge(OA + "W3", ("class", "ResearchPaper"), "INSTANCE_OF"))
        self.assertTrue(graph.has_edge(OA + "W1", OA + "W2", "CITES"))
        enriched = fixture(paper(referenced_work_ids=[OA + "W3"]), paper("W3"))
        self.assertTrue(enriched.has_edge(OA + "W1", OA + "W3", "CITES"))
        self.assertEqual(enriched.nodes[OA + "W3"]["collection_role"], "collected_article")

    def test_class_cycles_and_invalid_membership_are_rejected(self):
        graph = fixture(paper())
        graph.add_edge(("class", "Work"), ("class", "ResearchPaper"), key="IS_A")
        with self.assertRaisesRegex(GraphValidationError, "cycle"):
            validate_graph(graph)
        graph.remove_edge(("class", "Work"), ("class", "ResearchPaper"), "IS_A")
        graph.add_edge(OA + "W1", ("class", "Author"), key="INSTANCE_OF", evidence=["openalex:/0"])
        with self.assertRaisesRegex(GraphValidationError, "invalid direct class membership"):
            validate_graph(graph)

    def test_conflicting_taxonomy_parents_are_retained_but_inactive(self):
        rows = [paper(topics=[topic()]), paper("W2", topics=[topic("subfields/2")])]
        graph = fixture(*rows)
        self.assertFalse(graph.has_edge(OA + "T1", OA + "subfields/1"))
        self.assertFalse(graph.has_edge(OA + "T1", OA + "subfields/2"))
        conflicts = graph.graph["conflicts"]
        self.assertEqual(conflicts[0]["kind"], "taxonomy_parent")
        self.assertEqual({candidate["target"] for candidate in conflicts[0]["candidates"]},
                         {OA + "subfields/1", OA + "subfields/2"})
        graph.add_edge(OA + "T1", OA + "subfields/1", key="PART_OF", evidence=["openalex:/0/topics/0"])
        with self.assertRaisesRegex(GraphValidationError, "disputed active"):
            validate_graph(graph)
        conflicts.clear()
        with self.assertRaisesRegex(GraphValidationError, "extra observed relationships"):
            validate_graph(graph, papers=rows)

    def test_missing_taxonomy_level_creates_no_shortcut(self):
        graph = fixture(paper(topics=[topic(subfield=None)]))
        self.assertFalse(graph.has_edge(OA + "T1", OA + "fields/1"))
        self.assertTrue(graph.has_edge(OA + "fields/1", OA + "domains/1", "PART_OF"))

    def test_primary_conflict_keeps_flags_local_and_candidates_visible(self):
        graph = fixture(paper(publication_sources=[source("S1", True), source(None, True)]),
                        paper("W2", publication_sources=[source("S1")]))
        self.assertIsNone(primary_source(graph, OA + "W1"))
        self.assertTrue(graph.edges[OA + "W1", OA + "S1", "HAS_SOURCE"]["is_primary"])
        self.assertFalse(graph.edges[OA + "W2", OA + "S1", "HAS_SOURCE"]["is_primary"])
        self.assertEqual(graph.graph["conflicts"][0]["kind"], "primary_source")
        self.assertEqual(len(graph.graph["conflicts"][0]["candidates"]), 2)
        graph.graph["conflicts"].clear()
        with self.assertRaisesRegex(GraphValidationError, "disputed primary"):
            validate_graph(graph)

    def test_invalid_source_flag_and_metadata_conflict_audit(self):
        with self.assertRaisesRegex(GraphValidationError, "flags must be Boolean"):
            fixture(paper(publication_sources=[item("S1", is_primary="true", has_published_location=False)]))
        graph = fixture(paper(authors=[item("A1", "First", institutions=[])]),
                        paper("W2", authors=[item("A1", "Alternate", institutions=[])]))
        self.assertEqual(graph.nodes[OA + "A1"]["name"], "First")
        conflict = graph.graph["conflicts"][0]
        self.assertEqual((conflict["retained_value"], conflict["alternative_value"]), ("First", "Alternate"))
        self.assertEqual(len(conflict["evidence"]), 2)

    def test_methods_require_authorized_vocabulary_and_separate_usage_evidence(self):
        graph = fixture(paper(keywords=[item("keywords/logistic-regression", "logistic regression")]))
        counts = graph_statistics(graph)
        for predicate in ("DESCRIBES_METHOD", "MENTIONS_METHOD", "USES_METHOD"):
            self.assertEqual(counts["edges_by_predicate"][predicate], 0)
        method = ("method", "m0003")
        graph.add_node(method, kind="ResearchMethod", preferred_label="Proposed", definition="Example",
                       status="active", vocabulary_release="draft", evidence=["openalex:/0"])
        with self.assertRaisesRegex(GraphValidationError, "approved vocabulary"):
            validate_graph(graph)
        review = {
            "kind": "method_review", "status": "accepted", "review_id": "test-review", "reviewer": "fixture",
            "review_date": "2026-01-01", "rationale": "Fixture only", "reference": "Fixture only",
            "locator": "paragraph 1", "predicate": "USES_METHOD", "subject": OA + "W1", "method": list(method),
            "vocabulary_release": "fixture", "source_type": "abstract", "version": "fixture",
            "access_date": "2026-01-01", "attribution": "fixture statement", "passage_or_paraphrase": "Synthetic",
            "scope": "fixture study", "reports_own_performed_procedure": True, "contested": False,
        }
        validate_method_evidence("USES_METHOD", OA + "W1", method, "fixture", review, {"test-review": review})
        unsupported = {**review, "source_type": "keyword"}
        with self.assertRaisesRegex(GraphValidationError, "own performed procedure"):
            validate_method_evidence("USES_METHOD", OA + "W1", method, "fixture", unsupported, {"test-review": unsupported})
        with self.assertRaisesRegex(GraphValidationError, "independent approval"):
            validate_method_evidence("USES_METHOD", OA + "W1", method, "fixture", review, {})

    def test_evidence_rejects_a_different_but_resolvable_reference(self):
        rows = [paper(referenced_work_ids=[OA + "W2", OA + "W3"])]
        graph = fixture(*rows)
        graph.edges[OA + "W1", OA + "W2", "CITES"]["evidence"] = ["openalex:/0/referenced_work_ids/1"]
        with self.assertRaisesRegex(GraphValidationError, "evidence does not support"):
            validate_graph(graph, papers=rows)

    def test_metadata_conflicts_must_match_both_observations_and_the_affected_field(self):
        rows = [
            paper(authors=[item("A1", "Retained", institutions=[])]),
            paper("W2", authors=[item("A1", "Alternative", institutions=[])]),
            paper("W3", authors=[item("A1", "Retained", institutions=[])]),
        ]
        for replacement in (
            {"retained_value": "Changed"},
            {"alternative_value": "Invented"},
            {"field": "invented"},
            {"evidence": ["openalex:/0/authors/0", "openalex:/2/authors/0"]},
        ):
            with self.subTest(replacement=replacement):
                graph = fixture(*rows)
                graph.graph["conflicts"][0].update(replacement)
                with self.assertRaisesRegex(GraphValidationError, "(?i)metadata conflict"):
                    validate_graph(graph, papers=rows)
        graph = fixture(*rows)
        graph.graph["conflicts"].clear()
        with self.assertRaisesRegex(GraphValidationError, "Metadata conflict records"):
            validate_graph(graph, papers=rows)

    def test_duplicate_paper_rows_cannot_merge_unresolved_observations(self):
        rows = [paper(authors=[item(None, label, institutions=[])]) for label in ("First", "Second")]
        with self.assertRaisesRegex(GraphValidationError, "unresolved key.*duplicate paper rows"):
            fixture(*rows)

    def test_malformed_nested_cleaned_rows_fail_at_their_location(self):
        for row, message in (
            (paper(authors=[[]]), r"/0/authors/0: expected a JSON object"),
            (paper(authors=[item("A1", institutions={})]), r"/0/authors/0/institutions: expected a JSON array"),
            (paper(topics=[item("T1", subfield=[])]), r"/0/topics/0/subfield: expected a JSON object"),
            (paper(publication_sources=[{**source("S1"), "issns": "1234"}]), r"/0/publication_sources/0.*invalid issns"),
        ):
            with self.subTest(row=row), self.assertRaisesRegex(GraphValidationError, message):
                fixture(row)

    def test_approved_method_claims_validate_and_unapproved_or_misbound_claims_fail(self):
        rows = [paper(keywords=[item("keywords/method", "method")]), paper("W2")]
        graph = fixture(*rows)
        work, keyword, method = OA + "W1", OA + "keywords/method", ("method", "m1234")
        vocabulary = {"preferred_label": "Synthetic Method", "definition": "Fixture only",
                      "status": "active", "vocabulary_release": "fixture-1"}
        review_base = {"kind": "method_review", "status": "accepted", "reviewer": "fixture reviewer",
                       "review_date": "2026-01-01", "rationale": "Synthetic evidence",
                       "reference": "Synthetic reference", "locator": "paragraph 1",
                       "method": encode_id(method), "vocabulary_release": "fixture-1"}
        publication = {"source_type": "abstract", "version": "fixture", "access_date": "2026-01-01",
                       "attribution": "fixture authors", "passage_or_paraphrase": "Synthetic passage"}
        evidence = graph.graph["evidence"]
        approved = {}
        for predicate, subject, extra in (
            ("vocabulary_entry", method, {}),
            ("DESCRIBES_METHOD", keyword, {"scope": "synthetic descriptor"}),
            ("MENTIONS_METHOD", work, publication),
            ("USES_METHOD", work, {**publication, "scope": "synthetic study",
                                   "reports_own_performed_procedure": True, "contested": False}),
        ):
            ref = f"fixture:{predicate}"
            review = {**review_base, **extra, "review_id": ref,
                      "subject": encode_id(subject), "predicate": predicate}
            evidence[ref] = review
            approved[ref] = review
            if predicate == "vocabulary_entry":
                graph.add_node(method, kind="ResearchMethod", **vocabulary, evidence=[ref])
                graph.add_edge(method, ("class", "ResearchMethod"), key="INSTANCE_OF", evidence=[ref])
            else:
                graph.add_edge(subject, method, key=predicate, evidence=[ref])

        validate_graph(graph, papers=rows, approved_methods={method: vocabulary}, approved_reviews=approved)
        usage_ref = "fixture:USES_METHOD"
        incomplete = {ref: review for ref, review in approved.items() if ref != usage_ref}
        with self.assertRaisesRegex(GraphValidationError, "independent approval"):
            validate_graph(graph, papers=rows, approved_methods={method: vocabulary}, approved_reviews=incomplete)
        graph.add_edge(OA + "W2", method, key="USES_METHOD", evidence=[usage_ref])
        with self.assertRaisesRegex(GraphValidationError, "does not match the asserted fact"):
            validate_graph(graph, papers=rows, approved_methods={method: vocabulary}, approved_reviews=approved)


class PersistenceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "graph.json"

    def test_nested_identifier_round_trip(self):
        key = ("observation", "institution", ("authorship", OA + "W1", "row", 0), 1)
        self.assertEqual(decode_id(encode_id(key)), key)
        with self.assertRaises(GraphValidationError):
            decode_id(["authorship", OA + "W1", "row", True])

    def test_round_trip_preserves_unicode_nodes_edges_and_evidence(self):
        snapshot = self.root / "cleaned.json"
        rows = [paper(title="Étude", authors=[item(None, "李明", institutions=[item(None, "Universität")])])]
        snapshot.write_bytes(json.dumps(rows, ensure_ascii=False).encode())
        graph = build_graph(rows, sha256_bytes(snapshot.read_bytes()))
        save_graph(self.path, graph)
        self.assertIn("Universität".encode(), self.path.read_bytes())
        restored = load_graph(self.path, snapshot_path=snapshot)
        self.assertEqual(graph_json(graph), graph_json(restored))
        self.assertEqual(graph.graph, restored.graph)
        snapshot.write_bytes(b"[]")
        with self.assertRaisesRegex(GraphValidationError, "SHA-256"):
            load_graph(self.path, snapshot_path=snapshot)

    def test_serialization_ignores_networkx_insertion_order(self):
        graph = fixture(paper(topics=[topic()], referenced_work_ids=[OA + "W2"]))
        reverse = nx.MultiDiGraph(**graph.graph)
        reverse.add_nodes_from(reversed(list(graph.nodes(data=True))))
        reverse.add_edges_from(reversed(list(graph.edges(keys=True, data=True))))
        self.assertEqual(graph_json(graph), graph_json(reverse))

    def test_duplicate_serialized_nodes_and_logical_facts_are_rejected(self):
        original = json.loads(graph_json(fixture(paper())))
        for section, message in (("nodes", "Duplicate node"), ("edges", "Duplicate logical fact")):
            payload = copy.deepcopy(original)
            payload[section].append(payload[section][0])
            self.path.write_bytes(json.dumps(payload).encode())
            with self.subTest(section=section), self.assertRaisesRegex(GraphValidationError, message):
                load_graph(self.path)

    def test_malformed_and_missing_json(self):
        with self.assertRaises(FileNotFoundError):
            load_graph(self.path)
        for malformed in (b'{"nodes":', b'{"nodes":[],"nodes":[]}', b'{"nodes":NaN}'):
            self.path.write_bytes(malformed)
            with self.subTest(malformed=malformed), self.assertRaises(GraphValidationError):
                load_graph(self.path)

    def test_snapshot_load_rejects_missing_facts_nodes_and_witnesses(self):
        rows = [paper(referenced_work_ids=[OA + "W2", OA + "W2"])]
        snapshot = self.root / "snapshot.json"
        snapshot.write_bytes(json.dumps(rows).encode())
        original = json.loads(graph_json(build_graph(rows, sha256_bytes(snapshot.read_bytes()))))
        for damage, message in (
            ("relationship", "Missing observed relationship CITES"),
            ("node", "Missing observed node"),
            ("witness", "omits snapshot observations"),
            ("registry", "evidence registry"),
        ):
            with self.subTest(damage=damage):
                payload = copy.deepcopy(original)
                facts = payload["edges"]
                if damage == "relationship":
                    facts[:] = [fact for fact in facts if fact["predicate"] != "CITES"]
                elif damage == "node":
                    payload["nodes"] = [node for node in payload["nodes"] if node["id"] != OA + "W2"]
                    facts[:] = [fact for fact in facts if OA + "W2" not in (fact["source"], fact["target"])]
                elif damage == "witness":
                    citation = next(fact for fact in facts if fact["predicate"] == "CITES")
                    citation["attributes"]["evidence"].pop()
                else:
                    # The resolver must account for every observed registry entry, even an unattached one.
                    payload["metadata"]["evidence"]["openalex:/0/title"] = {
                        "kind": "openalex", "pointer": "/0/title", "work_id": OA + "W1",
                    }
                self.path.write_bytes(json.dumps(payload).encode())
                with self.assertRaisesRegex(GraphValidationError, message):
                    load_graph(self.path, snapshot_path=snapshot)

    def test_incompatible_graph_versions_and_corrupted_nested_records(self):
        original = json.loads(graph_json(fixture(paper())))
        for patch_data, message in (
            ({"format_version": 2}, "Unsupported graph file"),
            ({"format_version": True}, "Unsupported graph file"),
            ({"metadata": []}, "metadata: expected a JSON object"),
            ({"nodes": [[]]}, r"nodes\[0\]: expected a JSON object"),
            ({"edges": [{"predicate": "CITES"}]}, r"edges\[0\]: invalid record"),
        ):
            with self.subTest(patch_data=patch_data):
                self.path.write_bytes(json.dumps({**original, **patch_data}).encode())
                with self.assertRaisesRegex(GraphValidationError, message):
                    load_graph(self.path)

    def test_publication_checks_report_checksum_and_preserves_previous_pair_on_staging_error(self):
        output = self.root / "knowledge_graph.json"
        staged = self.root / "staged.json"
        data = graph_json(fixture(paper()))
        report = fixture_report(data)
        staged.write_bytes(data)
        command.publish_graph_pair(staged, output, report)
        self.assertEqual(graph_json(load_graph(output)), data)

        staged.write_bytes(data)
        incorrect = {**report, "execution": {**report["execution"], "graph_sha256": "0" * 64}}
        with self.assertRaisesRegex(GraphValidationError, "SHA-256"):
            command.publish_graph_pair(staged, output, incorrect)
        self.assertEqual(graph_json(load_graph(output)), data)
        output.with_name("graph_build_report.json").write_bytes(json.dumps(incorrect).encode())
        with self.assertRaisesRegex(GraphValidationError, "SHA-256"):
            load_graph(output)

    def test_interrupted_publication_is_incomplete_and_a_retry_restores_consistency(self):
        output = self.root / "knowledge_graph.json"
        report_path = output.with_name("graph_build_report.json")
        staged = self.root / "staged.json"
        first = graph_json(fixture(paper()))
        staged.write_bytes(first)
        command.publish_graph_pair(staged, output, fixture_report(first))
        second = graph_json(fixture(paper(title="Refreshed")))
        staged.write_bytes(second)
        replace = Path.replace

        def interrupt_report(path, target):
            if target == report_path:
                raise KeyboardInterrupt
            return replace(path, target)

        with patch.object(Path, "replace", interrupt_report), self.assertRaises(KeyboardInterrupt):
            command.publish_graph_pair(staged, output, fixture_report(second))
        self.assertEqual(output.read_bytes(), second)
        self.assertFalse(report_path.exists())
        with self.assertRaisesRegex(GraphValidationError, "Publication may be incomplete"):
            load_graph(output)
        staged.write_bytes(second)
        command.publish_graph_pair(staged, output, fixture_report(second))
        self.assertEqual(graph_json(load_graph(output)), second)

    def test_cli_fails_on_missing_and_malformed_inputs(self):
        (self.root / "data").mkdir()
        cleaned = self.root / command.CLEANED_PATH
        with patch.object(command, "ROOT", self.root), redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(command.main(), 1)
            self.assertIn("cleaned_papers.json", errors.getvalue())
            (self.root / command.RAW_PATH).write_bytes(b"[]")
            cleaned.write_bytes(b"[{")
            self.assertEqual(command.main(), 1)
            self.assertIn("Graph build failed", errors.getvalue())
            self.assertFalse((self.root / "outputs" / "knowledge_graph.json").exists())

    def test_upstream_disputed_parent_does_not_become_authoritative(self):
        raw = {
            "metadata_conflicts": {"count": 1, "details": [{
                "entity_type": "topic", "field": "subfield",
                "retained_value": {"id": OA + "subfields/1"},
                "discarded_value": {"id": OA + "subfields/2"},
            }]},
        }
        with self.assertRaisesRegex(ValueError, "disputed taxonomy parent.*collapsed"):
            command.upstream_conflicts(raw)


class SnapshotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        snapshot = (ROOT / command.CLEANED_PATH).read_bytes()
        cls.papers = parse_json(snapshot, command.CLEANED_PATH)
        cls.graph = build_graph(cls.papers, sha256_bytes(snapshot))
        cls.stats = graph_statistics(cls.graph)

    def test_real_snapshot_acceptance_counts(self):
        self.assertEqual(self.stats["work_roles"], {"collected_article": 100, "external_stub": 8576})
        self.assertEqual(self.stats["nodes_by_kind"], {
            "Work": 8676, "Author": 353, "Authorship": 382, "Institution": 217,
            "ResearchTopic": 140, "Subfield": 55, "Field": 20, "Domain": 4,
            "Keyword": 547, "PublicationSource": 188, "ResearchMethod": 0, "KnowledgeClass": 14,
        })
        self.assertEqual(self.stats["unresolved_authorships"], 18)
        self.assertEqual(self.stats["scoped_observations"]["source"], 31)
        self.assertEqual(self.stats["citations"], {"internal": 38, "external": 9529})
        self.assertEqual(self.stats["conflicts"], [])
        self.assertEqual(self.stats["edges_by_predicate"], {
            "HAS_AUTHORSHIP": 382, "HAS_AUTHOR": 364, "HAS_AFFILIATION": 520, "HAS_TOPIC": 300,
            "HAS_KEYWORD": 758, "PART_OF": 215, "CITES": 9567, "HAS_SOURCE": 332,
            "IS_A": 13, "INSTANCE_OF": 10582, "DESCRIBES_METHOD": 0, "MENTIONS_METHOD": 0, "USES_METHOD": 0,
        })

    def test_all_observed_relationships_match_independent_input_projection(self):
        expected = defaultdict(set)
        works = set()
        for row in self.papers:
            work = row["id"]
            works.add(work)
            for index, author in enumerate(row["authors"]):
                key = ("authorship", work, "author", author["id"]) if author["id"] else ("authorship", work, "row", index)
                expected["HAS_AUTHORSHIP"].add((work, key))
                if author["id"]:
                    expected["HAS_AUTHOR"].add((key, author["id"]))
                for institution in author["institutions"]:
                    expected["HAS_AFFILIATION"].add((key, institution["id"]))
            for topic_row in row["topics"]:
                expected["HAS_TOPIC"].add((work, topic_row["id"]))
                chain = [topic_row["id"]] + [topic_row[name]["id"] for name in ("subfield", "field", "domain")]
                expected["PART_OF"].update(pairwise(chain))
            for keyword in row["keywords"]:
                expected["HAS_KEYWORD"].add((work, keyword["id"]))
            for index, location in enumerate(row["publication_sources"]):
                identifier = location["id"] or ("observation", "source", work, index)
                expected["HAS_SOURCE"].add((work, identifier))
                edge = self.graph.edges[work, identifier, "HAS_SOURCE"]
                self.assertEqual((edge["is_primary"], edge["has_published_location"]),
                                 (location["is_primary"], location["has_published_location"]))
            for target in row["referenced_work_ids"]:
                expected["CITES"].add((work, target))
                works.add(target)

        for predicate, facts in expected.items():
            with self.subTest(predicate=predicate):
                self.assertEqual(facts, {(u, v) for u, v, key in self.graph.edges(keys=True) if key == predicate})
        self.assertEqual(works, {key for key, attrs in self.graph.nodes(data=True) if attrs["kind"] == "Work"})
        individual_keys = works | {key for predicate, facts in expected.items() for pair in facts for key in pair}
        class_catalogue_size = 14  # The distinct classes in the approved class diagram.
        self.assertEqual(self.stats["nodes"], len(individual_keys) + class_catalogue_size)
        self.assertEqual(self.stats["edges"], sum(map(len, expected.values())) + len(individual_keys) + class_catalogue_size - 1)

    def test_citation_and_affiliation_evidence_points_to_original_values(self):
        evidence = self.graph.graph["evidence"]
        for source_id, target, predicate, attrs in self.graph.edges(keys=True, data=True):
            if predicate == "CITES":
                for ref in attrs["evidence"]:
                    self.assertEqual(evidence[ref]["work_id"], source_id)
                    self.assertEqual(resolve_pointer(self.papers, evidence[ref]["pointer"]), target)
            if predicate == "HAS_AFFILIATION":
                for ref in attrs["evidence"]:
                    self.assertEqual(evidence[ref]["work_id"], source_id[1])
                    self.assertEqual(resolve_pointer(self.papers, evidence[ref]["pointer"])["id"], target)


if __name__ == "__main__":
    unittest.main()
