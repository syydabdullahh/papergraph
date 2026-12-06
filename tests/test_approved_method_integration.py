"""Regression tests for the project owner's approved Step 47 release."""

import copy
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from src.graph_schema import GraphValidationError
from src.knowledge_graph import graph_json, graph_statistics, sha256_bytes
from src.method_evidence import vocabulary_entries
from src.method_integration import (
    CLEANED_PATH,
    ENRICHED_PATH,
    ENRICHED_REPORT,
    _current_inputs,
    integrate,
    load_current_enrichment,
    publish,
    vocabulary_content_sha256,
)
from src.reasoning_engine import (
    ReasoningEngine,
    verify_citation_result,
    verify_inference,
)
from src.run_reasoning import real_examples

ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT / "data/method_review_ledger.json"
OA = "https://openalex.org/"
BARBOZA, SNYDER, GU = (OA + work for work in ("W2606916050", "W2020786104", "W4205539948"))
KEYWORD = OA + "keywords/logistic-regression"
METHOD_CLASS = ("class", "ResearchMethod")
OWNER = "Syed Abdullah Bin Masood"
PUBLIC_EDGES = {
    "47-01": (KEYWORD, ("method", "m0003"), "DESCRIBES_METHOD"),
}
WITHHELD_EDGES = {
    "47-02": (BARBOZA, ("method", "m0003"), "MENTIONS_METHOD"),
    "47-03": (BARBOZA, ("method", "m0004"), "USES_METHOD"),
    "47-04": (SNYDER, ("method", "m0002"), "USES_METHOD"),
    "47-05": (SNYDER, ("method", "m0005"), "USES_METHOD"),
    "47-06": (GU, ("method", "m0004"), "MENTIONS_METHOD"),
}


class ApprovedIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.baseline, _, cls.vocabulary, cls.methods, cls.sources, _, cls.ledger, cls.authority = _current_inputs(
            ROOT, LEDGER
        )
        cls.result = integrate(cls.baseline, cls.vocabulary, cls.ledger, cls.sources)
        cls.restored = load_current_enrichment(ROOT, LEDGER)

    def test_release_preserves_original_vocabulary_and_binds_owner_approvals(self):
        archive = (ROOT / "data/research_method_vocabulary_v0.2.0.json").read_bytes()
        queue_bytes = (ROOT / "outputs/method_approval_queue.json").read_bytes()
        queue = json.loads(queue_bytes)
        self.assertEqual(sha256_bytes(archive), queue["vocabulary_sha256"])
        prepared = self.ledger["approval"]["prepared_queue"]
        self.assertEqual(queue["distribution"], "public_derivative")
        self.assertEqual(queue["historical_queue_sha256"], prepared["sha256"])
        self.assertEqual(sha256_bytes(queue_bytes), prepared["public_derivative_sha256"])
        self.assertNotEqual(prepared["sha256"], prepared["public_derivative_sha256"])
        self.assertEqual(self.ledger["approval"]["reviewer"], OWNER)
        self.assertEqual(self.ledger["approval"]["reviewer_role"], "project_owner")
        self.assertNotIn("reviewer_registration_id", self.ledger["approval"])
        prior = vocabulary_entries(json.loads(archive))
        self.assertEqual(self.vocabulary["version"], "0.3.0")
        self.assertEqual(set(prior), set(self.methods))
        self.assertEqual(self.methods["m0001"], prior["m0001"])
        self.assertEqual(self.methods["m0001"]["approval_status"], "proposed")
        self.assertNotIn(("method", "m0001"), self.restored)
        definition = self.methods["m0003"]["definition"]
        self.assertIn("logit link to map the outcome probability to the linear predictor", definition)
        self.assertIn("Its inverse, the logistic function, maps the linear predictor to a probability", definition)
        for method_id in ("m0002", "m0003", "m0004", "m0005"):
            with self.subTest(method_id=method_id):
                entry = self.methods[method_id]
                self.assertEqual(entry["approval_status"], "approved")
                approval = entry["approval"]
                self.assertEqual(approval["reviewer"], OWNER)
                self.assertEqual(approval["reviewer_role"], "project_owner")
                self.assertNotIn("reviewer_registration_id", approval)
                self.assertEqual(approval["vocabulary_release"], "0.3.0")
                self.assertEqual(approval["content_sha256"], vocabulary_content_sha256("0.3.0", entry))
                self.assertNotEqual(approval["content_sha256"], vocabulary_content_sha256("0.2.0", entry))
                self.assertEqual(self.restored.nodes["method", method_id]["evidence"], [approval["review_id"]])
                self.assertEqual(self.restored.graph["evidence"][approval["review_id"]]["content_sha256"],
                                 approval["content_sha256"])

    def test_integrates_exactly_approved_claims_without_altering_baseline_facts(self):
        baseline, enriched = self.baseline, self.restored
        new_methods = {("method", accession) for accession in ("m0002", "m0003", "m0004", "m0005")}
        self.assertEqual(set(enriched) - set(baseline), new_methods)
        self.assertEqual({key: enriched.nodes[key] for key in baseline}, dict(baseline.nodes(data=True)))
        baseline_edges = set(baseline.edges(keys=True))
        class_edges = {(key, METHOD_CLASS, "INSTANCE_OF") for key in new_methods}
        self.assertEqual(set(enriched.edges(keys=True)) - baseline_edges, set(PUBLIC_EDGES.values()) | class_edges)
        self.assertTrue(all(enriched.edges[edge] == baseline.edges[edge] for edge in baseline_edges))
        baseline_evidence = baseline.graph["evidence"]
        enriched_evidence = enriched.graph["evidence"]
        self.assertEqual({ref: enriched_evidence[ref] for ref in baseline_evidence}, baseline_evidence)
        self.assertEqual(enriched_evidence.keys() - baseline_evidence.keys(), self.result.approvals.keys())
        self.assertEqual(len(self.result.approvals), 5)
        self.assertEqual({row["review_id"]: row["outcome"] for row in self.result.decisions},
                         dict.fromkeys(PUBLIC_EDGES, "accepted"))
        for ref, edge in PUBLIC_EDGES.items():
            self.assertEqual(enriched.edges[edge]["evidence"], [ref])
        withheld = self.ledger["public_release"]["withheld_reviews"]
        self.assertEqual({row["review_id"]: (row["historical_status"], row["public_status"]) for row in withheld},
                         dict.fromkeys(WITHHELD_EDGES, ("accepted", "withheld_for_redistribution")))
        for ref, edge in WITHHELD_EDGES.items():
            self.assertFalse(enriched.has_edge(*edge))
            self.assertNotIn(ref, enriched_evidence)

    def test_each_activated_edge_traces_to_its_approved_source_span(self):
        queue = json.loads((ROOT / "outputs/method_approval_queue.json").read_bytes())
        queued = {row["review_id"]: row for row in queue["records"]}
        reviewed = {row["review_id"]: row for row in self.ledger["records"]}
        for ref, (subject, (_, method_id), _) in PUBLIC_EDGES.items():
            with self.subTest(review_id=ref):
                evidence = self.restored.graph["evidence"][ref]
                locator = evidence["source"]
                original_locator = queued[ref]["source"]
                self.assertEqual(locator, reviewed[ref]["source"])
                self.assertNotEqual(locator["snapshot_sha256"], original_locator["snapshot_sha256"])
                self.assertEqual({**locator, "snapshot_sha256": original_locator["snapshot_sha256"]},
                                 original_locator)
                self.assertEqual(evidence["scope"], queued[ref]["scope"])
                self.assertEqual(evidence["reviewer"], OWNER)
                self.assertEqual(evidence["reviewer_role"], "project_owner")
                self.assertNotIn("reviewer_registration_id", reviewed[ref])
                self.assertNotIn("reviewer_registration_id", evidence)
                self.assertEqual(evidence["vocabulary_release"], "0.3.0")
                self.assertEqual(evidence["vocabulary_content_sha256"],
                                 self.methods[method_id]["approval"]["content_sha256"])
                source = self.sources[locator["path"], locator["pointer"]]
                start, end = locator["span"]
                self.assertEqual(source.locate(start, end), locator)
                self.assertEqual(evidence["paper_id"], source.paper_id)
                self.assertEqual(source.text[start:end], "logistic regression")
                self.assertEqual(source.subject, subject)
                self.assertEqual(source.paper_id, BARBOZA)
                self.assertEqual(source.pointer, "/30/keywords/18/name")

    def test_stale_release_and_content_bindings_are_rejected(self):
        old_release = copy.deepcopy(self.vocabulary)
        old_release["version"] = "0.2.0"
        with self.assertRaisesRegex(GraphValidationError, "approval does not match vocabulary content and release"):
            integrate(self.baseline, old_release, self.ledger, self.sources)
        stale = {
            "vocabulary_release": ("0.2.0", "Review uses a different vocabulary release"),
            "vocabulary_content_sha256": (vocabulary_content_sha256("0.2.0", self.methods["m0003"]),
                                          "Review does not match vocabulary content"),
        }
        for field, (value, reason) in stale.items():
            with self.subTest(field=field):
                ledger = copy.deepcopy(self.ledger)
                ledger["records"][0][field] = value
                result = integrate(self.baseline, self.vocabulary, ledger, self.sources)
                decision, = result.decisions
                self.assertEqual(decision["outcome"], "rejected")
                self.assertEqual(decision["reason"], reason)
                self.assertFalse(result.graph.has_edge(*PUBLIC_EDGES["47-01"]))

    def test_published_graph_round_trips_with_its_original_authority(self):
        data = (ROOT / ENRICHED_PATH).read_bytes()
        report = json.loads((ROOT / ENRICHED_REPORT).read_bytes())
        self.assertEqual(report["validation"], {"status": "passed", "round_trip_equal": True})
        self.assertEqual(report["authority_sha256"], self.authority)
        self.assertEqual(report["execution"], {"graph_sha256": sha256_bytes(data), "graph_bytes": len(data)})
        self.assertEqual(graph_json(self.restored), data)
        self.assertEqual(graph_json(self.result.graph), data)
        stats = graph_statistics(self.restored)
        for key in ("nodes", "edges", "evidence_records", "citations", "work_roles"):
            self.assertEqual(report[key], stats[key])

    def test_publication_stages_sibling_files_and_commits_report_last(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        snapshot = root / CLEANED_PATH
        snapshot.parent.mkdir()
        snapshot.write_bytes((ROOT / CLEANED_PATH).read_bytes())
        graph_path, report_path = root / ENRICHED_PATH, root / ENRICHED_REPORT
        replace_calls = []
        replace = Path.replace

        def record_replace(staged, target):
            replace_calls.append((staged.parent, target))
            return replace(staged, target)

        with patch.object(Path, "replace", autospec=True, side_effect=record_replace):
            execution = publish(root, self.result, self.authority["baseline"], self.authority)

        self.assertEqual(replace_calls, [(graph_path.parent, graph_path), (report_path.parent, report_path)])
        self.assertEqual(set(graph_path.parent.iterdir()), {graph_path, report_path})
        self.assertEqual(execution["graph_sha256"], sha256_bytes(graph_path.read_bytes()))
        self.assertEqual(json.loads(report_path.read_bytes())["execution"], execution)

    def test_all_nine_real_data_reasoning_results_and_proofs_are_preserved(self):
        original_engine = ReasoningEngine(self.baseline)
        enriched_engine = ReasoningEngine(self.restored, approved_methods=self.result.methods,
                                          approved_reviews=self.result.approvals)
        original = real_examples(self.baseline, original_engine)
        enriched = real_examples(self.restored, enriched_engine)
        self.assertEqual(set(enriched), {f"R{index}" for index in range(1, 10)})
        for rule_id, demo in enriched.items():
            with self.subTest(rule_id=rule_id):
                prior = original[rule_id]
                self.assertIsNotNone(demo)
                self.assertIsNotNone(prior)
                self.assertEqual(demo.inputs, prior.inputs)
                result = demo.operation()
                self.assertEqual(result, prior.operation())
                self.assertIn(demo.conclusion, result.conclusions)
                if rule_id == "R6":
                    verify_citation_result(self.restored, demo.inputs[0], result)
                else:
                    for conclusion in result.conclusions:
                        verify_inference(self.restored, conclusion)
