"""Build, validate and persist the snapshot's direct, evidence-backed graph."""

import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from itertools import pairwise
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

import networkx as nx

from .graph_schema import (
    CLASS_DEFINITIONS,
    METHOD_PREDICATES,
    SCHEMA_PATH,
    SCHEMA_VERSION,
    SIGNATURES,
    GraphValidationError,
    NodeId,
    Record,
    decode_id,
    direct_type,
    encode_id,
    identifier_kind,
    require,
    valid_id,
    valid_text,
    validate_method_evidence,
    validate_node,
    validate_relationship,
)

FORMAT_VERSION = 1
CLEANED_PATH = "data/cleaned_papers.json"
PUBLISHED_GRAPH_NAME = "knowledge_graph.json"
BUILD_REPORT_NAME = "graph_build_report.json"
ENRICHED_GRAPH_NAME = "knowledge_graph_enriched.json"
ENRICHED_REPORT_NAME = "method_integration_report.json"
TAXONOMY_LEVELS = ("subfield", "field", "domain")
SOURCE_FLAGS = ("is_primary", "has_published_location")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_json(data: bytes, source: str) -> Any:
    """Read strict UTF-8 JSON and reject duplicate object members."""
    def object_pairs(pairs: list[tuple[str, Any]]) -> Record:
        result = {}
        for name, value in pairs:
            require(name not in result, f"Duplicate JSON property {name!r}")
            result[name] = value
        return result

    def invalid_constant(value: str) -> None:
        raise GraphValidationError(f"Invalid JSON constant {value}")

    def finite_float(value: str) -> float:
        number = float(value)
        require(math.isfinite(number), f"JSON number out of range: {value}")
        return number

    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=object_pairs, parse_constant=invalid_constant,
                          parse_float=finite_float)
    except (ValueError, RecursionError) as exc:
        raise GraphValidationError(f"{source}: {exc}") from exc


def as_object(value: Any, location: str) -> Record:
    require(isinstance(value, dict), f"{location}: expected a JSON object")
    return value


def entries(value: Any, location: str) -> list[Any]:
    require(isinstance(value, list), f"{location}: expected a JSON array")
    return value


def resolve_pointer(document: Any, pointer: str) -> Any:
    """Resolve an RFC 6901 JSON Pointer against a supplied document."""
    require(pointer == "" or pointer.startswith("/"), f"Invalid JSON Pointer {pointer!r}")
    value = document
    try:
        for raw in pointer.split("/")[1:]:
            require(not re.search(r"~(?![01])", raw), f"Invalid JSON Pointer escape in {pointer!r}")
            segment = raw.replace("~1", "/").replace("~0", "~")
            if isinstance(value, list):
                require(bool(re.fullmatch(r"0|[1-9][0-9]*", segment)), f"Invalid array index in {pointer!r}")
                value = value[int(segment)]
            else:
                value = value[segment]
    except (KeyError, IndexError, TypeError) as exc:
        raise GraphValidationError(f"Unresolvable evidence pointer {pointer!r}") from exc
    return value


def json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


def key_order(key: NodeId) -> tuple[bool, str]:
    return isinstance(key, tuple), json_text(key) if isinstance(key, tuple) else key


def present(attrs: Record) -> Record:
    return {key: value for key, value in attrs.items() if value is not None}


def authorship_id(paper: str, row: Record, index: int) -> NodeId:
    author_id = row.get("id")
    return ("authorship", paper, "row", index) if author_id is None else ("authorship", paper, "author", author_id)


def observed_id(row: Record, role: str, owner: NodeId, index: int) -> NodeId:
    identifier = row.get("id")
    return ("observation", role, owner, index) if identifier is None else identifier


def merge_node_fields(key: NodeId, fields: Record, ref: str, retained: Record,
                      origins: dict[str, str], conflicts: list[Record]) -> None:
    """Keep the first scalar observation and record the two witnesses for each conflict."""
    for field, value in fields.items():
        if field not in retained:
            retained[field] = value
            origins[field] = ref
        elif retained[field] != value:
            if field == "issns":
                retained[field] = list(dict.fromkeys(retained[field] + value))
            else:
                conflicts.append({
                    "kind": "metadata", "subject": encode_id(key), "field": field,
                    "retained_value": retained[field], "alternative_value": value,
                    "evidence": sorted({origins[field], ref}),
                })


class GraphBuilder:
    """Map cleaned rows, deduplicate facts and retain disputed observations."""

    def __init__(self, snapshot_sha256: str, source_path: str) -> None:
        self.graph = nx.MultiDiGraph(
            schema_version=SCHEMA_VERSION,
            snapshot={"path": source_path, "sha256": snapshot_sha256},
            evidence={},
            conflicts=[],
        )
        self.taxonomy: dict[NodeId, dict[NodeId, set[str]]] = defaultdict(lambda: defaultdict(set))
        self.node_origins: dict[NodeId, dict[str, str]] = {}

    def evidence(self, kind: str, location: str, work_id: str | None = None) -> str:
        ref = f"{kind}:{location}"
        record = {"kind": kind}
        if kind == "schema":
            record.update(version=SCHEMA_VERSION, path=SCHEMA_PATH, definition=location)
        else:
            record.update(pointer=location, work_id=work_id)
        self.graph.graph["evidence"][ref] = record
        return ref

    def node(self, key: NodeId, kind: str, evidence: str, **attrs: Any) -> None:
        fields = present(attrs)
        try:
            validate_node(key, {"kind": kind, **fields}, {})
        except GraphValidationError as exc:
            raise GraphValidationError(f"{evidence}: {exc}") from exc
        if key not in self.graph:
            self.graph.add_node(key, kind=kind, evidence=[evidence], **fields)
            self.node_origins[key] = dict.fromkeys(fields, evidence)
            return
        existing = self.graph.nodes[key]
        if evidence not in existing["evidence"]:
            merge_node_fields(key, fields, evidence, existing, self.node_origins[key], self.graph.graph["conflicts"])
            existing["evidence"].append(evidence)

    def edge(self, source: NodeId, target: NodeId, predicate: str, refs: list[str], **attrs: Any) -> None:
        if self.graph.has_edge(source, target, predicate):
            data = self.graph.edges[source, target, predicate]
            data["evidence"] = sorted(set(data["evidence"]) | set(refs))
            for flag in SOURCE_FLAGS:
                if flag in attrs:
                    data[flag] = data.get(flag, False) or attrs[flag]
        else:
            self.graph.add_edge(source, target, key=predicate, evidence=sorted(set(refs)), **attrs)

    def classes(self) -> None:
        for slug, (label, definition, _) in CLASS_DEFINITIONS.items():
            self.node(("class", slug), "KnowledgeClass", self.evidence("schema", slug),
                      label=label, definition=definition)
        for slug, (_, _, parent) in CLASS_DEFINITIONS.items():
            if parent:
                self.edge(("class", slug), ("class", parent), "IS_A",
                          [self.evidence("schema", f"{slug}/IS_A/{parent}")])

    def authors(self, article: Record, paper: str, base: str) -> None:
        for index, value in enumerate(entries(article.get("authors"), base + "/authors")):
            path = f"{base}/authors/{index}"
            row = as_object(value, path)
            key = authorship_id(paper, row, index)
            mapping = self.evidence("mapping", path, paper)
            ref = self.evidence("openalex", path, paper)
            self.node(key, "Authorship", mapping, row_index=index, observed_name=row.get("name"))
            self.edge(paper, key, "HAS_AUTHORSHIP", [mapping])
            if row.get("id") is not None:
                self.node(row["id"], "Author", ref, name=row.get("name"))
                self.edge(key, row["id"], "HAS_AUTHOR", [ref])
            for position, value in enumerate(entries(row.get("institutions"), path + "/institutions")):
                inst_path = f"{path}/institutions/{position}"
                institution = as_object(value, inst_path)
                target = observed_id(institution, "institution", key, position)
                ref = self.evidence("openalex", inst_path, paper)
                self.node(target, "Institution", ref, name=institution.get("name"))
                self.edge(key, target, "HAS_AFFILIATION", [ref])

    def topics(self, article: Record, paper: str, base: str) -> None:
        for index, value in enumerate(entries(article.get("topics"), base + "/topics")):
            path = f"{base}/topics/{index}"
            row = as_object(value, path)
            topic = observed_id(row, "topic", paper, index)
            ref = self.evidence("openalex", path, paper)
            self.node(topic, "ResearchTopic", ref, name=row.get("name"))
            self.edge(paper, topic, "HAS_TOPIC", [ref])
            child = row.get("id")
            for level in TAXONOMY_LEVELS:
                concept = as_object(row[level], f"{path}/{level}") if row.get(level) is not None else {}
                parent = concept.get("id")
                if parent is not None:
                    self.node(parent, level.capitalize(), self.evidence("openalex", f"{path}/{level}", paper),
                              name=concept.get("name"))
                    if child is not None:
                        self.taxonomy[child][parent].add(ref)
                child = parent

    def descriptors_and_sources(self, article: Record, paper: str, base: str) -> None:
        for index, value in enumerate(entries(article.get("keywords"), base + "/keywords")):
            path = f"{base}/keywords/{index}"
            row = as_object(value, path)
            target = observed_id(row, "keyword", paper, index)
            ref = self.evidence("openalex", path, paper)
            self.node(target, "Keyword", ref, normalized_name=row.get("name"))
            self.edge(paper, target, "HAS_KEYWORD", [ref])
        for index, value in enumerate(entries(article.get("publication_sources"), base + "/publication_sources")):
            path = f"{base}/publication_sources/{index}"
            row = as_object(value, path)
            target = observed_id(row, "source", paper, index)
            ref = self.evidence("openalex", path, paper)
            self.node(target, "PublicationSource", ref, name=row.get("name"), source_type=row.get("type"),
                      issn_l=row.get("issn_l"), issns=row.get("issns"))
            require(all(type(row.get(flag)) is bool for flag in SOURCE_FLAGS), f"{path}: source flags must be Boolean")
            self.edge(paper, target, "HAS_SOURCE", [ref], **{flag: row[flag] for flag in SOURCE_FLAGS})

    def complete(self) -> None:
        for child, parents in self.taxonomy.items():
            if len(parents) == 1:
                parent, refs = next(iter(parents.items()))
                self.edge(child, parent, "PART_OF", sorted(refs))
            else:
                self.graph.graph["conflicts"].append({
                    "kind": "taxonomy_parent", "subject": encode_id(child),
                    "candidates": [{"target": encode_id(parent), "evidence": sorted(parents[parent])}
                                   for parent in sorted(parents, key=key_order)],
                })
        for key, attrs in list(self.graph.nodes(data=True)):
            if attrs["kind"] == "KnowledgeClass":
                continue
            refs = attrs["evidence"]
            self.edge(key, ("class", direct_type(attrs)), "INSTANCE_OF", refs)
            if direct_type(attrs) == "ResearchPaper":
                primary = primary_candidates(self.graph, key)
                if len(primary) > 1:
                    self.graph.graph["conflicts"].append({
                        "kind": "primary_source", "subject": encode_id(key),
                        "candidates": [{"target": encode_id(target), "evidence": self.graph.edges[key, target, "HAS_SOURCE"]["evidence"]}
                                       for target in sorted(primary, key=key_order)],
                    })


def build_graph(papers: list[Any], snapshot_sha256: str, source_path: str = CLEANED_PATH) -> nx.MultiDiGraph:
    """Create the direct graph without promoting descriptor matches or citation paths."""
    require(isinstance(papers, list) and bool(papers), "Cleaned dataset must contain a nonempty array of articles")
    builder = GraphBuilder(snapshot_sha256, source_path)
    builder.classes()
    for index, value in enumerate(papers):
        path = f"/{index}"
        article = as_object(value, path)
        paper = article.get("id")
        require(valid_id(paper, "work"), f"{path}/id: invalid OpenAlex work ID {paper!r}")
        builder.node(paper, "Work", builder.evidence("openalex", path, paper), **article_attributes(article))
    for index, article in enumerate(papers):
        paper = article["id"]
        path = f"/{index}"
        builder.authors(article, paper, path)
        builder.topics(article, paper, path)
        builder.descriptors_and_sources(article, paper, path)
        for offset, target in enumerate(entries(article.get("referenced_work_ids"), path + "/referenced_work_ids")):
            ref_path = f"{path}/referenced_work_ids/{offset}"
            require(valid_id(target, "work"), f"{ref_path}: invalid cited Work ID {target!r}")
            ref = builder.evidence("openalex", ref_path, paper)
            if target not in builder.graph or builder.graph.nodes[target]["collection_role"] == "external_stub":
                builder.node(target, "Work", ref, collection_role="external_stub")
            builder.edge(paper, target, "CITES", [ref])
    builder.complete()
    validate_graph(builder.graph, papers=papers)
    return builder.graph


def primary_candidates(graph: nx.MultiDiGraph, paper: NodeId) -> set[NodeId]:
    return {target for _, target, key, attrs in graph.out_edges(paper, keys=True, data=True)
            if key == "HAS_SOURCE" and attrs.get("is_primary") is True}


def primary_source(graph: nx.MultiDiGraph, paper: NodeId) -> NodeId | None:
    """Return the one uncontested primary source, if present."""
    candidates = primary_candidates(graph, paper)
    return next(iter(candidates)) if len(candidates) == 1 else None


def article_attributes(row: Record) -> Record:
    return present({
        "collection_role": "collected_article", "title": row.get("title"), "document_type": row.get("type"),
        **{field: row.get(field) for field in ("publication_year", "doi", "cited_by_count")},
    })


def evidence_refs(attrs: Record, evidence: Record, location: str) -> list[str]:
    refs = attrs.get("evidence")
    require(isinstance(refs, list) and bool(refs) and all(isinstance(ref, str) and ref in evidence for ref in refs),
            f"{location}: missing or unknown evidence reference")
    require(len(set(refs)) == len(refs), f"{location}: duplicate evidence reference")
    return refs


def verify_snapshot_coverage(graph: nx.MultiDiGraph, papers: list[Any], evidence: Record) -> None:
    """Require all observations from the cleaned input, including duplicate witnesses."""
    require(isinstance(papers, list) and bool(papers), "Cleaned dataset must contain a nonempty array of articles")
    node_refs: dict[NodeId, set[str]] = defaultdict(set)
    fact_refs: dict[tuple[NodeId, NodeId, str], set[str]] = defaultdict(set)
    parents: dict[NodeId, dict[NodeId, set[str]]] = defaultdict(lambda: defaultdict(set))
    scoped_rows: dict[NodeId, str] = {}
    registry = set()

    def node(key: NodeId, kind: str, path: str, provenance: str = "openalex") -> str:
        require(identifier_kind(key) == kind, f"{path}: invalid {kind} ID {key!r}")
        if isinstance(key, tuple) and (key[0] == "observation" or key[0] == "authorship" and key[2] == "row"):
            root = path.split("/")[1]
            require(scoped_rows.setdefault(key, root) == root,
                    f"{path}: unresolved key {key!r} is reused by duplicate paper rows")
        ref = f"{provenance}:{path}"
        registry.add(ref)
        node_refs[key].add(ref)
        return ref

    collected = set()
    for index, value in enumerate(papers):
        path = f"/{index}"
        paper = as_object(value, path).get("id")
        node(paper, "Work", path)
        collected.add(paper)

    for index, article in enumerate(papers):
        work = article["id"]
        base = f"/{index}"
        for ai, value in enumerate(entries(article.get("authors"), base + "/authors")):
            path = f"{base}/authors/{ai}"
            row = as_object(value, path)
            auth = authorship_id(work, row, ai)
            fact_refs[work, auth, "HAS_AUTHORSHIP"].add(node(auth, "Authorship", path, "mapping"))
            registry.add(f"openalex:{path}")
            if row.get("id") is not None:
                author = row["id"]
                fact_refs[auth, author, "HAS_AUTHOR"].add(node(author, "Author", path))
            for ii, value in enumerate(entries(row.get("institutions"), path + "/institutions")):
                inst_path = f"{path}/institutions/{ii}"
                inst = observed_id(as_object(value, inst_path), "institution", auth, ii)
                fact_refs[auth, inst, "HAS_AFFILIATION"].add(node(inst, "Institution", inst_path))
        for array, role, kind, predicate in (
            ("topics", "topic", "ResearchTopic", "HAS_TOPIC"),
            ("keywords", "keyword", "Keyword", "HAS_KEYWORD"),
            ("publication_sources", "source", "PublicationSource", "HAS_SOURCE"),
        ):
            for ri, value in enumerate(entries(article.get(array), f"{base}/{array}")):
                path = f"{base}/{array}/{ri}"
                row = as_object(value, path)
                target = observed_id(row, role, work, ri)
                ref = node(target, kind, path)
                fact_refs[work, target, predicate].add(ref)
                if role == "source":
                    require(all(type(row.get(flag)) is bool for flag in SOURCE_FLAGS),
                            f"{path}: source flags must be Boolean")
                if role == "topic":
                    chain = [row.get("id")]
                    for level in TAXONOMY_LEVELS:
                        level_path = f"{path}/{level}"
                        value = row.get(level)
                        parent = as_object(value, level_path).get("id") if value is not None else None
                        if parent is not None:
                            node(parent, level.capitalize(), level_path)
                        chain.append(parent)
                    for child, parent in pairwise(chain):
                        if child is not None and parent is not None:
                            parents[child][parent].add(ref)
        for ri, target in enumerate(entries(article.get("referenced_work_ids"), base + "/referenced_work_ids")):
            path = f"{base}/referenced_work_ids/{ri}"
            require(valid_id(target, "work"), f"{path}: invalid cited Work ID {target!r}")
            ref = f"openalex:{path}"
            registry.add(ref)
            if target not in collected:
                node(target, "Work", path)
            fact_refs[work, target, "CITES"].add(ref)

    disputed = {}
    for child, candidates in parents.items():
        if len(candidates) == 1:
            parent, refs = next(iter(candidates.items()))
            fact_refs[child, parent, "PART_OF"] = refs
        else:
            disputed[child] = candidates

    for key, refs in node_refs.items():
        require(key in graph, f"Missing observed node {key!r}")
        require(refs == set(evidence_refs(graph.nodes[key], evidence, f"node {key!r}")),
                f"{key!r}: node evidence does not cover all snapshot observations")
    for (source, target, predicate), refs in fact_refs.items():
        location = f"{predicate} {source!r} -> {target!r}"
        require(graph.has_edge(source, target, predicate), f"Missing observed relationship {location}")
        require(refs == set(evidence_refs(graph.edges[source, target, predicate], evidence, location)),
                f"{location}: relationship evidence does not support the fact or omits snapshot observations")

    observed_keys = {key for key, attrs in graph.nodes(data=True)
                     if attrs.get("kind") not in ("KnowledgeClass", "ResearchMethod")}
    observed_facts = {fact for fact in graph.edges(keys=True) if fact[2] not in METHOD_PREDICATES | {"IS_A", "INSTANCE_OF"}}
    require(observed_keys == node_refs.keys(), "Graph contains nodes absent from the snapshot")
    require(observed_facts == fact_refs.keys(), "Graph contains extra observed relationships")
    observed_registry = {ref for ref in evidence if ref.startswith(("openalex:", "mapping:"))}
    require(observed_registry == registry, "Graph evidence registry does not match the observed snapshot pointers")
    conflicts = {}
    for value in entries(graph.graph.get("conflicts"), "conflicts"):
        row = as_object(value, "conflict")
        if row.get("kind") == "taxonomy_parent":
            subject = decode_id(row.get("subject"))
            conflicts[subject] = {}
            for value in entries(row.get("candidates"), "conflict candidates"):
                candidate = as_object(value, "conflict candidate")
                target = decode_id(candidate.get("target"))
                conflicts[subject][target] = set(evidence_refs(candidate, evidence, "taxonomy candidate"))
    require(conflicts == disputed, "Taxonomy conflict candidates do not cover the cleaned observations")


def validate_evidence(evidence: Record, papers: list[Any] | None) -> dict[str, Any]:
    """Verify evidence record shapes and resolve input pointers if the snapshot is supplied."""
    resolved = {}
    for ref, raw in evidence.items():
        record = as_object(raw, f"evidence {ref}")
        kind = record.get("kind")
        if kind == "schema":
            require(record.get("version") == SCHEMA_VERSION and record.get("path") == SCHEMA_PATH
                    and valid_text(record.get("definition")) and ref == f"schema:{record['definition']}",
                    f"{ref}: invalid schema provenance")
        elif kind in ("openalex", "mapping"):
            pointer = record.get("pointer")
            require(isinstance(pointer, str) and bool(re.fullmatch(r"/(?:0|[1-9][0-9]*)(?:/[^/]+)*", pointer))
                    and ref == f"{kind}:{pointer}" and valid_id(record.get("work_id"), "work"),
                    f"{ref}: invalid snapshot provenance")
            if papers is not None:
                paper = resolve_pointer(papers, "/" + pointer.split("/")[1])
                require(isinstance(paper, dict) and paper.get("id") == record["work_id"],
                        f"{ref}: evidence refers to a different owning work")
                resolved[ref] = resolve_pointer(papers, pointer)
        else:
            require(kind == "method_review", f"{ref}: unknown evidence kind {kind!r}")
    return resolved


def observed_fact(source: NodeId, target: NodeId, predicate: str,
                  record: Record, value: Any, papers: list[Any]) -> bool:
    """Confirm an observed edge against the exact source row and identifier scope."""
    paper = record["work_id"]
    path = record["pointer"]
    if predicate == "CITES":
        return source == paper and target == value and bool(re.fullmatch(r"/\d+/referenced_work_ids/\d+", path))
    if not isinstance(value, dict):
        return False
    root = path.split("/")[1]
    fields = path.split("/")[2:]
    if predicate in ("HAS_AUTHORSHIP", "HAS_AUTHOR"):
        if len(fields) != 2 or fields[0] != "authors" or not fields[1].isascii() or not fields[1].isdigit():
            return False
        key = authorship_id(paper, value, int(fields[1]))
        return (source, target) == ((paper, key) if predicate == "HAS_AUTHORSHIP" else (key, value.get("id")))
    if predicate == "HAS_AFFILIATION":
        if not re.fullmatch(r"/\d+/authors/\d+/institutions/\d+", path):
            return False
        row = resolve_pointer(papers, f"/{root}/authors/{fields[1]}")
        key = authorship_id(paper, row, int(fields[1]))
        return source == key and target == observed_id(value, "institution", key, int(fields[3]))
    if predicate == "PART_OF":
        if not re.fullmatch(r"/\d+/topics/\d+", path):
            return False
        levels = [value.get("id")] + [(value.get(level) or {}).get("id") for level in TAXONOMY_LEVELS]
        return (source, target) in pairwise(levels)
    arrays = {"HAS_TOPIC": ("topics", "topic"), "HAS_KEYWORD": ("keywords", "keyword"),
              "HAS_SOURCE": ("publication_sources", "source")}
    array, role = arrays[predicate]
    return source == paper and bool(re.fullmatch(rf"/\d+/{array}/\d+", path)) and target == observed_id(
        value, role, paper, int(fields[1]),
    )


def node_observation(key: NodeId, attrs: Record, record: Record, value: Any,
                     papers: list[Any]) -> Record:
    """Validate that the node is identified by this observation and extract its fields."""
    kind = attrs["kind"]
    path = record["pointer"]
    paper = record["work_id"]
    parts = path.split("/")
    message = f"{key!r}: node provenance does not match {path}"
    if attrs.get("collection_role") == "external_stub":
        require(isinstance(value, str) and value == key and bool(re.fullmatch(r"/\d+/referenced_work_ids/\d+", path)),
                message)
        return {"collection_role": "external_stub"}
    row = as_object(value, path)
    if kind == "Work":
        require(key == paper and len(parts) == 2, message)
        return article_attributes(row)
    if kind in ("Author", "Authorship"):
        require(bool(re.fullmatch(r"/\d+/authors/\d+", path)), message)
        index = int(parts[3])
        require(key == (authorship_id(paper, row, index) if kind == "Authorship" else row.get("id")), message)
        return present({"row_index": index, "observed_name": row.get("name")} if kind == "Authorship"
                       else {"name": row.get("name")})
    if kind == "Institution":
        require(bool(re.fullmatch(r"/\d+/authors/\d+/institutions/\d+", path)), message)
        author = as_object(resolve_pointer(papers, "/".join(parts[:4])), path)
        owner = authorship_id(paper, author, int(parts[3]))
        require(key == observed_id(row, "institution", owner, int(parts[5])), message)
    elif kind in ("Subfield", "Field", "Domain"):
        require(bool(re.fullmatch(rf"/\d+/topics/\d+/{kind.lower()}", path)) and key == row.get("id"), message)
    else:
        array, role = {"ResearchTopic": ("topics", "topic"), "Keyword": ("keywords", "keyword"),
                       "PublicationSource": ("publication_sources", "source")}[kind]
        require(bool(re.fullmatch(rf"/\d+/{array}/\d+", path))
                and key == observed_id(row, role, paper, int(parts[3])), message)
    if kind == "Keyword":
        return present({"normalized_name": row.get("name")})
    if kind == "PublicationSource":
        return present({"name": row.get("name"), "source_type": row.get("type"),
                        "issn_l": row.get("issn_l"), "issns": row.get("issns")})
    return present({"name": row.get("name")})


def verify_node_values(key: NodeId, attrs: Record, refs: list[str], evidence: Record,
                       resolved: Record, papers: list[Any], conflicts: list[Record]) -> None:
    def input_order(ref: str) -> tuple:
        return tuple((0, int(part)) if part.isascii() and part.isdigit() else (1, part)
                     for part in evidence[ref]["pointer"].split("/"))

    expected = {}
    origins = {}
    for ref in sorted(refs, key=input_order):
        fields = node_observation(key, attrs, evidence[ref], resolved[ref], papers)
        validate_node(key, {"kind": attrs["kind"], **fields}, {})
        merge_node_fields(key, fields, ref, expected, origins, conflicts)
    require({field: value for field, value in attrs.items() if field not in ("kind", "evidence")} == expected,
            f"{key!r}: node attributes do not match the cited observations")


def validate_graph(
    graph: nx.MultiDiGraph, *, papers: list[Any] | None = None,
    approved_methods: Mapping[Any, Record] | None = None,
    approved_reviews: Mapping[str, Record] | None = None,
) -> None:
    """Validate direct facts, global constraints and optional snapshot evidence."""
    require(isinstance(graph, nx.MultiDiGraph), "Expected an authoritative NetworkX MultiDiGraph")
    require(graph.graph.get("schema_version") == SCHEMA_VERSION, "Unsupported graph schema version")
    snapshot = as_object(graph.graph.get("snapshot"), "snapshot")
    require(valid_text(snapshot.get("path")) and isinstance(snapshot.get("sha256"), str)
            and bool(re.fullmatch(r"[a-f0-9]{64}", snapshot["sha256"])), "Invalid snapshot path or SHA-256")
    evidence = as_object(graph.graph.get("evidence"), "evidence")
    if papers is not None:
        verify_snapshot_coverage(graph, papers, evidence)
    resolved = validate_evidence(evidence, papers)
    methods = approved_methods or {}
    reviews = approved_reviews or {}
    subclass = nx.DiGraph()
    metadata_conflicts = []
    for key, attrs in graph.nodes(data=True):
        validate_node(key, attrs, methods)
        refs = evidence_refs(attrs, evidence, f"node {key!r}")
        kind = attrs["kind"]
        if kind == "KnowledgeClass":
            subclass.add_node(key)
            require(refs == [f"schema:{key[1]}"], f"{key!r}: invalid class provenance")
        elif kind == "ResearchMethod":
            require(all(evidence[ref].get("kind") == "method_review" and
                        evidence[ref].get("predicate") == "vocabulary_entry" and
                        evidence[ref].get("method") == encode_id(key) and
                        evidence[ref].get("vocabulary_release") == attrs["vocabulary_release"] and
                        valid_text(evidence[ref].get("review_id")) and
                        reviews.get(evidence[ref]["review_id"]) == evidence[ref] for ref in refs),
                    f"{key!r}: missing approved vocabulary entry provenance")
        else:
            expected = "mapping" if kind == "Authorship" else "openalex"
            require(all(evidence[ref]["kind"] == expected for ref in refs), f"{key!r}: invalid node provenance")
            if papers is not None:
                verify_node_values(key, attrs, refs, evidence, resolved, papers, metadata_conflicts)
    require(set(subclass) == {("class", name) for name in CLASS_DEFINITIONS}, "Incomplete class catalogue")
    subclass.add_edges_from((u, v) for u, v, pred in graph.edges(keys=True) if pred == "IS_A")
    require(nx.is_directed_acyclic_graph(subclass), "Class hierarchy contains a cycle")
    for source, target, predicate, attrs in graph.edges(data=True, keys=True):
        validate_relationship(graph, source, target, predicate, attrs)
        refs = evidence_refs(attrs, evidence, f"{predicate} {source!r} -> {target!r}")
        if predicate == "IS_A":
            require(refs == [f"schema:{source[1]}/IS_A/{target[1]}"], "IS_A: invalid schema declaration provenance")
        elif predicate == "INSTANCE_OF":
            require(set(refs) == set(graph.nodes[source]["evidence"]), f"{source!r}: invalid direct class evidence")
        elif predicate in METHOD_PREDICATES:
            method = graph.nodes[target]
            require(method["status"] == "active", f"{predicate}: target is not an active method")
            for ref in refs:
                validate_method_evidence(predicate, source, target, method["vocabulary_release"], evidence[ref], reviews)
        else:
            kind = "mapping" if predicate == "HAS_AUTHORSHIP" else "openalex"
            require(all(evidence[ref]["kind"] == kind for ref in refs), f"{predicate}: invalid provenance kind")
            if papers is not None:
                require(all(observed_fact(source, target, predicate, evidence[ref], resolved[ref], papers)
                            for ref in refs), f"{predicate} {source!r} -> {target!r}: evidence does not support the fact")
                if predicate == "HAS_SOURCE":
                    require(all(attrs.get(flag) is any(row[flag] for row in (resolved[ref] for ref in refs))
                                for flag in SOURCE_FLAGS), f"{source!r}: source flags do not match the observed rows")
    expected_classes = {(("class", name), ("class", parent)) for name, (_, _, parent) in CLASS_DEFINITIONS.items() if parent}
    require(set(subclass.edges) == expected_classes, "Missing approved subclass declaration")

    taxonomy_conflicts, source_conflicts = validate_conflicts(
        graph, evidence, resolved, papers, metadata_conflicts,
    )
    for key, attrs in graph.nodes(data=True):
        outgoing = defaultdict(set)
        for _, target, predicate in graph.out_edges(key, keys=True):
            outgoing[predicate].add(target)
        kind = attrs["kind"]
        if kind != "KnowledgeClass":
            require(len(outgoing["INSTANCE_OF"]) == 1, f"{key!r}: requires exactly one mapped direct class")
        if kind == "Authorship":
            owners = {owner for owner, _, p in graph.in_edges(key, keys=True) if p == "HAS_AUTHORSHIP"}
            require(owners == {key[1]}, f"{key!r}: requires its owning paper as the only HAS_AUTHORSHIP source")
            expected = {key[3]} if key[2] == "author" else set()
            require(outgoing["HAS_AUTHOR"] == expected, f"{key!r}: HAS_AUTHOR does not match identifier")
        if isinstance(key, tuple) and key[0] == "observation":
            predicate = {"source": "HAS_SOURCE", "topic": "HAS_TOPIC", "keyword": "HAS_KEYWORD",
                         "institution": "HAS_AFFILIATION"}[key[1]]
            owners = {owner for owner, _, edge in graph.in_edges(key, keys=True) if edge == predicate}
            require(owners == {key[2]}, f"{key!r}: local observation must have only its scoped owner")
        if attrs.get("collection_role") == "external_stub":
            require(any(p == "CITES" for _, _, p in graph.in_edges(key, keys=True)), f"{key}: external work requires a citation")
        require(len(outgoing["PART_OF"]) <= 1 and not (key in taxonomy_conflicts and outgoing["PART_OF"]),
                f"{key!r}: multiple or disputed active taxonomy parents")
        primary = primary_candidates(graph, key) if direct_type(attrs) == "ResearchPaper" else set()
        require((len(primary) > 1) == (key in source_conflicts), f"{key!r}: disputed primary source is not properly recorded")


def validate_conflicts(graph: nx.MultiDiGraph, evidence: Record, resolved: dict[str, Any],
                       papers: list[Any] | None, expected_metadata: list[Record]) -> tuple[set[NodeId], set[NodeId]]:
    taxonomy, sources = set(), set()
    observed_metadata = []
    for value in entries(graph.graph.get("conflicts"), "conflicts"):
        conflict = as_object(value, "conflict")
        kind = conflict.get("kind")
        subject = decode_id(conflict.get("subject"))
        require(subject in graph, f"Unknown conflict subject {subject!r}")
        if kind == "metadata":
            refs = evidence_refs(conflict, evidence, "metadata conflict")
            field = conflict.get("field")
            node = graph.nodes[subject]
            require(valid_text(field) and field not in {"kind", "evidence", "issns"} and field in node
                    and "retained_value" in conflict and "alternative_value" in conflict
                    and conflict["retained_value"] == node[field] and conflict["alternative_value"] != node[field]
                    and len(refs) == 2 and set(refs) <= set(node["evidence"]),
                    f"Invalid metadata conflict for {subject!r}, field {field!r}")
            observed_metadata.append({**conflict, "evidence": sorted(refs)})
            continue
        require(kind in ("taxonomy_parent", "primary_source"), f"Unknown conflict type {kind!r}")
        candidates = set()
        for value in entries(conflict.get("candidates"), "conflict candidates"):
            candidate = as_object(value, "conflict candidate")
            target = decode_id(candidate.get("target"))
            require(target in graph and target not in candidates, f"Invalid conflict target {target!r}")
            candidates.add(target)
            refs = evidence_refs(candidate, evidence, "conflict candidate")
            predicate = "PART_OF" if kind == "taxonomy_parent" else "HAS_SOURCE"
            validate_relationship(graph, subject, target, predicate, {})
            require(all(evidence[ref]["kind"] == "openalex" for ref in refs), "Invalid conflict evidence kind")
            if papers is not None:
                require(all(observed_fact(subject, target, predicate, evidence[ref], resolved[ref], papers)
                            for ref in refs), f"{subject!r}: conflict evidence does not support {target!r}")
        require(len(candidates) >= 2, f"{subject!r}: conflict requires distinct alternatives")
        group = taxonomy if kind == "taxonomy_parent" else sources
        require(subject not in group, f"{subject!r}: duplicate conflict")
        group.add(subject)
        if kind == "primary_source":
            require(candidates == primary_candidates(graph, subject), f"{subject!r}: primary conflict candidates do not match flags")
            for candidate in conflict["candidates"]:
                source = decode_id(candidate["target"])
                require(set(candidate["evidence"]) == set(graph.edges[subject, source, "HAS_SOURCE"]["evidence"]),
                        f"{subject!r}: primary conflict evidence does not match the source observation")
    if papers is not None:
        require(Counter(map(json_text, observed_metadata)) == Counter(map(json_text, expected_metadata)),
                "Metadata conflict records do not match the snapshot values, fields and evidence")
    return taxonomy, sources


def graph_json(graph: nx.MultiDiGraph) -> bytes:
    """Encode the versioned format as deterministic UTF-8 JSON.

    The envelope contains format_version, metadata, nodes and edges. Metadata
    contains the snapshot path and digest, an evidence registry and conflicts.
    Each node stores a typed ID and attributes. Each edge stores endpoint IDs,
    its predicate (the NetworkX key), and attributes. Local IDs use JSON arrays.
    """
    def attributes(attrs: Record) -> Record:
        return {**attrs, "evidence": sorted(attrs["evidence"])}

    nodes = [{"id": encode_id(key), "attributes": attributes(graph.nodes[key])}
             for key in sorted(graph, key=key_order)]
    edges = [
        {"source": encode_id(source), "target": encode_id(target), "predicate": predicate,
         "attributes": attributes(attrs)}
        for source, target, predicate, attrs in sorted(
            graph.edges(keys=True, data=True), key=lambda row: (key_order(row[0]), row[2], key_order(row[1]))
        )
    ]
    return (json_text({"format_version": FORMAT_VERSION, "metadata": graph.graph, "nodes": nodes, "edges": edges})
            + "\n").encode("utf-8")


@contextmanager
def stage_output(path: Path, data: bytes) -> Iterator[Path]:
    """Stage bytes in the destination directory so the file inherits its permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
        yield temporary
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def atomic_write(path: Path, data: bytes) -> None:
    """Replace an output only after its complete bytes have been written."""
    with stage_output(path, data) as temporary:
        temporary.replace(path)


def save_graph(
    path: Path, graph: nx.MultiDiGraph, *, approved_methods: Mapping[Any, Record] | None = None,
    approved_reviews: Mapping[str, Record] | None = None,
) -> int:
    """Validate and save an authoritative graph. Return the byte size."""
    validate_graph(graph, approved_methods=approved_methods, approved_reviews=approved_reviews)
    data = graph_json(graph)
    atomic_write(path, data)
    return len(data)


def verify_graph_report(data: bytes, report: Record) -> None:
    """Check the build report's commit status, digest and byte count."""
    execution = as_object(report.get("execution"), "graph build report execution")
    validation = as_object(report.get("validation"), "graph build report validation")
    require(validation.get("status") == "passed", "Graph build report does not record a successful build")
    require(execution.get("graph_sha256") == sha256_bytes(data),
            "Graph SHA-256 does not match the build report")
    require(type(execution.get("graph_bytes")) is int and execution["graph_bytes"] == len(data),
            "Graph byte count does not match the build report")


def load_graph(
    path: Path, *, snapshot_path: Path | None = None, report_path: Path | None = None,
    approved_methods: Mapping[Any, Record] | None = None,
    approved_reviews: Mapping[str, Record] | None = None,
    authority_sha256: Mapping[str, str] | None = None,
) -> nx.MultiDiGraph:
    """Load strict JSON. The canonical output requires a matching build report."""
    if report_path is None and path.name == PUBLISHED_GRAPH_NAME:
        report_path = path.with_name(BUILD_REPORT_NAME)
    enriched = path.name == ENRICHED_GRAPH_NAME
    if enriched and report_path is None:
        report_path = path.with_name(ENRICHED_REPORT_NAME)
    report = None
    if report_path is not None:
        require(report_path.is_file(), f"Graph build report is missing at {report_path}. Publication may be incomplete.")
        report = as_object(parse_json(report_path.read_bytes(), str(report_path)), "graph build report")
        if enriched:
            require(bool(authority_sha256) and report.get("authority_sha256") == dict(authority_sha256),
                    "Enriched graph authority inputs are missing or have changed; rerun method integration")
    data = path.read_bytes()
    if report is not None:
        verify_graph_report(data, report)
    payload = as_object(parse_json(data, str(path)), "graph")
    require(set(payload) == {"format_version", "metadata", "nodes", "edges"}
            and type(payload["format_version"]) is int and payload["format_version"] == FORMAT_VERSION,
            "Unsupported graph file envelope or version")
    graph = nx.MultiDiGraph()
    graph.graph.update(as_object(payload["metadata"], "metadata"))
    for index, value in enumerate(entries(payload["nodes"], "nodes")):
        row = as_object(value, f"nodes[{index}]")
        require(set(row) == {"id", "attributes"}, f"nodes[{index}]: invalid record")
        key = decode_id(row["id"])
        require(key not in graph, f"Duplicate node {key!r}")
        graph.add_node(key)
        graph.nodes[key].update(as_object(row["attributes"], f"node {key!r}"))
    for index, value in enumerate(entries(payload["edges"], "edges")):
        row = as_object(value, f"edges[{index}]")
        require(set(row) == {"source", "target", "predicate", "attributes"}, f"edges[{index}]: invalid record")
        source, target = decode_id(row["source"]), decode_id(row["target"])
        predicate = row["predicate"]
        require(isinstance(predicate, str) and predicate in SIGNATURES, f"edges[{index}]: unknown predicate")
        require(source in graph and target in graph, f"edges[{index}]: missing endpoint node")
        require(not graph.has_edge(source, target, predicate), f"Duplicate logical fact {source!r} {predicate} {target!r}")
        graph.add_edge(source, target, key=predicate)
        graph.edges[source, target, predicate].update(as_object(row["attributes"], f"edges[{index}].attributes"))
    papers = None
    if snapshot_path is not None:
        data = snapshot_path.read_bytes()
        snapshot = as_object(graph.graph.get("snapshot"), "snapshot")
        require(sha256_bytes(data) == snapshot.get("sha256"), "Snapshot SHA-256 does not match graph provenance")
        papers = entries(parse_json(data, str(snapshot_path)), str(snapshot_path))
    validate_graph(graph, papers=papers, approved_methods=approved_methods, approved_reviews=approved_reviews)
    if report is not None:
        require(report.get("nodes") == graph.number_of_nodes() and report.get("edges") == graph.number_of_edges(),
                "Graph node or edge count does not match the build report")
    return graph


def graph_statistics(graph: nx.MultiDiGraph) -> Record:
    """Report the graph actually constructed, including zero-valued schema kinds."""
    kinds = Counter({kind: 0 for kind in (*CLASS_DEFINITIONS, "KnowledgeClass")
                     if kind not in ("ResearchPaper", "TaxonomyConcept", "Entity")})
    kinds.update(attrs["kind"] for _, attrs in graph.nodes(data=True))
    predicates = Counter(dict.fromkeys(SIGNATURES, 0))
    predicates.update(predicate for _, _, predicate in graph.edges(keys=True))
    roles = Counter(attrs["collection_role"] for _, attrs in graph.nodes(data=True) if attrs["kind"] == "Work")
    collected = [key for key, attrs in graph.nodes(data=True) if attrs.get("collection_role") == "collected_article"]
    authorships = [key for key, attrs in graph.nodes(data=True) if attrs["kind"] == "Authorship"]
    observations = Counter(key[1] for key in graph if isinstance(key, tuple) and key[0] == "observation")
    targets = Counter(graph.nodes[target]["collection_role"] for _, target, pred in graph.edges(keys=True) if pred == "CITES")
    return {
        "nodes": graph.number_of_nodes(), "edges": graph.number_of_edges(),
        "nodes_by_kind": dict(kinds), "edges_by_predicate": dict(predicates),
        "work_roles": {role: roles[role] for role in ("collected_article", "external_stub")},
        "citations": {"internal": targets["collected_article"], "external": targets["external_stub"]},
        "unresolved_authorships": sum(key[2] == "row" for key in authorships),
        "scoped_observations": {role: observations[role] for role in ("institution", "topic", "keyword", "source")},
        "evidence_records": len(graph.graph["evidence"]),
        "missing_information": {
            "papers_without_doi": sum("doi" not in graph.nodes[key] for key in collected),
            "papers_without_sources": sum(not has_outgoing(graph, key, "HAS_SOURCE") for key in collected),
            "papers_without_primary_source": sum(not primary_candidates(graph, key) for key in collected),
            "papers_without_references": sum(not has_outgoing(graph, key, "CITES") for key in collected),
            "authorships_without_institutions": sum(not has_outgoing(graph, key, "HAS_AFFILIATION") for key in authorships),
            "papers_without_institutions": sum(
                not any(has_outgoing(graph, authorship, "HAS_AFFILIATION")
                        for _, authorship, predicate in graph.out_edges(key, keys=True) if predicate == "HAS_AUTHORSHIP")
                for key in collected
            ),
            "papers_without_accepted_method_usage": sum(not has_outgoing(graph, key, "USES_METHOD") for key in collected),
        },
        "conflicts": graph.graph["conflicts"],
    }


def has_outgoing(graph: nx.MultiDiGraph, key: NodeId, predicate: str) -> bool:
    return any(actual == predicate for _, _, actual in graph.out_edges(key, keys=True))
