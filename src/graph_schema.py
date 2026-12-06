"""Approved Step 44 catalogue, identifiers, and validation for direct facts."""

import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

import networkx as nx

from .preprocess_data import DOI_PATTERN, normalize_keyword, openalex_id

type Record = dict[str, Any]
type NodeId = str | tuple[Any, ...]

SCHEMA_VERSION = "step-44-final"
SCHEMA_PATH = "docs/knowledge_graph_schema.md"
CLASS_DEFINITIONS = {
    "Entity": ("Entity", "Root class of graph individuals.", None),
    "Work": ("Work", "An identified OpenAlex work.", "Entity"),
    "ResearchPaper": ("Research Paper", "A collected, validated research article.", "Work"),
    "Author": ("Author", "A person identified by an OpenAlex author ID.", "Entity"),
    "Authorship": ("Authorship", "A credited participation on a particular article.", "Entity"),
    "Institution": ("Institution", "An institution observed on an authorship.", "Entity"),
    "TaxonomyConcept": ("Taxonomy Concept", "A concept in the research taxonomy.", "Entity"),
    "ResearchTopic": ("Research Topic", "A research topic linked to a paper.", "TaxonomyConcept"),
    "Subfield": ("Subfield", "The taxonomy level between topic and field.", "TaxonomyConcept"),
    "Field": ("Field", "The taxonomy level between subfield and domain.", "TaxonomyConcept"),
    "Domain": ("Domain", "The broadest level of the imported research taxonomy.", "TaxonomyConcept"),
    "Keyword": ("Keyword", "A search descriptor linked to a paper.", "Entity"),
    "PublicationSource": ("Publication Source", "A venue or repository observed for a paper.", "Entity"),
    "ResearchMethod": ("Research Method", "A controlled concept describing a research procedure.", "Entity"),
}
OPENALEX_KINDS = {
    "Work": "work", "Author": "author", "Institution": "institution",
    "ResearchTopic": "topic", "Subfield": "subfield", "Field": "field",
    "Domain": "domain", "Keyword": "keyword", "PublicationSource": "source",
}
OBSERVATION_KINDS = {
    "institution": "Institution", "topic": "ResearchTopic",
    "keyword": "Keyword", "source": "PublicationSource",
}
TAXONOMY = (("ResearchTopic", "Subfield"), ("Subfield", "Field"), ("Field", "Domain"))
METHOD_PREDICATES = {"DESCRIBES_METHOD", "MENTIONS_METHOD", "USES_METHOD"}
SIGNATURES = {
    "HAS_AUTHORSHIP": {("ResearchPaper", "Authorship")},
    "HAS_AUTHOR": {("Authorship", "Author")},
    "HAS_AFFILIATION": {("Authorship", "Institution")},
    "HAS_TOPIC": {("ResearchPaper", "ResearchTopic")},
    "HAS_KEYWORD": {("ResearchPaper", "Keyword")},
    "PART_OF": set(TAXONOMY),
    "CITES": {("ResearchPaper", "ResearchPaper"), ("ResearchPaper", "Work")},
    "HAS_SOURCE": {("ResearchPaper", "PublicationSource")},
    "IS_A": {("KnowledgeClass", "KnowledgeClass")},
    "INSTANCE_OF": {
        (kind, "KnowledgeClass") for kind in (*OPENALEX_KINDS, "ResearchPaper", "Authorship", "ResearchMethod")
    },
    "DESCRIBES_METHOD": {("Keyword", "ResearchMethod"), ("ResearchTopic", "ResearchMethod")},
    "MENTIONS_METHOD": {("ResearchPaper", "ResearchMethod")},
    "USES_METHOD": {("ResearchPaper", "ResearchMethod")},
}


class GraphValidationError(ValueError):
    """An input, identifier or asserted fact violates the graph contract."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise GraphValidationError(message)


def valid_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value) and value == value.strip()


def valid_id(value: Any, kind: str) -> bool:
    return isinstance(value, str) and openalex_id(value, kind) == value


def nonnegative_int(value: Any) -> bool:
    return type(value) is int and value >= 0


def identifier_kind(key: NodeId) -> str:
    """Return the kind encoded by a canonical key, including scoped local keys."""
    if isinstance(key, str):
        for kind, namespace in OPENALEX_KINDS.items():
            if valid_id(key, namespace):
                return kind
    elif isinstance(key, tuple) and key:
        match key:
            case ("class", str(slug)) if slug in CLASS_DEFINITIONS:
                return "KnowledgeClass"
            case ("method", str(accession)) if re.fullmatch(r"m[0-9]{4,}", accession):
                return "ResearchMethod"
            case ("authorship", paper, "author", author) if valid_id(paper, "work") and valid_id(author, "author"):
                return "Authorship"
            case ("authorship", paper, "row", index) if valid_id(paper, "work") and nonnegative_int(index):
                return "Authorship"
            case ("observation", str(role), parent, index) if role in OBSERVATION_KINDS and nonnegative_int(index):
                if role == "institution" and identifier_kind(parent) == "Authorship":
                    return "Institution"
                if role != "institution" and valid_id(parent, "work"):
                    return OBSERVATION_KINDS[role]
    raise GraphValidationError(f"Invalid graph identifier {key!r}")


def encode_id(key: NodeId) -> str | list[Any]:
    """Encode canonical string and tuple keys as JSON strings and nested arrays."""
    identifier_kind(key)

    def encode(value: Any) -> Any:
        return [encode(part) for part in value] if isinstance(value, tuple) else value

    return encode(key)


def decode_id(value: Any) -> NodeId:
    """Restore and validate a JSON graph key."""
    def restore(part: Any, depth: int) -> Any:
        if isinstance(part, list):
            require(depth < 2, "Graph identifier has too many nested arrays")
            return tuple(restore(item, depth + 1) for item in part)
        require(isinstance(part, str) or nonnegative_int(part), f"Invalid identifier component {part!r}")
        return part

    key = restore(value, 0)
    identifier_kind(key)
    return key


def distinct_texts(value: Any) -> bool:
    return isinstance(value, list) and all(valid_text(item) for item in value) and len(set(value)) == len(value)


def validate_node(key: NodeId, attrs: Record, approved_methods: Mapping[Any, Record]) -> None:
    kind = identifier_kind(key)
    require(attrs.get("kind") == kind, f"{key!r}: expected node kind {kind}")
    required = {}
    optional = {}
    if kind == "Work":
        role = attrs.get("collection_role")
        require(role in ("collected_article", "external_stub"), f"{key}: invalid collection role")
        required["collection_role"] = lambda value: value == role
        if role == "collected_article":
            required.update(title=valid_text, document_type=lambda value: value == "article")
            optional = {
                "publication_year": lambda value: type(value) is int and value >= 1,
                "doi": lambda value: valid_text(value) and bool(DOI_PATTERN.fullmatch(value)),
                "cited_by_count": nonnegative_int,
            }
    elif kind == "KnowledgeClass":
        label, definition, _ = CLASS_DEFINITIONS[key[1]]
        required = {"label": lambda value: value == label, "definition": lambda value: value == definition}
    elif kind == "Authorship":
        required = {"row_index": nonnegative_int}
        optional = {"observed_name": valid_text}
        if key[2] == "row":
            require(attrs.get("row_index") == key[3], f"{key!r}: row index does not match identifier")
            required["observed_name"] = valid_text
    elif kind == "ResearchMethod":
        required = {
            "preferred_label": valid_text, "definition": valid_text,
            "status": lambda value: value in ("active", "retired"), "vocabulary_release": valid_text,
        }
        optional = {
            "aliases": distinct_texts, "scope_note": valid_text,
            "external_refs": lambda values: distinct_texts(values) and all(urlsplit(value).scheme for value in values),
        }
        fields = {field: val for field, val in attrs.items() if field not in ("kind", "evidence")}
        require(approved_methods.get(key) == fields, f"{key!r}: method is not in the supplied approved vocabulary")
    else:
        label = "normalized_name" if kind == "Keyword" else "name"
        validator = (lambda value: valid_text(value) and normalize_keyword(value) == value) if kind == "Keyword" else valid_text
        (required if isinstance(key, tuple) else optional)[label] = validator
        if kind == "PublicationSource":
            optional.update(source_type=valid_text, issn_l=valid_text, issns=distinct_texts)
    require(not (attrs.keys() - required.keys() - optional.keys() - {"kind", "evidence"}),
            f"{key!r}: unexpected attributes {attrs.keys() - required.keys() - optional.keys() - {'kind', 'evidence'}}")
    for field, validator in required.items():
        require(field in attrs and validator(attrs[field]), f"{key!r}: missing or invalid {field}")
    for field, validator in optional.items():
        if field in attrs:
            require(validator(attrs[field]), f"{key!r}: invalid {field}")


def direct_type(attrs: Record) -> str:
    return "ResearchPaper" if attrs.get("collection_role") == "collected_article" else attrs["kind"]


def validate_method_evidence(
    predicate: str, source: NodeId, method: NodeId, release: str,
    evidence: Record, approved_reviews: Mapping[str, Record],
) -> None:
    """Check an independently approved assessment and its exact claim scope."""
    review_id = evidence.get("review_id")
    require(valid_text(review_id) and approved_reviews.get(review_id) == evidence,
            f"{predicate}: assessment lacks independent approval")
    required = ("reviewer", "review_date", "rationale", "reference", "locator")
    require(
        evidence.get("kind") == "method_review" and all(valid_text(evidence.get(field)) for field in required)
        and evidence.get("status") == "accepted" and evidence.get("predicate") == predicate
        and evidence.get("subject") == encode_id(source) and evidence.get("method") == encode_id(method)
        and evidence.get("vocabulary_release") == release,
        f"{predicate}: assessment is incomplete or does not match the asserted fact",
    )
    if predicate == "DESCRIBES_METHOD":
        require(valid_text(evidence.get("scope")), "DESCRIBES_METHOD: mapping scope is required")
        return
    require(all(valid_text(evidence.get(field)) for field in
                ("source_type", "version", "access_date", "attribution", "passage_or_paraphrase")),
            f"{predicate}: missing versioned publication evidence")
    if predicate == "MENTIONS_METHOD":
        require(evidence.get("source_type") in ("title", "abstract", "publication_text"),
                "MENTIONS_METHOD: a reviewed textual passage is required")
    else:
        source_type = evidence["source_type"]
        require(source_type in ("abstract", "publication_text", "structured_method")
                and (source_type != "structured_method" or valid_text(evidence.get("field_semantics_reference")))
                and evidence.get("reports_own_performed_procedure") is True
                and evidence.get("contested") is False and valid_text(evidence.get("scope")),
                "USES_METHOD: requires uncontested evidence of the work's own performed procedure")


def validate_relationship(graph: nx.MultiDiGraph, source: NodeId, target: NodeId, predicate: str, attrs: Record) -> None:
    kinds = (direct_type(graph.nodes[source]), direct_type(graph.nodes[target]))
    require(isinstance(predicate, str) and kinds in SIGNATURES.get(predicate, set()),
            f"{predicate}: invalid endpoint types {kinds} for {source!r} -> {target!r}")
    optional = {"HAS_SOURCE": {"is_primary", "has_published_location"}, "DESCRIBES_METHOD": {"scope_note"}}
    require(not (attrs.keys() - {"evidence"} - optional.get(predicate, set())),
            f"{predicate} {source!r} -> {target!r}: unexpected relationship attributes")
    if predicate == "HAS_SOURCE":
        for flag in optional[predicate]:
            require(flag not in attrs or type(attrs[flag]) is bool, f"{source!r}: {flag} must be Boolean")
    if "scope_note" in attrs:
        require(valid_text(attrs["scope_note"]), f"{predicate}: invalid scope_note")
    if predicate == "PART_OF":
        require(isinstance(source, str) and isinstance(target, str), "PART_OF: both concepts need OpenAlex IDs")
    if predicate == "IS_A":
        require(CLASS_DEFINITIONS[source[1]][2] == target[1], f"Invalid subclass declaration {source!r} -> {target!r}")
    if predicate == "INSTANCE_OF":
        require(target == ("class", kinds[0]), f"{source!r}: invalid direct class membership {target!r}")
