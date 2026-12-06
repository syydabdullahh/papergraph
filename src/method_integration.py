"""Apply explicitly supplied method reviews to a separate copy of the baseline graph."""

import argparse
import copy
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import networkx as nx

from .graph_schema import (
    METHOD_PREDICATES,
    NodeId,
    Record,
    encode_id,
    require,
    valid_text,
    validate_method_evidence,
    validate_relationship,
)
from .knowledge_graph import (
    CLEANED_PATH,
    ENRICHED_GRAPH_NAME,
    ENRICHED_REPORT_NAME,
    PUBLISHED_GRAPH_NAME,
    as_object,
    atomic_write,
    entries,
    graph_json,
    graph_statistics,
    json_text,
    load_graph,
    parse_json,
    sha256_bytes,
    stage_output,
    validate_graph,
)
from .method_evidence import (
    EXTERNAL_REGISTRY_PATH,
    RAW_PATH,
    REVIEW_STATES,
    SOURCE_ROLES,
    VOCABULARY_PATH,
    EvidenceSource,
    containing_sentence,
    discover,
    explicit_usage_signal,
    external_sources,
    method_matches,
    snapshot_sources,
    vocabulary_entries,
)

ROOT = Path(__file__).resolve().parent.parent
BASELINE_PATH = f"outputs/{PUBLISHED_GRAPH_NAME}"
EVIDENCE_REPORT = "outputs/method_evidence_report.json"
CANDIDATE_PATH = "outputs/method_evidence_candidates.json"
ENRICHED_PATH = f"outputs/{ENRICHED_GRAPH_NAME}"
ENRICHED_REPORT = f"outputs/{ENRICHED_REPORT_NAME}"
CONTEXTS = {"own_performed", "background", "prior_work", "future_work", "negated", "unclear"}
REVIEWED = {"reviewed_insufficient", "contested", "accepted"}
REVIEW_PROVENANCE_FIELDS = ("reviewer_role", "reviewer_registration_id", "approval_basis")


@dataclass(slots=True)
class IntegrationResult:
    """Validated enrichment and the explicitly approved records needed to reload it."""

    graph: nx.MultiDiGraph
    methods: dict[NodeId, Record]
    approvals: dict[str, Record]
    decisions: list[Record]
    origin: str


def _review_metadata(row: Record) -> None:
    for field in ("reviewer", "review_date", "rationale"):
        require(valid_text(row.get(field)), f"Missing {field}")
    for field in REVIEW_PROVENANCE_FIELDS:
        require(field not in row or valid_text(row[field]), f"Invalid {field}")
    require(date.fromisoformat(row["review_date"]).isoformat() == row["review_date"], "Invalid review date")


def vocabulary_content_sha256(release: str, entry: Record) -> str:
    """Bind curatorial approval to all vocabulary content and its exact release."""
    content = {field: value for field, value in entry.items() if field not in ("approval", "approval_status")}
    return sha256_bytes(json_text({"release": release, "entry": content}).encode("utf-8"))


def _approved_vocabulary(vocabulary: Record, methods: dict[str, Record]) -> tuple[dict[NodeId, Record], dict[str, Record]]:
    attrs = {}
    approvals = {}
    for method_id, entry in sorted(methods.items()):
        if entry["approval_status"] != "approved":
            continue
        approval = as_object(entry.get("approval"), f"{method_id}: vocabulary approval")
        _review_metadata(approval)
        require(valid_text(approval.get("review_id")) and valid_text(approval.get("reference")),
                f"{method_id}: vocabulary approval requires a review ID and reference")
        require(approval.get("vocabulary_release") == vocabulary["version"]
                and approval.get("content_sha256") == vocabulary_content_sha256(vocabulary["version"], entry),
                f"{method_id}: approval does not match vocabulary content and release")
        ref = approval["review_id"]
        require(ref not in approvals, f"Duplicate review ID {ref!r}")
        key = ("method", method_id)
        attrs[key] = {
            "preferred_label": entry["preferred_label"], "definition": entry["definition"],
            "status": "active", "vocabulary_release": vocabulary["version"], "aliases": entry["aliases"],
            "scope_note": entry["include"],
        }
        approvals[ref] = {
            **approval, "kind": "method_review", "predicate": "vocabulary_entry", "status": "accepted",
            "method": encode_id(key), "vocabulary_release": vocabulary["version"],
        }
    return attrs, approvals


def _check_source(row: Record, sources: dict[tuple[str, str], EvidenceSource]) -> tuple[EvidenceSource, str]:
    location = as_object(row.get("source"), "review source")
    path, pointer = location.get("path"), location.get("pointer")
    require(valid_text(path) and valid_text(pointer) and (path, pointer) in sources, "Unknown local source or registry pointer")
    source = sources[path, pointer]
    require(source.paper_id == row["paper_id"], "Source belongs to a different paper")
    span = location.get("span")
    require(isinstance(span, list) and len(span) == 2, "Source requires a character span")
    start, end = span
    require(source.locate(start, end) == location, "Source locator or checksum mismatch")
    return source, source.text[start:end]


def _scope_key(value: object) -> str | None:
    if isinstance(value, str):
        words = re.findall(r"[^\W_]+", value.casefold())
        if len(words) >= 2 and not set(words) <= {"unknown", "scope", "whole", "entire", "paper", "study", "unspecified"}:
            return " ".join(words)
    return None


def _review_record(row: Record, baseline: nx.MultiDiGraph, sources: dict[tuple[str, str], EvidenceSource],
                   entries_by_id: dict[str, Record], release: str, approved: dict[NodeId, Record]) -> Record:
    paper, accession, predicate = row.get("paper_id"), row.get("method_id"), row.get("predicate")
    require(isinstance(paper, str) and paper in baseline
            and baseline.nodes[paper].get("collection_role") == "collected_article", "Unknown collected paper")
    require(isinstance(accession, str) and accession in entries_by_id
            and isinstance(predicate, str) and predicate in METHOD_PREDICATES, "Unknown method or predicate")
    key = ("method", accession)
    require(row.get("vocabulary_release") == release, "Review uses a different vocabulary release")
    require(row["status"] != "accepted" or key in approved, "Vocabulary entry is not approved")
    require(row["status"] != "accepted" or "vocabulary_content_sha256" in row,
            "Accepted method relationship requires vocabulary_content_sha256")
    _review_metadata(row)
    source, passage = _check_source(row, sources)
    scope = row.get("scope")
    require(valid_text(scope), "A study or mapping scope is required")
    require(any(level == "specific" for _, level in method_matches(passage, entries_by_id[accession])),
            "Passage does not identify the method unambiguously")
    subject = paper
    evidence = {
        "kind": "method_review", "review_id": row["review_id"], "status": row["status"],
        "predicate": predicate, "reviewer": row["reviewer"], "review_date": row["review_date"],
        "rationale": row["rationale"], "scope": scope, "paper_id": paper,
        "method": encode_id(key), "vocabulary_release": release, "source_type": source.kind,
        "reference": f"{source.path}#{source.pointer}",
        "locator": f"chars:{row['source']['span'][0]}:{row['source']['span'][1]}",
        "version": source.snapshot_sha256, "source": row["source"],
    }
    evidence.update({field: row[field] for field in REVIEW_PROVENANCE_FIELDS if field in row})
    if "vocabulary_content_sha256" in row:
        digest = vocabulary_content_sha256(release, entries_by_id[accession])
        require(row["vocabulary_content_sha256"] == digest, "Review does not match vocabulary content")
        evidence["vocabulary_content_sha256"] = digest
    if predicate == "DESCRIBES_METHOD":
        require(source.kind in SOURCE_ROLES and source.subject is not None, "A linked keyword or topic is required")
        subject = source.subject
        require(baseline.has_edge(paper, subject, f"HAS_{source.kind.upper()}"), "Descriptor is not linked to the paper")
    else:
        require(source.kind in ("title", "abstract", "publication_text"), "A title, abstract or registered passage is required")
        require(isinstance(row.get("context"), str) and row["context"] in CONTEXTS, "Invalid or missing passage context")
        require(all(valid_text(row.get(field)) for field in ("attribution", "access_date", "passage_or_paraphrase")),
                "Missing attribution, access date or excerpt/paraphrase")
        require(date.fromisoformat(row["access_date"]).isoformat() == row["access_date"], "Invalid access date")
        if source.external is not None:
            doi = baseline.nodes[paper].get("doi")
            require(valid_text(doi) and doi.casefold() == source.external["doi"].casefold(),
                    "External evidence DOI does not match the baseline work")
            evidence["reference"] = source.external["url"]
            evidence["version"] = source.external["document_version"]
            require(row["access_date"] >= source.external["access_date"], "Review predates the recorded source access")
        text = row["passage_or_paraphrase"]
        require(row.get("text_kind") in ("excerpt", "paraphrase"), "Specify whether evidence is an excerpt or paraphrase")
        if row["text_kind"] == "excerpt":
            require(text == passage and len(text.split()) <= 25, "Excerpt must match the selected span and fit 25 words")
        if predicate == "USES_METHOD":
            require(source.kind in ("abstract", "publication_text"), "Usage assessment requires an abstract or publication passage")
            require(_scope_key(scope) is not None, "Usage assessment requires a specific study scope")
        if predicate == "USES_METHOD" and row["status"] == "accepted":
            require(row["context"] == "own_performed", "Usage must document the paper's own performed procedure")
            method = entries_by_id[accession]
            full_sentence = containing_sentence(source.text, *row["source"]["span"])
            require(explicit_usage_signal(passage, method) and explicit_usage_signal(full_sentence, method),
                    "Passage and surrounding context must attribute performance of this method to the study")
        evidence.update({field: row[field] for field in (
            "context", "attribution", "access_date", "passage_or_paraphrase", "text_kind",
        )})
        if "access_date_basis" in row:
            require(valid_text(row["access_date_basis"]), "Invalid access date basis")
            evidence["access_date_basis"] = row["access_date_basis"]
        evidence["reports_own_performed_procedure"] = row["context"] == "own_performed"
        evidence["contested"] = row["status"] == "contested"
    evidence["subject"] = encode_id(subject)
    return evidence


def _blocked_reviews(records: dict[str, Record], input_rows: dict[str, Record],
                     baseline: nx.MultiDiGraph, methods: dict[str, Record]) -> dict[str, list[str]]:
    """Withhold an affected usage scope until a second reviewer resolves all live disputes."""
    disputes = defaultdict(set)
    for ref, row in input_rows.items():
        if row["status"] != "contested" and not (
            row["status"] == "reviewed_insufficient" and row.get("context") == "negated"
        ):
            continue
        predicate = row.get("predicate")
        require(isinstance(predicate, str) and predicate in METHOD_PREDICATES,
                f"{ref}: competing assessment must identify a valid predicate")
        if predicate != "USES_METHOD":
            continue
        paper, method = row.get("paper_id"), row.get("method_id")
        require(isinstance(paper, str) and paper in baseline
                and baseline.nodes[paper].get("collection_role") == "collected_article"
                and isinstance(method, str) and method in methods,
                f"{ref}: competing assessment must identify the collected paper and vocabulary method")
        scope = _scope_key(row.get("scope"))
        disputes[paper, method, scope].add(ref)
    blocked = {}
    for ref, evidence in records.items():
        if evidence["predicate"] != "USES_METHOD" or evidence["status"] != "accepted":
            continue
        prefix = (evidence["paper_id"], evidence["method"][1])
        live = disputes[(*prefix, _scope_key(evidence["scope"]))] | disputes[(*prefix, None)]
        resolutions = input_rows[ref].get("resolves", [])
        require(isinstance(resolutions, list) and all(isinstance(value, str) and value in live and value in records
                                                     for value in resolutions),
                f"{ref}: resolution must cite valid disputes in the same scope")
        require(all(evidence["reviewer"] != records[other]["reviewer"]
                    and evidence["review_date"] >= records[other]["review_date"] for other in resolutions),
                f"{ref}: disputes require a second reviewer and a review date at or after the disputed record")
        if resolutions:
            evidence["resolves"] = sorted(set(resolutions))
        if live.difference(resolutions):
            blocked[ref] = sorted(live.difference(resolutions))
    return blocked


def integrate(baseline: nx.MultiDiGraph, vocabulary: Record, ledger: Record,
              sources: dict[tuple[str, str], EvidenceSource]) -> IntegrationResult:
    """Stage only reviewer-approved, grounded claims. Preserve the supplied graph."""
    origin = ledger.get("origin")
    require(origin in ("human_review", "synthetic"), "Ledger origin must be human_review or synthetic")
    methods = vocabulary_entries(vocabulary)
    approved, approvals = _approved_vocabulary(vocabulary, methods)
    reviews = {}
    for index, item in enumerate(entries(ledger.get("records"), "review records")):
        row = as_object(item, f"review record {index}")
        ref = row.get("review_id")
        require(valid_text(ref) and ref not in reviews and ref not in approvals, f"Invalid or duplicate review ID {ref!r}")
        reviews[ref] = row

    decisions = []
    grounded = {}
    for ref, row in sorted(reviews.items()):
        state = row.get("status")
        require(isinstance(state, str) and state in REVIEW_STATES, f"{ref}: unknown review state")
        decision = {"review_id": ref, "review_state": state, "paper_id": row.get("paper_id"),
                    "predicate": row.get("predicate"), "method_id": row.get("method_id")}
        decisions.append(decision)
        if state in REVIEWED:
            try:
                grounded[ref] = _review_record(row, baseline, sources, methods, vocabulary["version"], approved)
            except ValueError as exc:
                decision.update(outcome="rejected", reason=str(exc))
        decision.setdefault("outcome", "inactive")

    blocked = _blocked_reviews(grounded, reviews, baseline, methods)
    accepted = {}
    for decision in decisions:
        ref = decision["review_id"]
        if ref in grounded:
            decision["evidence"] = grounded[ref]
        if ref not in grounded or grounded[ref]["status"] != "accepted":
            continue
        if ref in blocked:
            decision.update(outcome="withheld", competing_review_ids=blocked[ref],
                            reason="Unresolved competing assessments for the usage scope")
        else:
            accepted[ref] = grounded[ref]
            decision["outcome"] = "accepted"
    if not accepted:
        return IntegrationResult(baseline, {}, {}, decisions, origin)

    graph = copy.deepcopy(baseline)
    registry = graph.graph["evidence"]
    # The public derivative publishes approved vocabulary even when text-backed claims are withheld.
    public_release = ledger.get("public_release")
    if not isinstance(public_release, dict) or public_release.get("distribution") != "public_derivative":
        used_methods = {tuple(row["method"]) for row in accepted.values()}
        approved = {key: attrs for key, attrs in approved.items() if key in used_methods}
        approvals = {ref: row for ref, row in approvals.items() if tuple(row["method"]) in used_methods}
    for ref, row in approvals.items():
        key = tuple(row["method"])
        graph.add_node(key, kind="ResearchMethod", evidence=[ref], **approved[key])
        graph.add_edge(key, ("class", "ResearchMethod"), key="INSTANCE_OF", evidence=[ref])
    approvals.update(accepted)
    for ref, row in sorted(accepted.items()):
        source = sources[row["source"]["path"], row["source"]["pointer"]]
        subject = source.subject if row["predicate"] == "DESCRIBES_METHOD" else row["paper_id"]
        method = tuple(row["method"])
        predicate = row["predicate"]
        validate_relationship(graph, subject, method, predicate, {})
        validate_method_evidence(predicate, subject, method, vocabulary["version"], row, approvals)
        if not graph.has_edge(subject, method, predicate):
            graph.add_edge(subject, method, key=predicate, evidence=[])
        graph.edges[subject, method, predicate]["evidence"].append(ref)
    require(not (registry.keys() & approvals.keys()), "Review IDs collide with baseline provenance")
    registry.update(approvals)
    validate_graph(graph, approved_methods=approved, approved_reviews=approvals)
    return IntegrationResult(graph, approved, approvals, decisions, origin)


def _json_bytes(record: Record) -> bytes:
    return (json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")


def publish(root: Path, result: IntegrationResult, baseline_hash: str,
            authority: dict[str, str] | None = None) -> Record | None:
    """Round-trip an enriched file before committing its separate checksum report."""
    if not result.approvals:
        (root / ENRICHED_REPORT).unlink(missing_ok=True)
        (root / ENRICHED_PATH).unlink(missing_ok=True)
        return None
    require(result.origin == "human_review", "Synthetic evidence cannot be published")
    require(bool(authority), "Publication requires current authority checksums")
    data = graph_json(result.graph)
    report = {
        **graph_statistics(result.graph), "baseline_graph_sha256": baseline_hash,
        "authority_sha256": authority,
        "execution": {"graph_sha256": sha256_bytes(data), "graph_bytes": len(data)},
        "validation": {"status": "passed", "round_trip_equal": True},
    }
    graph_path, report_path = root / ENRICHED_PATH, root / ENRICHED_REPORT
    with (
        stage_output(graph_path, data) as staged_graph,
        stage_output(report_path, _json_bytes(report)) as staged_report,
    ):
        restored = load_graph(staged_graph, report_path=staged_report, snapshot_path=root / CLEANED_PATH,
                              approved_methods=result.methods, approved_reviews=result.approvals)
        require(graph_json(restored) == data, "Enriched graph changed during round-trip")
        report_path.unlink(missing_ok=True)
        staged_graph.replace(graph_path)
        staged_report.replace(report_path)
    return report["execution"]


def _current_inputs(root: Path, review_path: Path | None) -> tuple:
    """Load baseline, pinned authority inputs, and all available material."""
    protected = {path: (root / path).read_bytes() for path in (RAW_PATH, CLEANED_PATH, BASELINE_PATH)}
    checksums = {path: sha256_bytes(data) for path, data in protected.items()}
    baseline = load_graph(root / BASELINE_PATH, snapshot_path=root / CLEANED_PATH)
    vocabulary_bytes = (root / VOCABULARY_PATH).read_bytes()
    vocabulary = as_object(parse_json(vocabulary_bytes, VOCABULARY_PATH), "vocabulary")
    methods = vocabulary_entries(vocabulary)
    raw = entries(parse_json(protected[RAW_PATH], RAW_PATH), "raw snapshot")
    cleaned = entries(parse_json(protected[CLEANED_PATH], CLEANED_PATH), "cleaned snapshot")
    sources, papers = snapshot_sources(raw, cleaned, checksums[RAW_PATH], checksums[CLEANED_PATH], CLEANED_PATH)
    external_path = root / EXTERNAL_REGISTRY_PATH
    registry_bytes = external_path.read_bytes() if external_path.is_file() else b'{"format_version":1,"entries":[]}'
    registry = as_object(parse_json(registry_bytes, EXTERNAL_REGISTRY_PATH), "external registry")
    sources.update(external_sources(registry, papers, sha256_bytes(registry_bytes)))
    review_bytes = review_path.read_bytes() if review_path is not None else None
    ledger = (as_object(parse_json(review_bytes, str(review_path)), "review ledger")
              if review_bytes is not None else {"origin": "human_review", "records": []})
    authority = {"baseline": checksums[BASELINE_PATH], "vocabulary": sha256_bytes(vocabulary_bytes),
                 "external_registry": sha256_bytes(registry_bytes),
                 "reviews": sha256_bytes(review_bytes) if review_bytes is not None else sha256_bytes(b"")}
    return baseline, checksums, vocabulary, methods, sources, papers, ledger, authority


def load_current_integration(root: Path, review_path: Path) -> IntegrationResult:
    """Open the published graph with the independently validated approval inputs."""
    baseline, checksums, vocabulary, _, sources, _, ledger, authority = _current_inputs(root, review_path)
    require(ledger.get("origin") == "human_review", "Synthetic evidence cannot enter the published workflow")
    current = integrate(baseline, vocabulary, ledger, sources)
    require(bool(current.approvals), "No current accepted method assessments")
    restored = load_graph(root / ENRICHED_PATH, snapshot_path=root / CLEANED_PATH, authority_sha256=authority,
                          approved_methods=current.methods, approved_reviews=current.approvals)
    require(graph_json(restored) == graph_json(current.graph)
            and sha256_bytes(graph_json(baseline)) == checksums[BASELINE_PATH],
            "Published enrichment does not match current authority and baseline")
    current.graph = restored
    return current


def load_current_enrichment(root: Path, review_path: Path) -> nx.MultiDiGraph:
    """Open enriched output only for the current independent ledger and evidence."""
    return load_current_integration(root, review_path).graph


def run(root: Path, review_path: Path | None = None) -> Record:
    """Discover candidates, apply any explicitly supplied reviews and report coverage."""
    # Invalidate the previous commit before parsing input that might revoke it or fail validation.
    (root / ENRICHED_REPORT).unlink(missing_ok=True)
    baseline, checksums, vocabulary, methods, sources, papers, ledger, authority = _current_inputs(root, review_path)
    require(ledger.get("origin") == "human_review", "Synthetic evidence cannot enter the published workflow")
    candidates = discover(sources, methods)
    result = integrate(baseline, vocabulary, ledger, sources)
    require(sha256_bytes(graph_json(baseline)) == checksums[BASELINE_PATH], "Integration changed the baseline graph")
    enriched = publish(root, result, checksums[BASELINE_PATH], authority)
    require(all(sha256_bytes((root / path).read_bytes()) == digest for path, digest in checksums.items()),
            "Protected dataset or baseline changed")
    method_stats = Counter(row["predicate"] for row in result.approvals.values() if row["predicate"] in METHOD_PREDICATES)
    integrated_stats = graph_statistics(result.graph)
    baseline_stats = integrated_stats if result.graph is baseline else graph_statistics(baseline)
    usage_papers = {row["paper_id"] for row in result.approvals.values() if row["predicate"] == "USES_METHOD"}
    missing = [paper for paper in papers.values() if paper["abstract_status"] != "available"
               and paper["paper_id"] not in usage_papers]
    report = {
        "vocabulary_version": vocabulary["version"], "vocabulary_status": dict(
            Counter(row["approval_status"] for row in methods.values())
        ),
        "vocabulary_sha256": authority["vocabulary"],
        "review_ledger_sha256": authority["reviews"] if review_path is not None else None,
        "external_registry_sha256": authority["external_registry"],
        "external_evidence_registered": sum(source.external is not None for source in sources.values()),
        "papers_screened": len(papers), "source_counts": dict(Counter(source.kind for source in sources.values())),
        "abstract_statuses": dict(Counter(row["abstract_status"] for row in papers.values())),
        "candidate_records": len(candidates), "candidate_papers": len({row["paper_id"] for row in candidates}),
        "candidate_states": dict(Counter(row["state"] for row in candidates)),
        "candidate_methods": dict(Counter(row["method_id"] for row in candidates)),
        "review_states": dict(Counter(row["review_state"] for row in result.decisions)),
        "review_outcomes": dict(Counter(row["outcome"] for row in result.decisions)),
        "review_decisions": result.decisions,
        **({"public_release": ledger["public_release"]} if "public_release" in ledger else {}),
        "accepted_assessments": {predicate: method_stats[predicate] for predicate in sorted(METHOD_PREDICATES)},
        "method_edges": {predicate: integrated_stats["edges_by_predicate"][predicate]
                         for predicate in sorted(METHOD_PREDICATES)},
        "papers_requiring_source_collection": missing,
        "papers_without_accepted_usage": len(papers) - len(usage_papers),
        "baseline_counts": {key: baseline_stats[key] for key in ("nodes", "edges", "evidence_records")},
        "protected_sha256": checksums, "enrichment": enriched,
    }
    atomic_write(root / CANDIDATE_PATH, _json_bytes({
        "vocabulary_version": vocabulary["version"], "protected_sha256": checksums, "papers": list(papers.values()),
        "candidates": candidates,
    }))
    atomic_write(root / EVIDENCE_REPORT, _json_bytes(report))
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reviews", type=Path, help="Explicit reviewer-supplied JSON ledger")
    args = parser.parse_args()
    try:
        report = run(ROOT, args.reviews)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"Method integration failed: {exc}\n")
    print(f"Screened {report['papers_screened']} papers and recorded {report['candidate_records']} candidates.")
    print(f"Enriched graph published: {report['enrichment'] is not None}. Report: {EVIDENCE_REPORT}")


if __name__ == "__main__":
    main()
