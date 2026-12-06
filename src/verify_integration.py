"""Replay the local pipeline in a disposable workspace and verify its live API."""

import argparse
import json
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import networkx as nx

from . import (
    build_graph,
    method_integration,
    preprocess_data,
    run_queries,
    run_reasoning,
)
from .graph_explorer import DEFAULT_PAPER, GraphExplorer
from .graph_schema import (
    CLASS_DEFINITIONS,
    METHOD_PREDICATES,
    GraphValidationError,
    NodeId,
    Record,
    decode_id,
    direct_type,
    require,
)
from .knowledge_graph import atomic_write, entries, load_graph, parse_json, sha256_bytes
from .reasoning_engine import ReasoningEngine
from .run_explorer import INSTANCE_HEADER, ROOT, make_server

INPUTS = (
    method_integration.RAW_PATH, method_integration.VOCABULARY_PATH, method_integration.EXTERNAL_REGISTRY_PATH,
    run_queries.REVIEW_PATH,
)
COMPARABLE_OUTPUTS = (
    method_integration.CLEANED_PATH, build_graph.REPORT_PATH, method_integration.BASELINE_PATH,
    method_integration.ENRICHED_PATH, method_integration.ENRICHED_REPORT,
    method_integration.CANDIDATE_PATH, method_integration.EVIDENCE_REPORT, run_queries.RESULTS_PATH,
)


def digest(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def replay(root: Path, scratch: Path) -> Record:
    """Use the original pipeline functions with explicitly redirected publication paths."""
    for name in INPUTS:
        destination = scratch / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        copyfile(root / name, destination)
    raw = entries(parse_json((scratch / build_graph.RAW_PATH).read_bytes(), build_graph.RAW_PATH), build_graph.RAW_PATH)
    papers, preprocessing = preprocess_data.preprocess(raw)
    require(bool(papers), "Preprocessing produced no valid papers")
    preprocess_data.write_json(scratch / method_integration.CLEANED_PATH, papers)
    preprocess_data.write_json(scratch / build_graph.REPORT_PATH, preprocessing)
    baseline = build_graph.execute(scratch)
    reasoning = run_reasoning.run(scratch)
    methods = method_integration.run(scratch, scratch / run_queries.REVIEW_PATH)
    queries = run_queries.run(scratch, scratch / run_queries.REVIEW_PATH)

    identical = {}
    for name in COMPARABLE_OUTPUTS:
        original, rebuilt = digest(root / name), digest(scratch / name)
        require(original == rebuilt, f"Pipeline replay changed {name}")
        identical[name] = rebuilt
    reference = json.loads((root / run_reasoning.REPORT_PATH).read_bytes())
    proofs = {row["rule_id"]: row["search_scope"]["proofs_verified"] for row in reference["rules"]}
    require(queries["existing_reasoning"]["proofs_by_rule"] == proofs, "Replayed proofs differ from the approved report")
    for original, reproduced in zip(reference["rules"], reasoning["rules"], strict=True):
        fields = original.keys() - {"execution"}
        require(all(reproduced[field] == original[field] for field in fields), f"Replayed witness differs for {original['rule_id']}")
    return {
        "preprocessing": {"record_counts": preprocessing["record_counts"], "validation": preprocessing["validation"]},
        "byte_identical_artifacts": identical,
        "baseline": {key: baseline[key] for key in ("nodes", "edges", "evidence_records", "work_roles", "citations")},
        "enriched": queries["graph_counts"],
        "methods": {"vocabulary_release": methods["vocabulary_version"], "approved_nodes": queries["approved_method_nodes"],
                    "approved_relationships": queries["approved_method_relationships"],
                    "papers_with_verified_use": len(papers) - methods["papers_without_accepted_usage"]},
        "reasoning": queries["existing_reasoning"],
        "queries": {key: queries[key] for key in ("queries_implemented", "demonstrations_run", "witness_paths_verified",
                                                  "query_inference_proofs_verified")},
    }


def request(base: str, route: str, body: Record | None = None, instance: str | None = None) -> tuple[int, Record, str | None]:
    headers = {"Content-Type": "application/json"}
    if instance is not None:
        headers[INSTANCE_HEADER] = instance
    data = json.dumps(body).encode("utf-8") if body is not None else None
    try:
        response = urlopen(Request(base + route, data=data, headers=headers), timeout=15)
    except HTTPError as error:
        response = error
    with response:
        return response.code, json.load(response), response.headers.get(INSTANCE_HEADER)


def verify_public_content(scratch: Path, base: str, instance: str) -> Record:
    """Check that the public API and graph exports cannot return withheld evidence."""
    ledger = json.loads((scratch / run_queries.REVIEW_PATH).read_bytes())
    policy = ledger.get("public_release", {})
    if policy.get("distribution") != "public_derivative":
        return {}
    raw = json.loads((scratch / method_integration.RAW_PATH).read_bytes())
    registry = json.loads((scratch / method_integration.EXTERNAL_REGISTRY_PATH).read_bytes())
    require(all("abstract_inverted_index" not in paper for paper in raw) and not registry["entries"],
            "Public inputs contain a reconstructable abstract index or excerpt")
    counts = Counter()
    for paper in raw:
        expected = "withheld" if paper.get("abstract_withheld") is True else "unavailable"
        status, profile, _ = request(base, "/api/profile", {"node": paper["id"]}, instance)
        require(status == 200 and profile["abstract"] is None and profile["abstract_status"] == expected,
                "A public profile exposed abstract content or misreported its status")
        counts[expected] += 1
    for expected in ("available", "withheld", "unavailable"):
        status, page, _ = request(base, "/api/library", {"filters": {"abstract": expected}}, instance)
        require(status == 200 and page["matching"] == counts[expected], "Public abstract facet count differs from profiles")
        for number in range(1, page["pages"] + 1):
            status, batch, _ = request(base, "/api/library", {"filters": {"abstract": expected}, "page": number}, instance)
            require(status == 200 and all(row["abstract_preview"] is None and row["abstract_status"] == expected
                                          for row in batch["papers"]), "A public library page exposed abstract content")
    for review in policy["withheld_reviews"]:
        source, target = review["paper_id"], ["method", review["method_id"]]
        edge = [source, review["predicate"], target]
        for route, body in (("inspect", {"edge": edge}), ("export", {"nodes": [source, target], "edges": [edge]})):
            status, _, _ = request(base, f"/api/{route}", body, instance)
            require(status == 404, f"Public {route} exposed a withheld relationship")
    return {"profiles_checked": len(raw), "abstract_status_counts": dict(counts),
            "withheld_relationships_refused_in_inspection_and_exports": len(policy["withheld_reviews"])}


def verify_api(scratch: Path, report: Record) -> Record:
    """Serve the replayed graph and compare its HTTP results with published facts."""
    explorer = GraphExplorer.open(scratch, scratch / run_queries.REVIEW_PATH)
    demos = json.loads((scratch / run_queries.RESULTS_PATH).read_bytes())["demonstrations"]
    status_checks = {}
    with make_server(explorer, 0) as server:
        base = f"http://127.0.0.1:{server.server_port}"
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            status, boot, instance = request(base, "/api/bootstrap")
            require(status == 200 and instance is not None, "Could not initialize the live API")
            status, search, _ = request(base, "/api/search?" + urlencode({"q": DEFAULT_PAPER}), instance=instance)
            require(status == 200 and search["matches"][0]["key"] == DEFAULT_PAPER, "Search did not retain work identity")
            status, profile, _ = request(base, "/api/profile", {"node": DEFAULT_PAPER}, instance)
            require(status == 200 and profile["paper"]["key"] == search["matches"][0]["key"], "Profile disagrees with search")
            status, graph, _ = request(base, "/api/neighborhood", boot["default"], instance)
            require(status == 200 and graph["nodes"][0]["key"] == profile["paper"]["key"], "Explorer disagrees with profile")
            status, export, _ = request(base, "/api/export", {"nodes": [node["key"] for node in graph["nodes"]],
                                        "edges": [edge["key"] for edge in graph["edges"]]}, instance)
            require(status == 200 and [edge["key"] for edge in export["edges"]] == [edge["key"] for edge in graph["edges"]],
                    "The JSON export does not preserve directed relationships")
            status, analytics, _ = request(base, "/api/analytics", instance=instance)
            require(status == 200 and analytics["collected"] == report["preprocessing"]["record_counts"]["cleaned"]
                    and sum(analytics["citations"].values()) == sum(report["enriched"]["citations"].values()),
                    "Analytics disagrees with the replayed snapshot")
            for demo in demos:
                status, result, _ = request(base, "/api/query", {"query_id": demo["query_id"], "parameters": demo["input"]}, instance)
                require(status == 200 and all(value == result[key] for key, value in demo.items() if key not in {"scenario", "input"}),
                        f"The live query disagrees with the verified demonstration {demo['scenario']}")
            status, evidence, _ = request(base, "/api/evidence", instance=instance)
            require(status == 200 and len(evidence["methods"]) == sum(report["methods"]["approved_relationships"].values()),
                    "Evidence catalogue disagrees with method approval")
            public_content = verify_public_content(scratch, base, instance)
            ledger = scratch / run_queries.REVIEW_PATH
            review_bytes = ledger.read_bytes()
            try:
                ledger.write_bytes(review_bytes + b"\n")
                for route, body in (("/api/analytics", None), ("/api/profile", {"node": DEFAULT_PAPER}),
                                    ("/api/query", {"query_id": "Q8", "parameters": {}}), ("/api/export", {"nodes": [], "edges": []})):
                    status, error, _ = request(base, route, body, instance)
                    require(status == 409 and "authority file changed" in error["error"], f"{route} accepted stale authority")
                    status_checks[route] = status
            finally:
                ledger.write_bytes(review_bytes)
        finally:
            server.shutdown()
            thread.join(timeout=5)
            require(not thread.is_alive(), "Disposable server did not shut down")
    return {"demonstrations_compared": len(demos), "profile_graph_and_export_agree": True, "public_content": public_content,
            "analytics_and_evidence_agree": True, "stale_authority_status": status_checks, "shutdown_completed": True}


def verify_startup_failures(scratch: Path) -> Record:
    graph_report = scratch / method_integration.ENRICHED_REPORT
    original = graph_report.read_bytes()
    checks = {}
    try:
        graph_report.unlink()
        try:
            GraphExplorer.open(scratch, scratch / run_queries.REVIEW_PATH)
        except FileNotFoundError as error:
            require(Path(error.filename).name == graph_report.name, "Unexpected missing startup input")
            checks["missing_enrichment_report_refused"] = True
        graph_report.write_bytes(b"{invalid")
        try:
            GraphExplorer.open(scratch, scratch / run_queries.REVIEW_PATH)
        except GraphValidationError:
            checks["malformed_enrichment_report_refused"] = True
    finally:
        graph_report.write_bytes(original)
    require(len(checks) == 2, "Application accepted an incomplete or corrupted publication")
    return checks


def verify_witnesses(scratch: Path, graph: nx.MultiDiGraph) -> Record:
    """Check serialized witness directions and evidence directly against graph facts."""
    registry = graph.graph["evidence"]
    hierarchy = nx.DiGraph()
    hierarchy.add_nodes_from(("class", name) for name in CLASS_DEFINITIONS)
    hierarchy.add_edges_from((source, target) for source, target, key in graph.edges(keys=True) if key == "IS_A")
    require(nx.is_directed_acyclic_graph(hierarchy), "Published IS_A hierarchy contains a cycle")
    require(len(nx.ancestors(hierarchy, ("class", "Entity"))) == len(CLASS_DEFINITIONS) - 1,
            "Published classes must inherit from Entity")
    memberships = [(source, target) for source, target, key in graph.edges(keys=True) if key == "INSTANCE_OF"]
    require(len({source for source, _ in memberships}) == len(memberships) == len(graph) - len(hierarchy),
            "Published graph has missing or duplicate direct class memberships")
    require(all(target == ("class", direct_type(graph.nodes[source])) for source, target in memberships),
            "Published direct class membership disagrees with the entity kind")

    def check_fact(authority: nx.MultiDiGraph, source: NodeId, predicate: str, target: NodeId,
                   refs: Sequence[str], provenance: Record) -> None:
        attrs = authority.get_edge_data(source, target, predicate)
        require(attrs is not None and bool(refs) and sorted(attrs["evidence"]) == list(refs),
                f"Witness uses an unsupported edge or incomplete evidence: {source!r} {predicate} {target!r}")
        require(all(ref in provenance and provenance[ref] == authority.graph["evidence"][ref] for ref in refs),
                "Witness references missing or inconsistent evidence")

    demonstrations = json.loads((scratch / run_queries.RESULTS_PATH).read_bytes())["demonstrations"]
    paths = query_proofs = query_premises = 0
    for demo in demonstrations:
        provenance = demo["provenance"]
        require(all(ref in registry and registry[ref] == item for ref, item in provenance.items()),
                f"Incorrect evidence catalogue for {demo['scenario']}")
        for row in demo["matches"]:
            for path in row["paths"]:
                current = decode_id(path["start"])
                for step in path["steps"]:
                    source, target = decode_id(step["source"]), decode_id(step["target"])
                    check_fact(graph, source, step["predicate"], target, step["evidence"], provenance)
                    direction = step["direction"]
                    require(direction in {"forward", "reverse"}, "Invalid witness direction")
                    start, end = (target, source) if direction == "reverse" else (source, target)
                    require(start == current, "Disconnected query path")
                    current = end
                require(current == decode_id(path["end"]) and path["hop_count"] == len(path["steps"]) > 0,
                        "Incorrect query witness endpoints or length")
                paths += 1
            for inference in row["inferences"]:
                for proof in inference["proofs"] + inference["alternative_proofs"]:
                    require(proof["hop_count"] == len(proof["premises"]) > 0, "Incorrect proof length")
                    for premise in proof["premises"]:
                        check_fact(graph, decode_id(premise["source"]), premise["predicate"],
                                   decode_id(premise["target"]), premise["evidence"], provenance)
                        query_premises += 1
                    query_proofs += 1

    baseline = load_graph(scratch / method_integration.BASELINE_PATH, snapshot_path=scratch / method_integration.CLEANED_PATH)
    reasoning = ReasoningEngine(baseline)
    proofs_by_rule = {}
    reasoning_premises = 0
    for rule, demo in run_reasoning.real_examples(baseline, reasoning).items():
        require(demo is not None, f"No baseline witness for {rule}")
        proofs_by_rule[rule] = 0
        for conclusion in demo.operation().conclusions:
            for proof in conclusion.proofs + conclusion.alternative_proofs:
                for fact in proof:
                    check_fact(baseline, fact.source, fact.predicate, fact.target, fact.evidence, baseline.graph["evidence"])
                    reasoning_premises += 1
                proofs_by_rule[rule] += 1
    return {"classes": len(hierarchy), "is_a_edges": hierarchy.number_of_edges(),
            "instance_of_edges": len(memberships), "acyclic": True, "query_paths": paths,
            "query_proofs": query_proofs, "query_proof_premises": query_premises,
            "reasoning_proofs_by_rule": proofs_by_rule, "reasoning_proof_premises": reasoning_premises}


def verify_method_provenance(scratch: Path, graph: nx.MultiDiGraph) -> list[Record]:
    """Account for each accepted review and its exact directed method assertion."""
    ledger = json.loads((scratch / run_queries.REVIEW_PATH).read_bytes())
    accepted = {row["review_id"]: row for row in ledger["records"] if row["status"] == "accepted"}
    observed = {}
    for subject, method, predicate, attrs in graph.edges(keys=True, data=True):
        if predicate not in METHOD_PREDICATES:
            continue
        for ref in attrs["evidence"]:
            require(ref in accepted and ref not in observed, f"Unexpected method edge evidence {ref}")
            review = accepted[ref]
            record = graph.graph["evidence"][ref]
            require((subject, method, predicate) == (decode_id(review["subject"]), ("method", review["method_id"]), review["predicate"]),
                    f"Method edge disagrees with accepted review {ref}")
            require(all(review[key] == record[key] for key in ("source", "paper_id", "vocabulary_release", "vocabulary_content_sha256")),
                    f"Method evidence metadata disagrees with accepted review {ref}")
            if predicate == "USES_METHOD":
                require(record.get("reports_own_performed_procedure") is True, f"Unsubstantiated use in {ref}")
            observed[ref] = {key: record[key] for key in ("review_id", "paper_id", "predicate", "method", "source_type",
                                                         "version", "locator", "vocabulary_release")}
    require(observed.keys() == accepted.keys(), "Accepted method evidence is missing from the graph")
    return [observed[ref] for ref in sorted(observed)]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=ROOT / "outputs/step51/integration-report.json")
    args = parser.parse_args()
    try:
        with TemporaryDirectory(prefix="papergraph-integration-") as directory:
            scratch = Path(directory)
            report = replay(ROOT, scratch)
            report["api"] = verify_api(scratch, report)
            report["startup"] = verify_startup_failures(scratch)
            graph = method_integration.load_current_enrichment(scratch, scratch / run_queries.REVIEW_PATH)
            report["independent_witness_check"] = verify_witnesses(scratch, graph)
            report["approved_method_evidence"] = verify_method_provenance(scratch, graph)
            checked = report["independent_witness_check"]
            require(checked["reasoning_proofs_by_rule"] == report["reasoning"]["proofs_by_rule"]
                    and checked["query_paths"] == report["queries"]["witness_paths_verified"]
                    and checked["query_proofs"] == report["queries"]["query_inference_proofs_verified"],
                    "Independent witness totals disagree with pipeline validation")
        atomic_write(args.report, (json.dumps(report, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    except (OSError, ValueError) as error:
        parser.exit(1, f"Integration verification failed: {error}\n")
    print(f"Verified the local pipeline and live API. Report saved to {args.report}.")


if __name__ == "__main__":
    main()
