"""Visual subgraphs preserve the authoritative facts, queries and review provenance."""

import copy
import json
import threading
import unittest
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from test_query_engine import METHOD, P1, synthetic_integration

from src.graph_explorer import (
    DEFAULT_PAPER,
    DEFAULT_PREDICATES,
    MAX_EDGES,
    MAX_NODES,
    GraphExplorer,
    StaleAuthorityError,
)
from src.graph_schema import SIGNATURES, GraphValidationError, decode_id
from src.knowledge_graph import graph_json
from src.query_engine import EntityNotFoundError, QueryEngine, QueryInputError
from src.research_discovery import ResearchDiscovery, recover_abstract
from src.research_library import ResearchLibrary
from src.run_explorer import make_server
from src.run_queries import REVIEW_PATH

ROOT = Path(__file__).resolve().parents[1]
SNYDER = "https://openalex.org/W2020786104"
KEYWORD = "https://openalex.org/keywords/logistic-regression"


class GraphExplorerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.explorer = GraphExplorer.open(ROOT, ROOT / REVIEW_PATH)
        cls.library = ResearchLibrary(ResearchDiscovery(cls.explorer))
        cls.graph = cls.explorer.graph

    def assert_authoritative_view(self, view):
        ids = {node["id"]: decode_id(node["key"]) for node in view["nodes"]}
        self.assertEqual(len(ids), len(view["nodes"]))
        self.assertEqual(len({edge["id"] for edge in view["edges"]}), len(view["edges"]))
        for edge in view["edges"]:
            source, predicate, target = edge["key"]
            left, right = decode_id(source), decode_id(target)
            self.assertEqual((ids[edge["source"]], ids[edge["target"]]), (left, right))
            self.assertTrue(edge["asserted"])
            self.assertTrue(self.graph.has_edge(left, right, predicate), edge["key"])
            self.assertEqual(edge["evidence_count"], len(self.graph.edges[left, right, predicate]["evidence"]))

    def test_initial_scope_uses_real_default_paper_and_bounded_semantic_neighborhood(self):
        one = self.explorer.neighborhood(DEFAULT_PAPER, predicates=list(DEFAULT_PREDICATES), depth=1)
        two = self.explorer.neighborhood(DEFAULT_PAPER, predicates=list(DEFAULT_PREDICATES), depth=2)
        self.assertEqual(two["nodes"][0]["key"], DEFAULT_PAPER)
        self.assertGreater(len(two["nodes"]), len(one["nodes"]))
        self.assertLess(len(two["nodes"]), 35)
        self.assertEqual(two["scope"]["nodes"], len(two["nodes"]))
        self.assertEqual(two["scope"]["edges"], len(two["edges"]))
        self.assertTrue(two["scope"]["omitted"]["filtered"])
        self.assertEqual(two, self.explorer.neighborhood(DEFAULT_PAPER, predicates=list(DEFAULT_PREDICATES), depth=2))
        self.assert_authoritative_view(two)

    def test_reverse_traversal_preserves_asserted_direction_and_role(self):
        edge = next(iter(self.graph.out_edges(DEFAULT_PAPER, keys=True)))
        self.assertIn(edge, self.graph.edges(keys=True))
        external = next(target for _, target, predicate in self.graph.out_edges(DEFAULT_PAPER, keys=True)
                        if predicate == "CITES" and self.graph.nodes[target]["collection_role"] == "external_stub")
        view = self.explorer.neighborhood(external, direction="in", depth=1, predicates=["CITES"])
        self.assertEqual(view["nodes"][0]["role"], "external_stub")
        self.assertIsNone(view["nodes"][0]["label"])
        self.assertTrue(any(item["key"] == [DEFAULT_PAPER, "CITES", external] for item in view["edges"]))
        self.assertTrue(all(item["target"] == external for item in view["edges"]))
        self.assert_authoritative_view(view)

    def test_filters_do_not_bypass_authorship_or_reach_disallowed_types(self):
        view = self.explorer.neighborhood(DEFAULT_PAPER, depth=2, kinds=["ResearchPaper", "Institution"],
                                          predicates=["HAS_AUTHORSHIP", "HAS_AFFILIATION"])
        self.assertEqual(len(view["nodes"]), 1)
        self.assertEqual(view["edges"], [])
        admitted = self.explorer.neighborhood(DEFAULT_PAPER, depth=2, kinds=["Authorship", "Institution"],
                                              predicates=["HAS_AUTHORSHIP", "HAS_AFFILIATION"])
        authorships = {node["id"] for node in admitted["nodes"] if node["kind"] == "Authorship"}
        self.assertTrue(authorships)
        self.assertTrue(all(edge["source"] in authorships for edge in admitted["edges"]
                            if edge["predicate"] == "HAS_AFFILIATION"))
        self.assert_authoritative_view(admitted)

    def test_reroot_expansion_advances_one_hop_and_honors_caps(self):
        root = self.explorer.neighborhood(DEFAULT_PAPER, depth=1, predicates=["HAS_AUTHORSHIP"])
        credit = root["nodes"][1]["key"]
        expansion = self.explorer.neighborhood(credit, depth=1, predicates=["HAS_AUTHOR", "HAS_AFFILIATION"])
        self.assertEqual(expansion["nodes"][0]["kind"], "Authorship")
        self.assertTrue(any(edge["predicate"] == "HAS_AUTHOR" for edge in expansion["edges"]))
        limited = self.explorer.neighborhood(DEFAULT_PAPER, depth=3, node_limit=2, edge_limit=1)
        self.assertEqual((limited["scope"]["nodes"], limited["scope"]["edges"]), (2, 1))
        self.assertTrue(limited["scope"]["truncated"])
        self.assert_authoritative_view(limited)

    def test_expansion_scope_keeps_unique_omissions_and_reapplies_filters(self):
        predicates = ["HAS_AUTHORSHIP", "HAS_AUTHOR", "HAS_AFFILIATION"]
        root = self.explorer.neighborhood(DEFAULT_PAPER, predicates=predicates, depth=1)
        anchor = root["nodes"][1]["key"]
        expanded = self.explorer.neighborhood(DEFAULT_PAPER, predicates=predicates, depth=1, expansions=[anchor, anchor])
        self.assertEqual(expanded["scope"]["expansions"], [anchor])
        self.assertGreater(expanded["scope"]["edges"], root["scope"]["edges"])
        self.assertEqual(expanded["scope"]["examined"],
                         expanded["scope"]["edges"] + sum(expanded["scope"]["omitted"].values()))
        self.assertGreater(expanded["scope"]["omitted"]["filtered"], 0)
        self.assert_authoritative_view(expanded)
        filtered = self.explorer.neighborhood(DEFAULT_PAPER, predicates=predicates, depth=1, expansions=[anchor],
                                              kinds=["Institution", "Author"])
        self.assertEqual(filtered["scope"]["expansions"], [])
        self.assertEqual(filtered["edges"], [])
        self.assertEqual(filtered["scope"]["examined"], filtered["scope"]["omitted"]["filtered"])

    def test_catalogues_cover_all_types_and_thirteen_predicates(self):
        state = self.explorer.bootstrap()
        self.assertEqual(len(state["predicates"]), 13)
        self.assertEqual({entry["name"] for entry in state["predicates"]}, SIGNATURES.keys())
        self.assertEqual(state["graph_totals"], {"nodes": 10600, "edges": 23038, "collected": 100, "method_usage": 0})
        all_kind_names = {entry["name"] for entry in state["kinds"]}
        self.assertEqual(all_kind_names, {record["kind"] for record in self.explorer._nodes.values()})
        self.assertEqual(len(state["queries"]), 13)

    def test_search_supports_canonical_short_unicode_and_method_keys(self):
        self.assertEqual(self.explorer.search(" W2020786104 ")[0]["key"], SNYDER)
        self.assertTrue(any(node["label"] == "Flávio Barboza" for node in self.explorer.search("fla\u0301vio barboza")))
        forest = self.explorer.search("m0004")[0]
        self.assertEqual(forest["key"], ["method", "m0004"])
        self.assertEqual(self.explorer.search(""), [])

    def test_search_reports_ambiguity_and_metadata_without_resolving_by_name(self):
        names = self.explorer.search_page("  SOCIAL sciences ")
        self.assertTrue(names["ambiguous"])
        self.assertFalse(names["exact_id"])
        self.assertGreaterEqual(names["total"], 2)
        self.assertTrue({"Field", "Domain"} <= {entry["kind"] for entry in names["matches"]})
        exact = self.explorer.search_page("W2020786104")
        self.assertTrue(exact["exact_id"])
        self.assertEqual(exact["matches"][0]["key"], SNYDER)
        self.assertIn("2012", exact["matches"][0]["preview"])

    def test_connection_pages_have_all_identities_and_exact_totals(self):
        record = self.explorer.inspect(node=DEFAULT_PAPER)
        group = next(item for item in record["connections"] if item["predicate"] == "CITES" and item["direction"] == "out")
        self.assertGreater(group["count"], 9)
        found = group["neighbors"].copy()
        offset = group["next_offset"]
        while offset is not None:
            page = self.explorer.connections(DEFAULT_PAPER, "CITES", "out", offset, limit=7)
            self.assertEqual(page["count"], group["count"])
            found.extend(page["neighbors"])
            offset = page["next_offset"]
        self.assertEqual(len(found), group["count"])
        targets = {target for _, target, pred in self.graph.out_edges(DEFAULT_PAPER, keys=True) if pred == "CITES"}
        self.assertEqual({node["key"] for node in found}, targets)
        self.assertEqual(record["connection_count"],
                         len(set(self.graph.out_edges(DEFAULT_PAPER, keys=True)) |
                             set(self.graph.in_edges(DEFAULT_PAPER, keys=True))))
        with self.assertRaisesRegex(QueryInputError, "offset"):
            self.explorer.connections(DEFAULT_PAPER, "CITES", "out", group["count"] + 1)

    def test_selected_queries_show_ordered_paths_without_persisting_inferences_as_edges(self):
        state = self.explorer.bootstrap()
        for spec in state["queries"]:
            with self.subTest(query=spec["id"]):
                result = self.explorer.query(spec["id"], spec["example"])
                if spec["id"] in {"Q10", "Q11", "Q12"}:
                    self.assertEqual(result["matches"], [])
                    self.assertIsNone(result["witness"])
                    self.assertIsNone(result["view"])
                    continue
                self.assertIsNotNone(result["witness"])
                view = result["view"]
                self.assert_authoritative_view(view)
                edges = {row["id"]: row for row in view["edges"]}
                for sequence, path in zip(view["sequences"], result["witness"]["paths"], strict=True):
                    self.assertEqual(len(sequence["edges"]), path["hop_count"])
                    for edge_id, step in zip(sequence["edges"], path["steps"], strict=True):
                        self.assertEqual(edges[edge_id]["key"], [step["source"], step["predicate"], step["target"]])
        result = self.explorer.query("Q6", {"work": "W2889976627"})
        index = next(index for index, match in enumerate(result["matches"])
                     if match["entities"]["target"].endswith("W1267646904"))
        selected = self.explorer.query("Q6", {"work": "W2889976627"}, match_index=index)
        self.assertEqual(selected["witness"]["paths"][0]["hop_count"], 2)
        self.assertEqual(selected["witness"]["inferences"][0]["rule_id"], "R6")
        self.assertIn("openalex:/20/referenced_work_ids/0", selected["provenance"])
        self.assertEqual(selected["view"]["scope"]["edges"], 2)
        self.assertIsNone(self.explorer.query("Q10", {"method": "m0003"})["view"])

    def test_evidence_inspection_and_json_export_preserve_scope_and_isolate_mutations(self):
        relationship = [KEYWORD, "DESCRIBES_METHOD", ["method", "m0003"]]
        inspector = self.explorer.inspect(edge=relationship)
        evidence = inspector["evidence"]["47-01"]
        self.assertEqual(evidence["paper_id"], DEFAULT_PAPER)
        self.assertEqual(evidence["source"]["kind"], "keyword")
        self.assertEqual(evidence["predicate"], "DESCRIBES_METHOD")
        self.assertTrue(evidence["scope"])
        self.assertEqual(inspector["from"]["key"], KEYWORD)
        self.assertEqual(inspector["to"]["key"], ["method", "m0003"])
        original = graph_json(self.graph)
        export = self.explorer.export([KEYWORD, ["method", "m0003"]], [relationship])
        self.assertEqual(export["edges"][0]["metadata"]["evidence"], ["47-01"])
        self.assertEqual(export["provenance"]["47-01"], evidence)
        self.assertEqual(json.loads(json.dumps(export)), export)
        export["provenance"]["47-01"].clear()
        self.assertEqual(graph_json(self.graph), original)
        with self.assertRaisesRegex(QueryInputError, "missing an endpoint"):
            self.explorer.export([KEYWORD], [relationship])
        withheld = [DEFAULT_PAPER, "USES_METHOD", ["method", "m0004"]]
        with self.assertRaises(EntityNotFoundError):
            self.explorer.inspect(edge=withheld)
        with self.assertRaises(EntityNotFoundError):
            self.explorer.export([DEFAULT_PAPER, ["method", "m0004"]], [withheld])

    def test_rejects_invalid_extraction_and_export_inputs(self):
        for options in ({"depth": True}, {"depth": 4}, {"direction": "sideways"}, {"node_limit": MAX_NODES + 1},
                        {"edge_limit": MAX_EDGES + 1}, {"predicates": ["FABRICATED"]}, {"kinds": ["Unregistered"]}):
            with self.subTest(options=options), self.assertRaises(QueryInputError):
                self.explorer.neighborhood(DEFAULT_PAPER, **options)
        with self.assertRaises(QueryInputError):
            self.explorer.inspect(node=DEFAULT_PAPER, edge=[])
        with self.assertRaises(GraphValidationError):
            self.explorer.neighborhood(["fake", "m1234"])

    def test_stale_ledger_refuses_to_open_and_live_file_changes_invalidate_explorer(self):
        temporary = Path(self.enterContext(TemporaryDirectory()))
        ledger = temporary / "review.json"
        ledger.write_bytes((ROOT / REVIEW_PATH).read_bytes() + b"\n")
        with self.assertRaisesRegex(GraphValidationError, "authority inputs"):
            GraphExplorer.open(ROOT, ledger)
        explorer = GraphExplorer(self.graph, self.explorer.engine, authority=(ledger,))
        explorer.assert_current()
        ledger.write_text("different test authority", encoding="utf-8")
        with self.assertRaisesRegex(StaleAuthorityError, "changed"):
            explorer.assert_current()
        ledger.unlink()
        with self.assertRaisesRegex(StaleAuthorityError, "unavailable"):
            explorer.assert_current()

    def test_http_serves_local_graph_and_rejects_invalid_requests(self):
        with make_server(self.explorer, 0) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{server.server_port}"
                with urlopen(base + "/", timeout=5) as response:
                    home = response.read().decode()
                    self.assertIn("Graph Explorer", home)
                    self.assertIn('<a href="/" aria-current="page">Home</a>', home)
                    self.assertIn('href="#main-content"', home)
                    self.assertIn('src="/home.js"', home)
                    self.assertIn('id="preview-graph"', home)
                    self.assertIn("default-src 'self'", response.headers["Content-Security-Policy"])
                for route in ("/graph?focus=%22example%22", "/graph/"):
                    with self.subTest(route=route), urlopen(base + route, timeout=5) as response:
                        explorer = response.read().decode()
                        self.assertIn('<a href="/graph" aria-current="page">Graph Explorer</a>', explorer)
                        self.assertIn('href="#workspace"', explorer)
                        self.assertIn('id="graph"', explorer)
                        self.assertIn('src="/vendor/cytoscape-3.33.1.min.js"', explorer)
                        self.assertEqual(explorer.count('aria-current="page"'), 1)
                for route, title in (("/library", "Research Library"), ("/queries", "Query Studio"), ("/evidence", "Evidence Inspector"),
                                     ("/analytics", "Research Analytics")):
                    with self.subTest(route=route), urlopen(base + route, timeout=5) as response:
                        self.assertIn(f'<a href="{route}" aria-current="page">{title}</a>', response.read().decode())
                with self.assertRaises(HTTPError) as raised:
                    urlopen(base + "/pages/graph.html", timeout=5)
                self.assertEqual(raised.exception.code, 404)
                body = json.dumps({"seed": DEFAULT_PAPER, "node_limit": 2}).encode()
                request = Request(base + "/api/neighborhood", data=body, headers={"Content-Type": "application/json"})
                with urlopen(request, timeout=5) as response:
                    self.assertEqual(json.load(response)["scope"]["nodes"], 2)
                bad = Request(base + "/api/neighborhood", data=b"{}", headers={"Content-Type": "application/json"})
                with self.assertRaises(HTTPError) as raised:
                    urlopen(bad, timeout=5)
                self.assertEqual(raised.exception.code, 400)
                with urlopen(base + "/api/library/options", timeout=5) as response:
                    self.assertEqual(json.load(response)["available"], 100)
                request = Request(base + "/api/library", data=b'{"q":"bankruptcy"}', headers={"Content-Type": "application/json"})
                with urlopen(request, timeout=5) as response:
                    self.assertIn(DEFAULT_PAPER, {row["key"] for row in json.load(response)["papers"]})
                with urlopen(base + "/api/library/suggestions?q=random+forest", timeout=5) as response:
                    self.assertNotIn("Verified method use", {row["kind"] for row in json.load(response)["suggestions"]})
            finally:
                server.shutdown()
                thread.join()

    def test_analytics_match_independent_cleaned_snapshot_counts(self):
        discovery = ResearchDiscovery(self.explorer)
        actual = discovery.analytics()
        papers = json.loads((ROOT / "data/cleaned_papers.json").read_bytes())
        identifiers = {paper["id"] for paper in papers}
        years = Counter(paper["publication_year"] for paper in papers)
        self.assertEqual(actual["collected"], len(papers))
        self.assertEqual({item["year"]: item["count"] for item in actual["years"]}, {year: n for year, n in years.items() if year})
        self.assertEqual(actual["unknown_year"], years[None])
        self.assertEqual(actual["citations"], Counter("collected" if reference in identifiers else "external"
                         for paper in papers for reference in paper["referenced_work_ids"]))
        counts = {name: Counter() for name in ("topics", "authors", "institutions")}
        for paper in papers:
            counts["topics"].update({topic["id"] for topic in paper["topics"]})
            counts["authors"].update({author["id"] for author in paper["authors"] if author.get("id")})
            counts["institutions"].update({institution["id"] for author in paper["authors"]
                                            for institution in author["institutions"] if institution.get("id")})
        for name, expected in counts.items():
            self.assertEqual({item["key"]: item["count"] for item in actual[name] if isinstance(item["key"], str)}, expected)
        self.assertEqual(sum(item["count"] for item in actual["entities"]), len(self.graph))
        self.assertEqual(sum(item["count"] for item in actual["relationships"]), self.graph.number_of_edges())
        self.assertEqual(actual["method_papers"], len({source for source, _, key in self.graph.edges(keys=True) if key == "USES_METHOD"}))

    def test_paper_profiles_keep_affiliations_methods_and_abstract_provenance(self):
        raw_path = ROOT / "data/raw_papers.json"
        discovery = ResearchDiscovery(self.explorer)
        profile = discovery.profile(DEFAULT_PAPER)
        self.assertIsNone(profile["abstract"])
        self.assertEqual(profile["abstract_status"], "unavailable")
        self.assertEqual(profile["methods"], [])
        self.assertEqual(profile["mentions"], [])
        self.assertEqual([item["entity"]["label"] for item in profile["descriptors"]], ["Logistic regression"])
        for item in profile["authorships"]:
            credit = decode_id(item["credit"]["key"])
            self.assertTrue(self.graph.has_edge(DEFAULT_PAPER, credit, "HAS_AUTHORSHIP"))
            for institution in item["affiliations"]:
                self.assertTrue(self.graph.has_edge(credit, decode_id(institution["entity"]["key"]), "HAS_AFFILIATION"))
        work = "https://openalex.org/W3153990350"
        withheld = discovery.profile(work)
        self.assertEqual(withheld["abstract_status"], "withheld")
        self.assertIsNone(withheld["abstract"])
        raw = json.loads(raw_path.read_bytes())
        self.assertEqual(sum(row.get("abstract_withheld") is True for row in raw), 84)
        self.assertTrue(all("abstract_inverted_index" not in row for row in raw))
        self.assertEqual(recover_abstract({"évidence": [1], "Research": [0]}), "Research évidence")
        self.assertIsNone(recover_abstract({"duplicate": [0], "position": [0]}))
        self.assertIsNone(recover_abstract({"missing": [2]}))

    def test_evidence_index_contains_only_validated_method_edges(self):
        discovery = ResearchDiscovery(self.explorer)
        methods = discovery.evidence_examples()["methods"]
        self.assertEqual(Counter(item["edge"][1] for item in methods),
                         {"DESCRIBES_METHOD": 1})
        for item in methods:
            record = self.explorer.inspect(edge=item["edge"])
            self.assertTrue(record["evidence"])
            self.assertEqual(record["from"]["key"], item["from"]["key"])

    def _all_library_papers(self, **parameters):
        first = self.library.search(**parameters)
        return first["papers"] + [
            row for number in range(2, first["pages"] + 1) for row in self.library.search(page=number, **parameters)["papers"]
        ]

    def test_library_browses_every_collected_article_once_with_authoritative_metadata(self):
        cleaned = {paper["id"]: paper for paper in json.loads((ROOT / "data/cleaned_papers.json").read_bytes())}
        previews = self._all_library_papers()
        self.assertEqual(len(previews), len(cleaned))
        self.assertEqual({row["key"] for row in previews}, cleaned.keys())
        for row in previews:
            expected = cleaned[row["key"]]
            with self.subTest(paper=row["key"]):
                self.assertEqual((row["label"], row["publication_year"], row["citation_count"], row["doi"]),
                                 (expected["title"], expected["publication_year"], expected["cited_by_count"], expected["doi"]))
                self.assertEqual({item["key"] for item in row["topics"]}, {item["id"] for item in expected["topics"]})
        authored = next(row for row in previews if row["key"] == DEFAULT_PAPER)
        self.assertEqual([author["label"] for author in authored["authors"]], [author["name"] for author in cleaned[DEFAULT_PAPER]["authors"]])
        self.assertIsNone(authored["abstract_preview"])
        self.assertEqual(authored["original_url"], cleaned[DEFAULT_PAPER]["doi"])
        self.assertEqual(authored["publication_source"], "Expert Systems with Applications")
        self.assertTrue(all(row["abstract_preview"] is None for row in previews))
        self.assertEqual(Counter(row["abstract_status"] for row in previews), {"withheld": 84, "unavailable": 16})

    def test_library_searches_metadata_and_keeps_method_evidence_levels_distinct(self):
        for q in ("LEARNING models and BANKR", "Corporate Insolv", "support vector mach", "FLAVIO BARB",
                  "uberlandia", "2017", "10.1016/j.eswa.2017.04.006", "logistic regres"):
            with self.subTest(q=q):
                self.assertIn(DEFAULT_PAPER, {paper["key"] for paper in self._all_library_papers(q=q)})
        row = next(paper for paper in self._all_library_papers(q="logistic regression") if paper["key"] == DEFAULT_PAPER)
        self.assertEqual(row["verified_methods"], [])
        self.assertEqual(row["method_mentions"], [])
        self.assertEqual([value["label"] for value in row["method_descriptors"]], ["Logistic regression"])
        kinds = {item["kind"] for item in self.library.suggestions("logistic regres")["suggestions"]}
        self.assertIn("Method descriptor", kinds)
        self.assertNotIn("Method mention", kinds)
        self.assertNotIn("Verified method use", kinds)

    def test_library_filters_sort_and_page_with_stable_snapshot_counts(self):
        options = self.library.options()
        filters = {"topic": "https://openalex.org/T11653", "author": "https://openalex.org/A5052752987",
                   "institution": "https://openalex.org/I80850581", "source": "https://openalex.org/S13144211",
                   "year_from": 2017, "year_to": 2017, "abstract": "unavailable"}
        for facet, value in filters.items():
            with self.subTest(facet=facet):
                page = self.library.search(filters={facet: value})
                self.assertIn(DEFAULT_PAPER, {row["key"] for row in self._all_library_papers(filters={facet: value})})
                if facet in options["facets"]:
                    self.assertEqual(page["matching"], next(row["count"] for row in options["facets"][facet] if row["value"] == value))
        self.assertEqual([row["key"] for row in self.library.search(q="bankruptcy", filters=filters)["papers"]], [DEFAULT_PAPER])
        self.assertEqual(options["facets"]["method"], [])
        self.assertEqual(self.library.search(filters={"abstract": "available"})["matching"], 0)
        self.assertEqual(self.library.search(filters={"abstract": "withheld"})["matching"], 84)
        self.assertEqual(self.library.search(filters={"abstract": "unavailable"})["matching"], 16)
        expected_keys = {row["key"] for row in self._all_library_papers()}
        for order, field, reverse in (("most-cited","citation_count",True), ("least-cited","citation_count",False),
                                      ("newest","publication_year",True), ("oldest","publication_year",False),
                                      ("title-asc","label",False), ("title-desc","label",True)):
            with self.subTest(order=order):
                items = self._all_library_papers(sort=order)
                self.assertEqual(len(items), len(expected_keys))
                self.assertEqual({item["key"] for item in items}, expected_keys)
                if field != "label":
                    values = [item[field] for item in items if item[field] is not None]
                    self.assertEqual(values, sorted(values, reverse=reverse))
                    self.assertTrue(all(item[field] is None for item in items[len(values):]))
                else:
                    self.assertEqual(items[0]["key"], self._all_library_papers(
                        sort="title-desc" if order == "title-asc" else "title-asc")[-1]["key"])
        self.assertEqual(self.library.search(page=999)["page"], self.library.search()["pages"])

    def test_library_handles_empty_pages_and_invalid_criteria(self):
        result = self.library.search("missing-topic-52-2", page=3)
        self.assertEqual((result["matching"], result["pages"], result["page"], result["papers"]), (0, 0, 1, []))
        for arguments in ({"q": "x" * 241}, {"sort": []}, {"page": True}, {"page": 0},
                          {"filters": []}, {"filters": {"method": "invented"}},
                          {"filters": {"year_from": 2018, "year_to": 2017}}, {"filters": {"abstract": "unknown"}}):
            with self.subTest(arguments=arguments), self.assertRaises(QueryInputError):
                self.library.search(**arguments)


class SyntheticExplorerTests(unittest.TestCase):
    def test_parallel_relationship_keys_stay_distinct_and_evidence_is_not_shared(self):
        fixture = synthetic_integration()
        graph = fixture.graph
        usage = fixture.approvals["fixture-USES_METHOD"]
        mention = {**copy.deepcopy(usage), "review_id": "fixture-second-mention", "predicate": "MENTIONS_METHOD"}
        fixture.approvals[mention["review_id"]] = mention
        graph.graph["evidence"][mention["review_id"]] = mention
        graph.add_edge(P1, METHOD, key="MENTIONS_METHOD", evidence=[mention["review_id"]])
        engine = QueryEngine(graph, approved_methods=fixture.methods, approved_reviews=fixture.approvals)
        explorer = GraphExplorer(graph, engine)
        view = explorer.neighborhood(P1, predicates=["USES_METHOD", "MENTIONS_METHOD"], direction="out")
        self.assertEqual(len(view["edges"]), 2)
        self.assertEqual(len({edge["id"] for edge in view["edges"]}), 2)
        self.assertEqual(len({(edge["source"], edge["target"]) for edge in view["edges"]}), 1)
        for edge in view["edges"]:
            record = explorer.inspect(edge=edge["key"])
            self.assertTrue(all(evidence["predicate"] == edge["predicate"] for evidence in record["evidence"].values()))


if __name__ == "__main__":
    unittest.main()
