"""Demonstrate Step 46 against the validated graph without updating its facts."""

import json
import sys
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from statistics import median
from time import perf_counter_ns

import networkx as nx

from .graph_schema import NodeId, Record, encode_id, require
from .knowledge_graph import (
    CLEANED_PATH,
    PUBLISHED_GRAPH_NAME,
    atomic_write,
    graph_json,
    key_order,
    load_graph,
    sha256_bytes,
)
from .reasoning_engine import (
    CITATION_DEPTH,
    MAX_CITATION_DEPTH,
    MAX_EXAMINED_EDGES,
    MAX_RESULTS,
    RULES,
    Inference,
    Proof,
    ReasoningEngine,
    ReasoningResult,
    verify_citation_result,
    verify_inference,
)

ROOT = Path(__file__).resolve().parent.parent
GRAPH_PATH = f"outputs/{PUBLISHED_GRAPH_NAME}"
RAW_PATH = "data/raw_papers.json"
REPORT_PATH = "outputs/reasoning_report.json"


@dataclass(frozen=True, slots=True)
class Demonstration:
    """A selected real-data conclusion and its reproducible operation."""

    operation: Callable[[], ReasoningResult]
    inputs: tuple[NodeId, ...]
    conclusion: Inference


def find_demo(operation: Callable[..., ReasoningResult], inputs: Iterable[tuple[NodeId, ...]],
              match: Callable[[Inference], bool] = bool) -> Demonstration | None:
    fallback = None
    for args in inputs:
        result = operation(*args)
        for conclusion in result.conclusions:
            demo = Demonstration(lambda op=operation, keys=args: op(*keys), args, conclusion)
            if match(conclusion):
                return demo
            if fallback is None:
                fallback = demo
    return fallback


def real_examples(graph: nx.MultiDiGraph, engine: ReasoningEngine) -> dict[str, Demonstration | None]:
    """Select deterministic representatives from asserted entities and relationships."""
    papers = sorted((key for key, data in graph.nodes(data=True) if data["kind"] == "Work"
                    and data["collection_role"] == "collected_article"), key=key_order)
    topics = sorted((key for key, data in graph.nodes(data=True) if data["kind"] == "ResearchTopic"), key=key_order)
    paper_inputs = [(paper,) for paper in papers]
    coauthor_inputs = (
        (paper, credit.arguments[1])
        for paper in papers
        for credit in engine.credited_authors(paper).conclusions
    )
    citing = defaultdict(set)
    for paper, target, predicate in graph.edges(keys=True):
        if predicate == "CITES":
            citing[target].add(paper)
    reference_inputs = (
        pair
        for target in sorted(citing, key=key_order)
        for pair in combinations(sorted(citing[target], key=key_order), 2)
    )
    return {
        "R1": find_demo(engine.subclass_ancestors, [(("class", "ResearchPaper"),)],
                        lambda item: len(item.proofs[0]) > 1),
        "R2": find_demo(engine.inherited_classes, paper_inputs, lambda item: len(item.proofs[0]) > 2),
        "R3": find_demo(engine.broader_taxonomy, ((topic,) for topic in topics),
                        lambda item: len(item.proofs[0]) == 3),
        "R4": find_demo(engine.indexed_categories, paper_inputs, lambda item: len(item.proofs[0]) == 4),
        "R5": find_demo(engine.credited_authors, paper_inputs),
        "R6": find_demo(engine.citation_reachability, paper_inputs, lambda item: len(item.proofs[0]) == 2),
        "R7": find_demo(engine.represented_institutions, paper_inputs,
                        lambda item: any(path[0].target[2] == "row" for path in item.proofs)),
        "R8": find_demo(engine.coauthors, coauthor_inputs),
        "R9": find_demo(engine.shared_references, reference_inputs),
    }


def explain(graph: nx.MultiDiGraph, inference: Inference) -> Record:
    """Serialize asserted premises and their full evidence records separately from the inference."""
    provenances = graph.graph["evidence"]
    refs = {ref for proof in inference.proofs + inference.alternative_proofs for fact in proof for ref in fact.evidence}
    labels = []
    for key in inference.arguments:
        node = graph.nodes[key]
        labels.append(node.get("title") or node.get("label") or node.get("name"))
    def encode_proofs(proofs: tuple[Proof, ...]) -> list[list[Record]]:
        return [[{
            "kind": "asserted",
            "source": encode_id(fact.source), "predicate": fact.predicate, "target": encode_id(fact.target),
            "evidence": list(fact.evidence),
        } for fact in proof] for proof in proofs]

    return {
        "kind": "inferred",
        "rule_id": inference.rule_id,
        "subject": encode_id(inference.subject),
        "conclusion": {"predicate": inference.predicate, "arguments": [encode_id(key) for key in inference.arguments],
                       "labels": labels},
        "external_target": inference.external_target,
        "proofs": encode_proofs(inference.proofs),
        "alternative_proofs": encode_proofs(inference.alternative_proofs),
        "provenance": {ref: provenances[ref] for ref in sorted(refs)},
        "limitations": list(inference.limitations),
    }


def measure(demo: Demonstration, graph: nx.MultiDiGraph) -> Record:
    """Measure five warm calls and verify every conclusion in the selected result."""
    start = perf_counter_ns()
    expected = demo.operation()
    times = [perf_counter_ns() - start]
    for _ in range(4):
        start = perf_counter_ns()
        result = demo.operation()
        times.append(perf_counter_ns() - start)
        require(result == expected, "Reasoning returned nondeterministic results")
    require(demo.conclusion in expected.conclusions, "Selected conclusion did not survive repeat verification")
    if demo.conclusion.rule_id == "R6":
        verify_citation_result(graph, demo.inputs[0], expected)
    else:
        for inference in expected.conclusions:
            verify_inference(graph, inference)
    return {
        **explain(graph, demo.conclusion),
        "status": "verified",
        "input": [encode_id(key) for key in demo.inputs],
        "search_scope": {
            "conclusions_returned": len(expected.conclusions),
            "proofs_verified": sum(len(item.proofs) + len(item.alternative_proofs) for item in expected.conclusions),
            "truncated": expected.truncated, "stop_reasons": list(expected.stop_reasons),
            "depth_limit": expected.depth_limit, "examined_edges": expected.examined_edges,
        },
        "execution": {"calls": len(times), "median_ms": round(median(times) / 1_000_000, 6)},
    }


def run(root: Path) -> Record:
    """Validate the source snapshot, write the reasoning report and check all protected inputs."""
    protected = (RAW_PATH, CLEANED_PATH, GRAPH_PATH)
    before = {name: sha256_bytes((root / name).read_bytes()) for name in protected}
    start = perf_counter_ns()
    graph = load_graph(root / GRAPH_PATH, snapshot_path=root / CLEANED_PATH)
    engine = ReasoningEngine(graph)
    setup_ms = (perf_counter_ns() - start) / 1_000_000
    initial = graph_json(graph)
    require(sha256_bytes(initial) == before[GRAPH_PATH], "Loaded graph does not match authoritative serialization")
    counts = {"nodes": graph.number_of_nodes(), "edges": graph.number_of_edges(),
              "evidence_records": len(graph.graph["evidence"])}
    start = perf_counter_ns()
    examples = real_examples(graph, engine)
    selection_ms = (perf_counter_ns() - start) / 1_000_000
    rows = []
    for rule, demo in examples.items():
        if demo is None:
            rows.append({"rule_id": rule, "status": "no_suitable_real_example",
                         "limitations": list(RULES[rule][1])})
        else:
            rows.append(measure(demo, graph))
    require(graph_json(graph) == initial, "Reasoning mutated the authoritative graph")
    after = {name: sha256_bytes((root / name).read_bytes()) for name in protected}
    require(before == after, "A protected dataset or graph changed during reasoning")
    report = {
        "step": 46, "source": "validated OpenAlex snapshot",
        "schema_version": graph.graph["schema_version"], "snapshot": graph.graph["snapshot"],
        "graph_counts": counts, "protected_sha256_before": before, "protected_sha256_after": after,
        "verification": {"graph_unchanged": True, "deterministic": True,
                         "all_returned_conclusions_checked": True,
                         "canonical_citation_paths_verified": sum(
                             row["search_scope"]["conclusions_returned"]
                             for row in rows if row["rule_id"] == "R6" and row["status"] == "verified"
                         )},
        "execution": {"validation_and_setup_ms": round(setup_ms, 3), "example_selection_ms": round(selection_ms, 3),
                      "timing_scope": "Per-rule timings are warm calls, excluding proof validation and I/O. "
                                      "Example selection includes the first citation index build."},
        "citation_budget": {"default_depth": CITATION_DEPTH, "maximum_depth": MAX_CITATION_DEPTH,
                            "maximum_examined_edges": MAX_EXAMINED_EDGES, "maximum_results": MAX_RESULTS},
        "rules": rows,
        "limitations": ["Conclusions are scoped to the recorded snapshot.",
                        "Missing or omitted evidence does not establish a negative fact.",
                        "This report does not assess research method usage."],
    }
    data = (json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")
    atomic_write(root / REPORT_PATH, data)
    return report


def main() -> int:
    try:
        report = run(ROOT)
    except (OSError, ValueError) as exc:
        print(f"Reasoning failed: {exc}", file=sys.stderr)
        return 1
    verified = sum(row["status"] == "verified" for row in report["rules"])
    print(f"Verified {verified} of {len(RULES)} real-data rule demonstrations. Wrote {REPORT_PATH}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
