"""Discover local method candidates and retain reproducible source coordinates."""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from typing import Any
from urllib.parse import urlsplit

from .graph_schema import (
    Record,
    distinct_texts,
    identifier_kind,
    require,
    valid_id,
    valid_text,
)
from .knowledge_graph import as_object, entries, key_order, observed_id, sha256_bytes

RAW_PATH = "data/raw_papers.json"
VOCABULARY_PATH = "data/research_method_vocabulary.json"
EXTERNAL_REGISTRY_PATH = "data/external_method_evidence.json"
REVIEW_STATES = {"unassessed", "unavailable", "ambiguous", "reviewed_insufficient", "contested", "accepted"}
SOURCE_ROLES = {"keyword", "topic"}
DASH = r"[-\u2010-\u2015\u2212]"
PERFORMED = re.compile(
    r"(?:^|:\s*|^In (?:this|the present) study,\s*)we\s+(?:(?:also|then)\s+)?"
    r"(?:use[ds]?|appl(?:y|ied)|employ(?:ed)?|perform(?:ed)?|evaluat(?:e|ed)|"
    r"train(?:ed)?|fit(?:ted)?|implement(?:ed)?|test(?:ed)?|conduct(?:ed)?|"
    r"overcome this problem using)\s+",
    re.IGNORECASE,
)
NON_PERFORMANCE = re.compile(
    r"\b(?:not|never|no|neither|without|will|could|would|might|should|plan(?:s|ned)?|"
    r"future work|prior work|previously|according to|et al|failed to|whether|"
    r"cited researchers|cited authors|other authors|earlier researchers|"
    r"as reported|borrowed from|results from|merely|as an example|hypothetical)\b",
    re.IGNORECASE,
)
DIRECT_PREFIX = re.compile(
    r"(?:(?:a|an|the|standard|binary|multinomial)\s+)*"
    r"(?:machine learning models\s*\([^.;:)]*,\s*(?:and\s+)?)?",
    re.IGNORECASE,
)
TUNING = re.compile(
    r"^Then (?:the hyperparameters|[αλσ] and [αλσ]) (?:are|were) determined through ",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class EvidenceSource:
    """One identity-bound title, reconstructed abstract or descriptor from the snapshot."""

    paper_id: str
    kind: str
    path: str
    pointer: str
    snapshot_sha256: str
    text: str
    subject: str | tuple | None = None
    external: Record | None = None

    def locate(self, start: int, end: int) -> Record:
        """Return a citation to a half-open character span in the exact rendered source."""
        require(type(start) is int and type(end) is int and 0 <= start < end <= len(self.text),
                f"{self.pointer}: invalid source span")
        result = {
            "kind": self.kind, "path": self.path, "pointer": self.pointer,
            "snapshot_sha256": self.snapshot_sha256, "text_sha256": sha256_bytes(self.text.encode("utf-8")),
            "span": [start, end],
        }
        if self.external is not None:
            result["external"] = self.external
        return result


def reconstruct_abstract(index: Any) -> str | None:
    """Reconstruct a complete zero-based token sequence, inserting one space between tokens."""
    if index is None or index == {}:
        return None
    tokens = {}
    for token, positions in as_object(index, "abstract inverted index").items():
        require(valid_text(token), "Abstract inverted index contains an invalid token")
        require(isinstance(positions, list) and bool(positions), "Abstract token positions must be a nonempty array")
        for index_position in positions:
            require(type(index_position) is int and index_position >= 0 and index_position not in tokens,
                    "Abstract inverted index contains an invalid or repeated position")
            tokens[index_position] = token
    require(len(tokens) == max(tokens) + 1, "Abstract inverted index has missing positions")
    return " ".join(tokens[i] for i in range(len(tokens)))


def vocabulary_entries(vocabulary: Record) -> dict[str, Record]:
    """Validate the vocabulary schema without conferring approval on proposed entries."""
    require(valid_text(vocabulary.get("version")), "Vocabulary version is required")
    by_id = {}
    for index, value in enumerate(entries(vocabulary.get("entries"), "vocabulary entries")):
        row = as_object(value, f"vocabulary entry {index}")
        method = row.get("id")
        require(isinstance(method, str) and identifier_kind(("method", method)) == "ResearchMethod"
                and method not in by_id, f"Invalid or duplicate method identifier {method!r}")
        require(all(valid_text(row.get(field)) for field in ("preferred_label", "definition", "include", "exclude")),
                f"{method}: method label, definition and criteria are required")
        require(all(distinct_texts(row.get(field)) for field in ("aliases", "ambiguous_terms")),
                f"{method}: aliases and ambiguous terms must be distinct text lists")
        require(row.get("approval_status") in ("proposed", "approved", "retired"),
                f"{method}: invalid vocabulary approval status")
        by_id[method] = row
    return by_id


def _term_pattern(term: str) -> str:
    parts = re.split(r"[-\s]+", term)
    return rf"(?<!\w){rf'(?:\s*{DASH}\s*|\s+)'.join(map(re.escape, parts))}(?!\w)"


def method_matches(text: str, method: Record) -> Iterator[tuple[re.Match[str], str]]:
    """Find specific names and ambiguous candidates without overlapping duplicate hits."""
    names = [method["preferred_label"], *method["aliases"]]
    if method["id"] == "m0002":
        # An explicit fold count resolves the generic phrase to the vocabulary entry.
        names.append("0-fold cross-validation")
    specific = []
    for level, terms in (("specific", names), ("ambiguous", method["ambiguous_terms"])):
        patterns = []
        for term in sorted(terms, key=lambda value: (-len(value), value.casefold())):
            pattern = _term_pattern(term)
            if term == "0-fold cross-validation":
                pattern = pattern.replace("0", r"(?:[2-9]|[1-9][0-9]+)", 1)
            patterns.append(pattern)
        if not patterns:
            continue
        for hit in re.finditer("|".join(patterns), text, re.IGNORECASE):
            if level == "specific":
                specific.append(hit.span())
            if level == "specific" or all(hit.end() <= start or hit.start() >= end for start, end in specific):
                yield hit, level


def explicit_usage_signal(text: str, method: Record) -> bool:
    """Match a specifically identified method governed by an own-study action."""
    for sentence in re.split(r"(?<=[.!?])\s+|;\s+", text):
        action = PERFORMED.search(sentence) or (TUNING.search(sentence) if method["id"] == "m0002" else None)
        if action and not NON_PERFORMANCE.search(sentence) and any(
            quality == "specific" and hit.start() >= action.end()
            and DIRECT_PREFIX.fullmatch(sentence[action.end():hit.start()])
            for hit, quality in method_matches(sentence, method)
        ):
            return True
    return False


def containing_sentence(text: str, start: int, end: int) -> str:
    """Recover surrounding context so a review cannot hide nearby negation by cropping."""
    boundaries = [0, *(match.end() for match in re.finditer(r"(?<=[.!?])\s+", text)), len(text)]
    left = max(boundary for boundary in boundaries if boundary <= start)
    right = min(boundary for boundary in boundaries if boundary >= end)
    return text[left:right].strip()


def external_sources(registry: Record, papers: dict[str, Record], digest: str) -> dict[tuple[str, str], EvidenceSource]:
    """Validate recorded public excerpts and their exact correspondence to snapshot works."""
    require(type(registry.get("format_version")) is int and registry["format_version"] == 1,
            "Unknown external registry format")
    sources = {}
    seen = set()
    for i, value in enumerate(entries(registry.get("entries"), "external registry entries")):
        row = as_object(value, f"external evidence {i}")
        ref = row.get("id")
        require(valid_text(ref) and ref not in seen, "Invalid or duplicate external evidence ID")
        seen.add(ref)
        work, doi = row.get("paper_id"), row.get("doi")
        require(valid_id(work, "work") and work in papers and valid_text(doi), f"{ref}: missing work or DOI")
        paper = papers[work]
        require(valid_text(paper.get("doi")) and doi.casefold() == paper["doi"].casefold()
                and row.get("title") == paper["title"], f"{ref}: external identity disagrees with the collected paper")
        require(row.get("kind") in ("abstract", "publication_text")
                and row.get("access") in ("public_abstract", "public_preview", "open_full_text"),
                f"{ref}: invalid source or access type")
        require(row["access"] != "public_abstract" or row["kind"] == "abstract",
                f"{ref}: public abstract cannot be registered as full text")
        require(all(valid_text(row.get(field)) for field in ("url", "identity_url", "document_version", "access_date")),
                f"{ref}: missing source identity or version")
        for field in ("url", "identity_url"):
            url = urlsplit(row[field])
            require(url.scheme == "https" and bool(url.hostname) and not url.username and not url.password
                    and not any(ch.isspace() for ch in row[field]), f"{ref}: invalid HTTPS source URL")
        require(date.fromisoformat(row["access_date"]).isoformat() == row["access_date"], f"{ref}: invalid access date")
        locator = as_object(row.get("locator"), f"{ref} locator")
        passage = row.get("excerpt")
        require(valid_text(passage) and len(passage.split()) <= 25 and valid_text(locator.get("section"))
                and valid_text(locator.get("anchor")) and passage.startswith(locator["anchor"])
                and ("page" not in locator or type(locator["page"]) is int and locator["page"] >= 1),
                f"{ref}: precise locator and short exact excerpt required")
        require(sha256_bytes(passage.encode("utf-8")) == row.get("excerpt_sha256"), f"{ref}: excerpt checksum mismatch")
        pointer = f"/entries/{i}/excerpt"
        metadata = {field: row[field] for field in (
            "id", "paper_id", "doi", "url", "identity_url", "document_version", "access_date", "access", "locator",
        )}
        sources[EXTERNAL_REGISTRY_PATH, pointer] = EvidenceSource(
            work, row["kind"], EXTERNAL_REGISTRY_PATH, pointer, digest, passage, external=metadata,
        )
    return sources


def snapshot_sources(raw: list, cleaned: list, raw_sha: str, cleaned_sha: str, cleaned_path: str) -> tuple[
    dict[tuple[str, str], EvidenceSource], dict[str, Record]
]:
    """Inspect only local records and associate content by canonical work ID."""
    raw_rows = {}
    for index, value in enumerate(raw):
        row = as_object(value, f"{RAW_PATH}#/{index}")
        work = row.get("id")
        require(valid_id(work, "work") and work not in raw_rows, f"{RAW_PATH}#/{index}: ambiguous work identity")
        raw_rows[work] = (index, row)
    sources = {}
    papers = {}
    for clean_index, row in enumerate(cleaned):
        work = row["id"]
        require(work in raw_rows and work not in papers, f"{work}: missing or duplicate work identity")
        raw_index, raw_row = raw_rows[work]
        raw_doi = raw_row.get("doi")
        require(not row.get("doi") or isinstance(raw_doi, str) and row["doi"] == raw_doi.strip(),
                f"{work}: raw and cleaned DOI disagree")
        raw_path = f"/{raw_index}"
        clean_path = f"/{clean_index}"

        def add(kind: str, text: Any, path: str, pointer: str, digest: str, subject: Any = None,
                *, paper_id: str = work) -> None:
            if valid_text(text):
                sources[path, pointer] = EvidenceSource(paper_id, kind, path, pointer, digest, text, subject)

        abstract = None
        abstract_state = "withheld" if raw_row.get("abstract_withheld") is True else "unavailable"
        if abstract_state == "unavailable":
            try:
                abstract = reconstruct_abstract(raw_row.get("abstract_inverted_index"))
            except ValueError as exc:
                abstract_state = f"invalid index: {exc}"
            if abstract is not None:
                abstract_state = "available"
        add("abstract", abstract, RAW_PATH, raw_path + "/abstract_inverted_index", raw_sha)
        add("title", row.get("title"), cleaned_path, clean_path + "/title", cleaned_sha)
        for array, role in (("keywords", "keyword"), ("topics", "topic"), ("publication_sources", "source")):
            for index, entity in enumerate(row[array]):
                subject = observed_id(entity, role, work, index) if role in SOURCE_ROLES else None
                add(role if subject else "publication_metadata", entity.get("name"),
                    cleaned_path, f"{clean_path}/{array}/{index}/name", cleaned_sha, subject)
        primary = raw_row.get("primary_location") or {}
        for field in ("raw_source_name", "raw_type", "version"):
            add("publication_metadata", primary.get(field), RAW_PATH, f"{raw_path}/primary_location/{field}", raw_sha)
        papers[work] = {"paper_id": work, "title": row["title"], "doi": row.get("doi"),
                        "abstract_status": abstract_state,
                        "abstract_source": raw_path + "/abstract_inverted_index" if abstract is not None else None}
    return sources, dict(sorted(papers.items(), key=lambda item: key_order(item[0])))


def discover(sources: dict[tuple[str, str], EvidenceSource], methods: dict[str, Record]) -> list[Record]:
    """Return reproducible keyword and passage leads, never reviewed assertions."""
    candidates = []
    for source in sources.values():
        for method_id, method in methods.items():
            for match, level in method_matches(source.text, method):
                candidates.append({
                    "paper_id": source.paper_id, "method_id": method_id, "match_quality": level,
                    "state": "unassessed" if level == "specific" else "ambiguous",
                    "matched_term": match.group(), "source": source.locate(*match.span()),
                    "candidate_kind": (
                        "DESCRIBES_METHOD" if source.kind in SOURCE_ROLES else
                        "MENTIONS_METHOD" if source.kind in ("title", "abstract", "publication_text") else "metadata_lead"
                    ),
                })
    return sorted(candidates, key=lambda row: (
        row["paper_id"], row["method_id"], row["source"]["path"], row["source"]["pointer"], row["source"]["span"],
    ))
