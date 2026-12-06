"""Explicitly synthetic review fixtures and baseline method discovery tests."""

import copy
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from src.graph_schema import GraphValidationError
from src.knowledge_graph import (
    build_graph,
    graph_json,
    load_graph,
    save_graph,
    sha256_bytes,
)
from src.method_evidence import (
    EXTERNAL_REGISTRY_PATH,
    RAW_PATH,
    REVIEW_STATES,
    discover,
    explicit_usage_signal,
    external_sources,
    reconstruct_abstract,
    snapshot_sources,
    vocabulary_entries,
)
from src.method_integration import (
    BASELINE_PATH,
    CLEANED_PATH,
    ENRICHED_PATH,
    ENRICHED_REPORT,
    integrate,
    publish,
    run,
    vocabulary_content_sha256,
)
from src.reasoning_engine import ReasoningEngine

ROOT = Path(__file__).resolve().parents[1]
OA = "https://openalex.org/"
P1, P2, EXTERNAL = (OA + f"W{i}" for i in (1, 2, 3))
KEYWORD = OA + "keywords/logistic-regression"
M3 = ("method", "m0003")
FIXTURE_DOI = "https://doi.org/10.1234/synthetic"
VOCABULARY = json.loads((ROOT / "data/research_method_vocabulary_v0.2.0.json").read_bytes())
M3_CONTENT_SHA256 = vocabulary_content_sha256(VOCABULARY["version"], vocabulary_entries(VOCABULARY)["m0003"])
USAGE = "Synthetic fixture: We applied logistic regression to the training data."


def snapshot_fixture(text=USAGE):
    """Build private test data. The ledger origin labels it synthetic."""
    rows = [
        {"id": paper, "type": "article", "title": "Synthetic logistic regression fixture",
         "doi": FIXTURE_DOI if paper == P1 else None,
         "authors": [{"id": OA + f"A{i}", "name": "Synthetic author",
                      "institutions": [{"id": OA + "I1", "name": "Synthetic institution"}]}],
         "topics": [{"id": OA + "T1", "name": "Synthetic topic",
                     "subfield": {"id": OA + "subfields/1", "name": "Synthetic subfield"}}],
         "keywords": [{"id": KEYWORD, "name": "logistic regression"}],
         "publication_sources": [], "referenced_work_ids": [EXTERNAL]}
        for i, paper in enumerate((P1, P2), 1)
    ]
    inverted = {}
    if text:
        for pos, token in enumerate(text.split()):
            inverted.setdefault(token, []).append(pos)
    raw = [{"id": P1, "doi": FIXTURE_DOI, "abstract_inverted_index": inverted},
           {"id": P2, "abstract_inverted_index": None}]
    raw_bytes = json.dumps(raw).encode()
    cleaned_bytes = json.dumps(rows).encode()
    clean_digest = sha256_bytes(cleaned_bytes)
    graph = build_graph(rows, clean_digest)
    sources, paper_metadata = snapshot_sources(raw, rows, sha256_bytes(raw_bytes), clean_digest, CLEANED_PATH)
    return graph, sources, paper_metadata, cleaned_bytes


def vocabulary_fixture():
    vocabulary = copy.deepcopy(VOCABULARY)
    method = next(entry for entry in vocabulary["entries"] if entry["id"] == "m0003")
    method["approval_status"] = "approved"
    method["approval"] = {"review_id": "vocabulary-synthetic", "reviewer": "Synthetic curator",
                          "review_date": "2026-06-01", "rationale": "Fixture only", "reference": "Synthetic vocabulary",
                          "vocabulary_release": vocabulary["version"],
                          "content_sha256": vocabulary_content_sha256(vocabulary["version"], method)}
    return vocabulary


def review(material, **changes):
    return {
        "review_id": "review-synthetic", "status": "accepted", "paper_id": P1, "method_id": "m0003",
        "predicate": "USES_METHOD", "vocabulary_release": VOCABULARY["version"],
        "vocabulary_content_sha256": M3_CONTENT_SHA256,
        "reviewer": "Synthetic reviewer", "review_date": "2026-06-01", "rationale": "Fixture only",
        "scope": "synthetic model evaluation", "context": "own_performed", "attribution": "Synthetic fixture authors",
        "access_date": "2026-06-01", "text_kind": "excerpt", "passage_or_paraphrase": material.text,
        "source": material.locate(0, len(material.text)), **changes,
    }


def evaluate(graph, sources, *records, vocabulary=None):
    return integrate(graph, vocabulary if vocabulary is not None else vocabulary_fixture(),
                     {"origin": "synthetic", "records": list(records)}, sources)


class DiscoveryTests(unittest.TestCase):
    def test_reconstruction_orders_tokens_and_preserves_repetition_and_punctuation(self):
        index = {"again": [2], "We": [0], "test": [1, 3], "ends.": [4]}
        self.assertEqual(reconstruct_abstract(index), "We test again test ends.")
        self.assertIsNone(reconstruct_abstract(None))
        self.assertIsNone(reconstruct_abstract({}))

    def test_reconstruction_rejects_missing_duplicate_or_invalid_positions(self):
        for index in ({"word": [1]}, {"one": [0], "two": [0]}, {"word": [True]}, {"word": []}, []):
            with self.subTest(index=index), self.assertRaises(GraphValidationError):
                reconstruct_abstract(index)

    def test_aliases_and_ambiguous_terms_are_discovery_states_only(self):
        graph, sources, papers, _ = snapshot_fixture(
            "Synthetic: clustering, LR, cross-validation, k-means, 10-fold cross-validation and logistic regression.",
        )
        findings = discover(sources, vocabulary_entries(VOCABULARY))
        hits = {(item["matched_term"], item["state"], item["method_id"]) for item in findings
                if item["source"]["kind"] == "abstract"}
        self.assertIn(("clustering", "ambiguous", "m0001"), hits)
        self.assertIn(("LR", "ambiguous", "m0003"), hits)
        self.assertIn(("cross-validation", "ambiguous", "m0002"), hits)
        self.assertIn(("10-fold cross-validation", "unassessed", "m0002"), hits)
        self.assertIn(("k-means", "unassessed", "m0001"), hits)
        self.assertNotIn(("regression", "ambiguous", "m0003"), hits)
        self.assertEqual(papers[P2]["abstract_status"], "unavailable")
        self.assertEqual(evaluate(graph, sources).graph, graph)

    def test_source_locator_recovers_exact_candidate_and_does_not_bind_other_papers(self):
        _, sources, _, _ = snapshot_fixture()
        for candidate in discover(sources, vocabulary_entries(VOCABULARY)):
            locator = candidate["source"]
            source = sources[locator["path"], locator["pointer"]]
            start, end = locator["span"]
            self.assertEqual(source.text[start:end], candidate["matched_term"])
            self.assertEqual(source.paper_id, candidate["paper_id"])
            self.assertEqual(source.locate(start, end), locator)


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.graph, self.sources, _, self.cleaned = snapshot_fixture()
        self.abstract = self.sources[RAW_PATH, "/0/abstract_inverted_index"]

    def test_valid_usage_has_provenance_and_no_unreviewed_mention(self):
        result = evaluate(self.graph, self.sources, review(self.abstract))
        self.assertEqual(result.decisions[0]["outcome"], "accepted")
        self.assertTrue(result.graph.has_edge(P1, M3, "USES_METHOD"))
        self.assertFalse(result.graph.has_edge(P1, M3, "MENTIONS_METHOD"))
        ref = result.graph.edges[P1, M3, "USES_METHOD"]["evidence"][0]
        evidence = result.approvals[ref]
        self.assertEqual(evidence["source"], self.abstract.locate(0, len(self.abstract.text)))
        self.assertEqual(result.graph.graph["evidence"][ref]["paper_id"], P1)
        self.assertFalse(self.graph.has_node(M3))

    def test_accepted_relationships_reject_missing_vocabulary_checksum(self):
        for predicate, source in (
            ("DESCRIBES_METHOD", self.sources[CLEANED_PATH, "/0/keywords/0/name"]),
            ("MENTIONS_METHOD", self.sources[CLEANED_PATH, "/0/title"]),
            ("USES_METHOD", self.abstract),
        ):
            with self.subTest(predicate=predicate):
                record = review(source, predicate=predicate)
                del record["vocabulary_content_sha256"]
                result = evaluate(self.graph, self.sources, record)
                self.assertEqual(result.decisions[0]["outcome"], "rejected")
                self.assertIn("requires vocabulary_content_sha256", result.decisions[0]["reason"])
                self.assertIs(result.graph, self.graph)
                self.assertFalse(result.approvals)

    def test_accepted_relationship_rejects_incorrect_vocabulary_checksum(self):
        wrong_digest = vocabulary_content_sha256("different-release", vocabulary_entries(VOCABULARY)["m0003"])
        result = evaluate(self.graph, self.sources, review(self.abstract, vocabulary_content_sha256=wrong_digest))
        self.assertEqual(result.decisions[0]["outcome"], "rejected")
        self.assertEqual(result.decisions[0]["reason"], "Review does not match vocabulary content")
        self.assertIs(result.graph, self.graph)
        self.assertFalse(result.approvals)

    def test_descriptor_and_title_mention_are_distinct_from_usage(self):
        keyword = self.sources[CLEANED_PATH, "/0/keywords/0/name"]
        title = self.sources[CLEANED_PATH, "/0/title"]
        outcome = evaluate(
            self.graph, self.sources,
            review(keyword, review_id="desc", predicate="DESCRIBES_METHOD"),
            review(title, review_id="mention", predicate="MENTIONS_METHOD", context="background"),
            review(title, review_id="usage"),
        )
        self.assertTrue(outcome.graph.has_edge(KEYWORD, M3, "DESCRIBES_METHOD"))
        self.assertTrue(outcome.graph.has_edge(P1, M3, "MENTIONS_METHOD"))
        self.assertFalse(outcome.graph.has_edge(P1, M3, "USES_METHOD"))
        self.assertEqual([row["outcome"] for row in outcome.decisions], ["accepted", "accepted", "rejected"])

    def test_background_cited_future_and_negated_passages_cannot_assert_usage(self):
        scenarios = (
            ("background", "Synthetic: Logistic regression is a commonly used model."),
            ("prior_work", "Synthetic: Earlier researchers applied logistic regression."),
            ("future_work", "Synthetic: We will use logistic regression in future work."),
            ("negated", "Synthetic: We did not use logistic regression."),
        )
        for context, text in scenarios:
            graph, sources, _, _ = snapshot_fixture(text)
            source = sources[RAW_PATH, "/0/abstract_inverted_index"]
            for classification in (context, "own_performed"):
                with self.subTest(context=context, classification=classification):
                    result = evaluate(graph, sources, review(source, context=classification))
                    self.assertEqual(result.decisions[0]["outcome"], "rejected")
                    self.assertFalse(result.graph.has_node(M3))
            mention = evaluate(graph, sources, review(source, context=context, predicate="MENTIONS_METHOD"))
            self.assertTrue(mention.graph.has_edge(P1, M3, "MENTIONS_METHOD"))
            self.assertFalse(mention.graph.has_edge(P1, M3, "USES_METHOD"))

    def test_unapproved_method_and_inactive_review_states_make_no_assertions(self):
        result = evaluate(self.graph, self.sources, review(self.abstract), vocabulary=VOCABULARY)
        self.assertIn("not approved", result.decisions[0]["reason"])
        for status in REVIEW_STATES - {"accepted", "contested"}:
            with self.subTest(status=status):
                result = evaluate(self.graph, self.sources, review(self.abstract, status=status))
                self.assertEqual(result.decisions[0]["outcome"], "inactive")
                self.assertFalse(result.graph.has_node(M3))

    def test_ambiguous_or_missing_text_cannot_be_approved(self):
        graph, sources, _, _ = snapshot_fixture("Synthetic: We applied LR.")
        source = sources[RAW_PATH, "/0/abstract_inverted_index"]
        for record, message in ((review(source), "unambiguously"),
                                (review(source, source=None), "source: expected")):
            with self.subTest(record=record):
                self.assertIn(message, evaluate(graph, sources, record).decisions[0]["reason"])

    def test_wrong_paper_pointer_hash_and_excerpt_are_rejected(self):
        entry = review(self.abstract)
        records = (
            (dict(entry, paper_id=P2), "different paper"),
            (dict(entry, source={**entry["source"], "text_sha256": "0" * 64}), "checksum mismatch"),
            (dict(entry, source={**entry["source"], "pointer": "/99/missing"}), "Unknown local source"),
            (dict(entry, passage_or_paraphrase="Synthetic altered excerpt"), "Excerpt must match"),
        )
        for row, reason in records:
            with self.subTest(reason=reason):
                self.assertIn(reason, evaluate(self.graph, self.sources, row).decisions[0]["reason"])

    def test_scope_conflicts_withhold_usage_until_a_second_review_resolves_them(self):
        accepted = review(self.abstract, review_id="accept")
        contested = review(self.abstract, review_id="contest", status="contested", reviewer="Synthetic second")
        blocked = evaluate(self.graph, self.sources, accepted, contested)
        self.assertEqual(blocked.decisions[0]["outcome"], "withheld")
        self.assertEqual(blocked.decisions[1]["evidence"]["status"], "contested")
        self.assertFalse(blocked.graph.has_node(M3))
        resolved = evaluate(self.graph, self.sources, accepted, contested, review(
            self.abstract, review_id="resolution", reviewer="Synthetic adjudicator", resolves=["contest"],
        ))
        self.assertTrue(resolved.graph.has_edge(P1, M3, "USES_METHOD"))
        self.assertEqual(resolved.graph.edges[P1, M3, "USES_METHOD"]["evidence"], ["resolution"])
        with self.assertRaisesRegex(GraphValidationError, "second reviewer"):
            evaluate(self.graph, self.sources, contested, review(
                self.abstract, reviewer="Synthetic second", resolves=["contest"],
            ))

    def test_negated_assessment_only_withholds_the_conflicting_scope(self):
        graph, sources, _, _ = snapshot_fixture(USAGE + " We did not use logistic regression for inference.")
        abstract = sources[RAW_PATH, "/0/abstract_inverted_index"]
        positive = review(abstract, review_id="positive")
        negative = review(abstract, review_id="negative", status="reviewed_insufficient", context="negated",
                          source=abstract.locate(len(USAGE) + 1, len(abstract.text)),
                          passage_or_paraphrase=abstract.text[len(USAGE) + 1:])
        other = review(abstract, review_id="other", scope="independently scoped fixture")
        result = evaluate(graph, sources, positive, negative, other)
        self.assertEqual(result.graph.edges[P1, M3, "USES_METHOD"]["evidence"], ["other"])
        self.assertEqual(next(item for item in result.decisions if item["review_id"] == "positive")["outcome"], "withheld")

    def test_deduplication_is_deterministic_and_preserves_existing_facts(self):
        first = review(self.abstract, review_id="first")
        second = review(self.abstract, review_id="second", reviewer="Synthetic second")
        before = graph_json(self.graph)
        result = evaluate(self.graph, self.sources, first, second)
        reversed_result = evaluate(self.graph, self.sources, second, first)
        self.assertEqual(graph_json(result.graph), graph_json(reversed_result.graph))
        self.assertEqual(result.graph.edges[P1, M3, "USES_METHOD"]["evidence"], ["first", "second"])
        self.assertEqual(graph_json(self.graph), before)
        for key, attrs in self.graph.nodes(data=True):
            self.assertEqual(result.graph.nodes[key], attrs)
        for source, target, key, attrs in self.graph.edges(keys=True, data=True):
            self.assertEqual(result.graph.edges[source, target, key], attrs)
        with self.assertRaisesRegex(GraphValidationError, "duplicate review ID"):
            evaluate(self.graph, self.sources, first, first)

    def test_private_round_trip_and_no_synthetic_publication(self):
        result = evaluate(self.graph, self.sources, review(self.abstract))
        with TemporaryDirectory() as directory:
            root = Path(directory)
            graph = root / "private_fixture.json"
            snapshot = root / "cleaned_fixture.json"
            snapshot.write_bytes(self.cleaned)
            kwargs = {"approved_methods": result.methods, "approved_reviews": result.approvals}
            save_graph(graph, result.graph, **kwargs)
            self.assertEqual(graph_json(load_graph(graph, snapshot_path=snapshot, **kwargs)), graph_json(result.graph))
            with self.assertRaisesRegex(GraphValidationError, "Synthetic evidence cannot be published"):
                publish(root, result, "synthetic")
            self.assertFalse((root / ENRICHED_PATH).exists())

    def test_all_nine_reasoning_views_are_preserved_after_enrichment(self):
        result = evaluate(self.graph, self.sources, review(self.abstract))
        before = ReasoningEngine(self.graph)
        after = ReasoningEngine(result.graph, approved_methods=result.methods, approved_reviews=result.approvals)
        for method, args in (
            ("subclass_ancestors", (("class", "Work"),)), ("inherited_classes", (P1,)),
            ("broader_taxonomy", (OA + "T1",)), ("indexed_categories", (P1,)), ("credited_authors", (P1,)),
            ("citation_reachability", (P1,)), ("represented_institutions", (P1,)),
            ("coauthors", (P1, OA + "A1")), ("shared_references", (P1, P2)),
        ):
            with self.subTest(method=method):
                self.assertEqual(getattr(before, method)(*args), getattr(after, method)(*args))

    def test_vocabulary_approval_is_bound_to_semantics_and_release(self):
        for mutation in ("release", "definition", "aliases", "ambiguous_terms", "exclude"):
            vocabulary = vocabulary_fixture()
            method = vocabulary["entries"][2]
            if mutation == "release":
                vocabulary["version"] = "synthetic-next"
            elif isinstance(method[mutation], list):
                method[mutation].append("synthetic replacement")
            else:
                method[mutation] = "synthetic replacement"
            with self.subTest(mutation=mutation), self.assertRaisesRegex(GraphValidationError, "content and release"):
                evaluate(self.graph, self.sources, review(self.abstract), vocabulary=vocabulary)

    def test_usage_rejects_unrelated_actions_misattribution_and_cropped_negation(self):
        for text in (
            "We trained a neural network and logistic regression was cited.",
            "We used neural networks to compare our work with logistic regression.",
            "According to the cited authors: we applied logistic regression.",
            "Cited researchers: we applied logistic regression.",
            "We did not use logistic regression, but we evaluated a decision tree.",
            "We applied logistic regression as a hypothetical example.",
        ):
            graph, sources, _, _ = snapshot_fixture(text)
            source = sources[RAW_PATH, "/0/abstract_inverted_index"]
            with self.subTest(text=text):
                self.assertEqual(evaluate(graph, sources, review(source)).decisions[0]["outcome"], "rejected")
        graph, sources, _, _ = snapshot_fixture("According to the cited authors: we applied logistic regression.")
        source = sources[RAW_PATH, "/0/abstract_inverted_index"]
        start = source.text.index("we applied")
        cropped = review(source, source=source.locate(start, len(source.text)),
                         passage_or_paraphrase=source.text[start:])
        self.assertIn("surrounding context", evaluate(graph, sources, cropped).decisions[0]["reason"])
        outcome = evaluate(self.graph, self.sources, review(self.abstract, scope="whole paper"))
        self.assertIn("specific study scope", outcome.decisions[0]["reason"])

    def test_invalid_competitor_remains_blocking_and_cannot_be_adjudicated_as_valid(self):
        accepted = review(self.abstract, review_id="accept", scope="synthetic-model evaluation")
        invalid = review(self.abstract, review_id="contested", status="contested", source=None,
                         scope="SYNTHETIC model evaluation")
        result = evaluate(self.graph, self.sources, accepted, invalid)
        self.assertEqual([row["outcome"] for row in result.decisions], ["withheld", "rejected"])
        self.assertEqual(result.decisions[0]["competing_review_ids"], ["contested"])
        self.assertFalse(result.graph.has_edge(P1, M3, "USES_METHOD"))
        with self.assertRaisesRegex(GraphValidationError, "valid disputes"):
            evaluate(self.graph, self.sources, {**accepted, "resolves": ["contested"]}, invalid)
        ambiguous = {**invalid, "scope": None}
        other = {**accepted, "scope": "independently scoped fixture"}
        self.assertEqual(evaluate(self.graph, self.sources, other, ambiguous).decisions[0]["outcome"], "withheld")
        for changes, error in (({"predicate": None}, "valid predicate"), ({"paper_id": "wrong"}, "collected paper")):
            with self.subTest(changes=changes), self.assertRaisesRegex(GraphValidationError, error):
                evaluate(self.graph, self.sources, accepted, {**invalid, **changes})

    def test_empty_rejected_or_withheld_run_retires_existing_enrichment(self):
        entry = review(self.abstract, review_id="accept")
        competitor = review(self.abstract, review_id="contest", status="contested", source=None)
        results = (
            evaluate(self.graph, self.sources),
            evaluate(self.graph, self.sources, {**entry, "context": "prior_work"}),
            evaluate(self.graph, self.sources, entry, competitor),
        )
        for result in results:
            with TemporaryDirectory() as folder:
                root = Path(folder)
                (root / "outputs").mkdir()
                (root / ENRICHED_PATH).write_text("synthetic stale graph", encoding="utf-8")
                (root / ENRICHED_REPORT).write_text("synthetic stale report", encoding="utf-8")
                self.assertIsNone(publish(root, result, "synthetic"))
                self.assertFalse((root / ENRICHED_PATH).exists())
                self.assertFalse((root / ENRICHED_REPORT).exists())

    def test_enriched_loader_rejects_old_or_missing_authority(self):
        result = evaluate(self.graph, self.sources, review(self.abstract))
        with TemporaryDirectory() as folder:
            root = Path(folder)
            output = root / ENRICHED_PATH
            output.parent.mkdir()
            data = graph_json(result.graph)
            output.write_bytes(data)
            report = {
                "nodes": result.graph.number_of_nodes(), "edges": result.graph.number_of_edges(),
                "execution": {"graph_sha256": sha256_bytes(data), "graph_bytes": len(data)},
                "validation": {"status": "passed"}, "authority_sha256": {"reviews": "synthetic current ledger"},
            }
            report_path = root / ENRICHED_REPORT
            report_path.write_text(json.dumps(report), encoding="utf-8")
            kwargs = {"approved_methods": result.methods, "approved_reviews": result.approvals}
            for authority in (None, {"reviews": "synthetic changed ledger"}):
                with self.subTest(authority=authority), self.assertRaisesRegex(GraphValidationError, "authority"):
                    load_graph(output, authority_sha256=authority, **kwargs)
            self.assertEqual(graph_json(load_graph(output, authority_sha256=report["authority_sha256"], **kwargs)), data)
            report_path.unlink()
            with self.assertRaisesRegex(GraphValidationError, "report is missing"):
                load_graph(output, authority_sha256=report["authority_sha256"], **kwargs)

    def test_failed_refresh_invalidates_previous_commit_before_reading_inputs(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            report_path = root / ENRICHED_REPORT
            report_path.parent.mkdir()
            report_path.write_text("synthetic stale commit", encoding="utf-8")
            with self.assertRaises(FileNotFoundError):
                run(root)
            self.assertFalse(report_path.exists())

    def test_external_registry_binds_identity_locator_digest_and_review(self):
        doi = FIXTURE_DOI
        papers = {P1: {"title": "Synthetic article", "doi": doi}, P2: {"title": "Synthetic other", "doi": None}}
        row = {
            "id": "synthetic-external", "paper_id": P1, "title": "Synthetic article", "doi": doi,
            "kind": "publication_text", "access": "open_full_text",
            "url": "https://example.org/synthetic", "identity_url": "https://example.org/synthetic-identity",
            "document_version": "Synthetic v1", "access_date": "2026-06-01",
            "locator": {"section": "Synthetic Methods", "page": 2, "anchor": "We applied"},
            "excerpt": "We applied logistic regression to the training data.",
        }
        row["excerpt_sha256"] = sha256_bytes(row["excerpt"].encode())
        registry = {"format_version": 1, "entries": [row]}
        digest = sha256_bytes(json.dumps(registry).encode())
        sources = external_sources(registry, papers, digest)
        source = sources[EXTERNAL_REGISTRY_PATH, "/entries/0/excerpt"]
        result = evaluate(self.graph, sources, review(source))
        self.assertTrue(result.graph.has_edge(P1, M3, "USES_METHOD"))
        self.assertEqual(result.approvals["review-synthetic"]["reference"], row["url"])
        self.assertEqual(result.approvals["review-synthetic"]["version"], "Synthetic v1")
        with TemporaryDirectory() as folder:
            path = Path(folder) / "private_enrichment.json"
            snapshot = Path(folder) / "cleaned_fixture.json"
            snapshot.write_bytes(self.cleaned)
            options = {"approved_methods": result.methods, "approved_reviews": result.approvals}
            save_graph(path, result.graph, **options)
            self.assertEqual(graph_json(load_graph(path, snapshot_path=snapshot, **options)), graph_json(result.graph))
        for change, message in (({"doi": "https://doi.org/10.1234/other"}, "identity disagrees"),
                                ({"excerpt_sha256": "0" * 64}, "checksum mismatch"),
                                ({"locator": {"section": "Methods", "anchor": "unrelated"}}, "precise locator"),
                                ({"url": "http://example.org/source"}, "invalid HTTPS")):
            with self.subTest(change=change), self.assertRaisesRegex(GraphValidationError, message):
                external_sources({**registry, "entries": [{**row, **change}]}, papers, digest)
        misbound = {**row, "doi": "https://doi.org/10.1234/other"}
        sources = external_sources({**registry, "entries": [misbound]}, {P1: {**papers[P1], "doi": misbound["doi"]}}, digest)
        outcome = evaluate(self.graph, sources, review(sources[EXTERNAL_REGISTRY_PATH, "/entries/0/excerpt"]))
        self.assertIn("DOI does not match the baseline", outcome.decisions[0]["reason"])


class SnapshotTests(unittest.TestCase):
    def test_proposed_vocabulary_and_local_discovery_preserve_the_baseline(self):
        baseline = load_graph(ROOT / BASELINE_PATH, snapshot_path=ROOT / CLEANED_PATH)
        self.assertEqual((baseline.number_of_nodes(), baseline.number_of_edges(), len(baseline.graph["evidence"])),
                         (10596, 23033, 13268))
        self.assertTrue(all(entry["approval_status"] == "proposed" for entry in VOCABULARY["entries"]))
        self.assertFalse(any(attrs["kind"] == "ResearchMethod" for _, attrs in baseline.nodes(data=True)))

    def test_public_registry_has_no_reconstructable_excerpt_sources(self):
        papers = {row["id"]: row for row in json.loads((ROOT / CLEANED_PATH).read_bytes())}
        data = (ROOT / EXTERNAL_REGISTRY_PATH).read_bytes()
        registry = json.loads(data)
        self.assertEqual(registry["distribution"], "public_derivative")
        self.assertEqual(registry["withheld_count"], 5)
        self.assertEqual(registry["entries"], [])
        self.assertEqual(external_sources(registry, papers, sha256_bytes(data)), {})
        method = vocabulary_entries(VOCABULARY)["m0003"]
        self.assertTrue(explicit_usage_signal(USAGE, method))
        self.assertFalse(explicit_usage_signal("Prior studies reported logistic regression.", method))


if __name__ == "__main__":
    unittest.main()
