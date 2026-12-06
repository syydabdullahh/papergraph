"""Step 45 entry point. Run from the repository with python -m src.build_graph."""

import json
import os
import sys
import tracemalloc
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter

import networkx as nx

from .graph_schema import require
from .knowledge_graph import (
    BUILD_REPORT_NAME,
    CLEANED_PATH,
    PUBLISHED_GRAPH_NAME,
    TAXONOMY_LEVELS,
    as_object,
    build_graph,
    entries,
    graph_json,
    graph_statistics,
    load_graph,
    parse_json,
    sha256_bytes,
    verify_graph_report,
)

ROOT = Path(__file__).resolve().parent.parent
RAW_PATH = "data/raw_papers.json"
REPORT_PATH = "outputs/preprocessing_report.json"


def upstream_conflicts(preprocessing: dict) -> list:
    """Keep upstream evidence and block a build if a discarded parent cannot be audited."""
    recorded = as_object(preprocessing.get("metadata_conflicts"), REPORT_PATH + " metadata_conflicts")
    details = entries(recorded.get("details"), REPORT_PATH + " metadata_conflicts.details")
    require(recorded.get("count") == len(details), f"{REPORT_PATH}: inconsistent metadata conflict count")
    for index, item in enumerate(details):
        location = f"{REPORT_PATH}#/metadata_conflicts/details/{index}"
        conflict = as_object(item, location)
        if conflict.get("entity_type") == "topic" and conflict.get("field") in TAXONOMY_LEVELS:
            kept, discarded = conflict.get("retained_value"), conflict.get("discarded_value")
            if isinstance(kept, dict) and isinstance(discarded, dict) and kept.get("id") != discarded.get("id"):
                # The report records alternatives but does not retain both source-row chains.
                raise ValueError(f"{location}: disputed taxonomy parent was collapsed during preprocessing. "
                                 "Review the original observations before building an authoritative graph.")
    return details


def publish_graph_pair(staged_graph: Path, output: Path, report: dict) -> None:
    """Publish the report last as the commit record for the graph's exact bytes."""
    report_path = output.with_name(BUILD_REPORT_NAME)
    report_data = (json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    verify_graph_report(staged_graph.read_bytes(), report)
    staged_report = None
    try:
        with NamedTemporaryFile(dir=output.parent, delete=False) as stream:
            staged_report = Path(stream.name)
            stream.write(report_data)
            stream.flush()
            os.fsync(stream.fileno())
        # A process interrupted after this point leaves an explicitly incomplete publication.
        report_path.unlink(missing_ok=True)
        staged_graph.replace(output)
        staged_report.replace(report_path)
        verify_graph_report(output.read_bytes(), as_object(
            parse_json(report_path.read_bytes(), str(report_path)), "graph build report",
        ))
    finally:
        if staged_report is not None:
            staged_report.unlink(missing_ok=True)


def execute(root: Path) -> dict:
    """Build, round-trip and publish the graph and build report."""
    started = perf_counter()
    cleaned_bytes = (root / CLEANED_PATH).read_bytes()
    checksums = {RAW_PATH: sha256_bytes((root / RAW_PATH).read_bytes()), CLEANED_PATH: sha256_bytes(cleaned_bytes)}
    papers = entries(parse_json(cleaned_bytes, CLEANED_PATH), CLEANED_PATH)
    report_bytes = (root / REPORT_PATH).read_bytes()
    preprocessing = as_object(parse_json(report_bytes, REPORT_PATH), REPORT_PATH)
    upstream_details = upstream_conflicts(preprocessing)

    tracemalloc.start()
    temporary = None
    try:
        graph = build_graph(papers, checksums[CLEANED_PATH])
        construction_seconds = perf_counter() - started
        data = graph_json(graph)
        output = root / "outputs" / PUBLISHED_GRAPH_NAME
        output.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=output.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        reloaded = load_graph(temporary, snapshot_path=root / CLEANED_PATH)
        require(data == graph_json(reloaded), "Round-trip changed graph attributes, facts or evidence")
        elapsed = perf_counter() - started
        peak_python_bytes = tracemalloc.get_traced_memory()[1]
        after = {path: sha256_bytes((root / path).read_bytes()) for path in checksums}
        require(checksums == after, "Dataset input changed during the build")
        report = {
            **graph_statistics(reloaded),
            "input_checksums_before": checksums,
            "input_checksums_after": after,
            "upstream_conflicts": {
                "path": REPORT_PATH, "sha256": sha256_bytes(report_bytes),
                "pointer": "/metadata_conflicts/details", "details": upstream_details,
            },
            "validation": {
                "status": "passed", "invalid_facts": 0, "round_trip_equal": True,
                "snapshot_evidence_verified": True, "datasets_unchanged": True,
            },
            "execution": {
                "python": sys.version.split()[0], "networkx": nx.__version__,
                "construction_seconds": round(construction_seconds, 3),
                "seconds_through_round_trip": round(elapsed, 3),
                "peak_traced_python_bytes": peak_python_bytes,
                "graph_bytes": len(data), "graph_sha256": sha256_bytes(data),
            },
        }
        publish_graph_pair(temporary, output, report)
        return report
    finally:
        tracemalloc.stop()
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main() -> int:
    try:
        report = execute(ROOT)
    except (OSError, ValueError) as exc:
        print(f"Graph build failed: {exc}", file=sys.stderr)
        return 1
    print(f"Validated and saved {report['nodes']:,} nodes and {report['edges']:,} edges.")
    print(f"Graph JSON: {report['execution']['graph_bytes']:,} bytes; round trip matched.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
