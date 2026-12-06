"""Run the real-data Step 48 demonstrations and publish their validation report."""

import argparse
import json
import platform
from pathlib import Path
from statistics import median
from time import perf_counter_ns

import networkx as nx

from .graph_schema import Record, require
from .knowledge_graph import (
    BUILD_REPORT_NAME,
    graph_json,
    graph_statistics,
    sha256_bytes,
    stage_output,
)
from .method_evidence import EXTERNAL_REGISTRY_PATH, RAW_PATH, VOCABULARY_PATH
from .method_integration import (
    BASELINE_PATH,
    CLEANED_PATH,
    ENRICHED_PATH,
    ENRICHED_REPORT,
    load_current_integration,
)
from .query_engine import QUERIES, QueryEngine
from .reasoning_engine import ReasoningEngine, verify_citation_result, verify_inference
from .run_reasoning import REPORT_PATH as REASONING_REPORT
from .run_reasoning import explain, real_examples

ROOT = Path(__file__).resolve().parent.parent
RESULTS_PATH = "outputs/query_results.json"
VALIDATION_PATH = "outputs/query_validation_report.json"
REVIEW_PATH = "data/method_review_ledger.json"
RUNS = 5

DEMONSTRATIONS = (
    ("business_field", "Q1", {"category": "Business, Management and Accounting", "result_limit": 12}),
    ("author_affiliation", "Q2", {"author": " Herbert  Kimura ", "institution": "I150729083"}),
    ("bankruptcy_topic_institutions", "Q3", {"topic": "T11653", "result_limit": 12}),
    ("journal_coauthors", "Q4", {"author": "A5090500337", "source": "Expert Systems with Applications"}),
    ("common_external_references", "Q5", {"paper": "W2606916050", "result_limit": 12}),
    ("medical_education_citations", "Q6", {"work": "W2889976627", "depth": 2, "result_limit": 30}),
    ("primary_journal_topics", "Q7", {"source": "S13144211", "primary_only": True, "result_limit": 12}),
    ("collected_work_membership", "Q8", {"collection_role": "collected_article", "result_limit": 8}),
    ("shared_machine_learning_keyword", "Q9", {
        "paper": "W2606916050", "keyword": "https://openalex.org/keywords/machine-learning", "result_limit": 8,
    }),
    ("random_forest_credited_authors", "Q10", {"method": " RANDOM   FOREST "}),
    ("pca_materials_science_institutions", "Q11", {
        "method": ["method", "m0005"], "topic": "https://openalex.org/fields/25",
    }),
    ("author_affiliation_and_random_forest", "Q12", {
        "author": "A5090500337", "institution": "I150729083", "method": "m0004", "topic": "T11653",
    }),
    ("logistic_regression_evidence_levels", "Q13", {"method": "Logistic regression", "topic": "T11653"}),
    ("external_work_membership", "Q8", {"collection_role": "external_stub", "result_limit": 4}),
    ("logistic_regression_usage_unknown", "Q10", {"method": "m0003"}),
)


def _json_bytes(record: Record) -> bytes:
    return (json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")


def _protected_hashes(root: Path, review_path: Path) -> dict[str, str]:
    files = (
        RAW_PATH, CLEANED_PATH, BASELINE_PATH, ENRICHED_PATH, f"outputs/{BUILD_REPORT_NAME}", ENRICHED_REPORT,
        VOCABULARY_PATH, EXTERNAL_REGISTRY_PATH, REASONING_REPORT,
    )
    return {**{name: sha256_bytes((root / name).read_bytes()) for name in files},
            "review_ledger": sha256_bytes(review_path.read_bytes())}


def _verify_existing_proofs(root: Path, graph: nx.MultiDiGraph, engine: ReasoningEngine) -> dict[str, int]:
    """Recheck each Step 46 demonstration, including its persisted representative witness."""
    previous = json.loads((root / REASONING_REPORT).read_bytes())
    rows = {row["rule_id"]: row for row in previous["rules"]}
    examples = real_examples(graph, engine)
    require(rows.keys() == examples.keys(), "The existing demonstration rule catalogue changed")
    counts = {}
    for rule, demo in examples.items():
        require(demo is not None and rows[rule]["status"] == "verified", f"Missing existing proof for {rule}")
        witness = explain(graph, demo.conclusion)
        require(all(value == rows[rule][key] for key, value in witness.items()), f"Existing witness changed for {rule}")
        result = demo.operation()
        if rule == "R6":
            verify_citation_result(graph, demo.inputs[0], result)
        else:
            for inference in result.conclusions:
                verify_inference(graph, inference)
        counts[rule] = sum(len(item.proofs) + len(item.alternative_proofs) for item in result.conclusions)
        require(counts[rule] == rows[rule]["search_scope"]["proofs_verified"], f"Existing proof count changed for {rule}")
    return counts


def _run_demonstrations(engine: QueryEngine) -> tuple[list[Record], list[Record]]:
    results = []
    timings = []
    for scenario, query, inputs in DEMONSTRATIONS:
        expected = engine.execute(query, **inputs)
        samples = []
        for _ in range(RUNS):
            started = perf_counter_ns()
            result = engine.execute(query, **inputs)
            samples.append((perf_counter_ns() - started) / 1_000_000)
            require(result == expected, f"Repeated query changed the output for {scenario}")
        results.append({"scenario": scenario, "input": inputs, **expected})
        timings.append({
            "scenario": scenario, "query_id": query, "result_count": expected["result_count"],
            "examined_steps": expected["search"]["examined_steps"], "stop_reasons": expected["search"]["stop_reasons"],
            "samples_ms": [round(sample, 6) for sample in samples], "median_ms": round(median(samples), 6),
        })
    require({row["query_id"] for row in results} == QUERIES.keys(), "Missing a query demonstration")
    return results, timings


def _publish(root: Path, results: Record, report: Record) -> None:
    data = _json_bytes(results)
    require(json.loads(data) == results, "Query results changed during JSON round-trip")
    report["results_artifact"] = {"path": RESULTS_PATH, "sha256": sha256_bytes(data), "bytes": len(data)}
    results_path, report_path = root / RESULTS_PATH, root / VALIDATION_PATH
    with (
        stage_output(results_path, data) as staged_results,
        stage_output(report_path, _json_bytes(report)) as staged_report,
    ):
        report_path.unlink(missing_ok=True)
        staged_results.replace(results_path)
        staged_report.replace(report_path)
    require(sha256_bytes(results_path.read_bytes()) == report["results_artifact"]["sha256"]
            and json.loads(report_path.read_bytes()) == report, "Published query output or report does not match validation")


def run(root: Path, review_path: Path) -> Record:
    """Execute all demonstrations with current Step 47 authority and preserved inputs."""
    before = _protected_hashes(root, review_path)
    started = perf_counter_ns()
    current = load_current_integration(root, review_path)
    authority_ms = (perf_counter_ns() - started) / 1_000_000
    graph = current.graph
    started = perf_counter_ns()
    engine = QueryEngine(graph, approved_methods=current.methods, approved_reviews=current.approvals)
    setup_ms = (perf_counter_ns() - started) / 1_000_000
    demonstrations, timings = _run_demonstrations(engine)
    reasoning = ReasoningEngine(graph, approved_methods=current.methods, approved_reviews=current.approvals)
    proofs = _verify_existing_proofs(root, graph, reasoning)
    after = _protected_hashes(root, review_path)
    require(before == after and sha256_bytes(graph_json(graph)) == before[ENRICHED_PATH],
            "A protected input or graph fact changed during the query demonstrations")
    counts = graph_statistics(graph)
    results = {"step": 48, "schema_version": graph.graph["schema_version"], "graph_sha256": before[ENRICHED_PATH],
               "demonstrations": demonstrations}
    report = {
        "step": 48,
        "validation_status": "passed",
        "protected_sha256_before": before,
        "protected_sha256_after": after,
        "graphs_and_authority_preserved": True,
        "graph_counts": {key: counts[key] for key in ("nodes", "edges", "evidence_records", "work_roles", "citations")},
        "approved_method_nodes": counts["nodes_by_kind"]["ResearchMethod"],
        "approved_method_relationships": {key: counts["edges_by_predicate"][key] for key in (
            "DESCRIBES_METHOD", "MENTIONS_METHOD", "USES_METHOD",
        )},
        "existing_reasoning": {"proofs_by_rule": proofs, "total_proofs_verified": sum(proofs.values())},
        "queries_implemented": len(QUERIES),
        "demonstrations_run": len(demonstrations),
        "witness_paths_verified": sum(row["validation"]["paths_verified"] for row in demonstrations),
        "query_inference_proofs_verified": sum(row["validation"]["inference_proofs_verified"] for row in demonstrations),
        "method_usage_coverage": demonstrations[0]["method_usage_coverage"],
        "execution": {
            "python": platform.python_version(), "networkx": nx.__version__,
            "system": platform.system(), "machine": platform.machine(),
            "authority_load_ms": round(authority_ms, 3), "validation_and_index_setup_ms": round(setup_ms, 3),
            "warm_runs_per_demonstration": RUNS, "timings": timings,
            "timed_scope": "One process and one engine. Each measurement follows a warmup and includes resolution, "
                           "search, proof verification and result construction. It excludes JSON and disk I/O.",
        },
    }
    _publish(root, results, report)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reviews", type=Path, default=ROOT / REVIEW_PATH, help="Current approved method review ledger")
    args = parser.parse_args()
    try:
        report = run(ROOT, args.reviews)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"Query demonstrations failed: {exc}\n")
    print(f"Verified {report['demonstrations_run']} demonstrations covering {report['queries_implemented']} queries "
          f"and {report['existing_reasoning']['total_proofs_verified']} existing reasoning proofs.")
    print(f"Results: {RESULTS_PATH}. Report: {VALIDATION_PATH}.")


if __name__ == "__main__":
    main()
