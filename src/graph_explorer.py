"""Bounded visualization views over the validated enriched graph."""

import copy
import unicodedata
from collections import Counter, defaultdict, deque
from collections.abc import Iterable
from pathlib import Path
from time import perf_counter_ns

import networkx as nx

from .graph_schema import (
    CLASS_DEFINITIONS,
    SIGNATURES,
    NodeId,
    Record,
    decode_id,
    direct_type,
    encode_id,
)
from .knowledge_graph import json_text, key_order
from .method_evidence import EXTERNAL_REGISTRY_PATH, RAW_PATH, VOCABULARY_PATH
from .method_integration import (
    BASELINE_PATH,
    CLEANED_PATH,
    ENRICHED_PATH,
    ENRICHED_REPORT,
    load_current_integration,
)
from .query_engine import QUERIES, EntityNotFoundError, QueryEngine, QueryInputError
from .run_queries import DEMONSTRATIONS

DEFAULT_PAPER = "https://openalex.org/W2606916050"
DEFAULT_PREDICATES = (
    "HAS_AUTHORSHIP", "HAS_AUTHOR", "HAS_AFFILIATION", "HAS_TOPIC", "HAS_SOURCE", "USES_METHOD", "MENTIONS_METHOD",
)
KINDS = tuple(kind for kind in CLASS_DEFINITIONS if kind not in ("Entity", "TaxonomyConcept")) + ("KnowledgeClass",)
MAX_DEPTH = 3
MAX_NODES = 90
MAX_EDGES = 160
MAX_SCAN = 3_500
MAX_EXPANSIONS = 12
CONNECTION_PREVIEW = 4
CONNECTION_PAGE = 24
type EdgeKey = tuple[NodeId, NodeId, str]


class StaleAuthorityError(RuntimeError):
    """The Explorer's verified snapshot or review authority has changed."""


def _normalized(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _node_id(key: NodeId) -> str:
    return json_text(encode_id(key)) if isinstance(key, tuple) else key


def _edge_id(key: EdgeKey) -> str:
    source, target, predicate = key
    return json_text([encode_id(source), predicate, encode_id(target)])


def _limited(value: object, high: int, name: str) -> int:
    if type(value) is not int or not 1 <= value <= high:
        raise QueryInputError(f"{name} must be an integer from 1 to {high}")
    return value


def _subset(value: object, catalogue: Iterable[str], name: str) -> set[str]:
    allowed = set(catalogue)
    if value is None:
        return allowed
    if not isinstance(value, list) or any(not isinstance(item, str) or item not in allowed for item in value):
        raise QueryInputError(f"Invalid {name} filter")
    return set(value)


def _signature(paths: tuple[Path, ...]) -> tuple[tuple[int, int, int], ...]:
    return tuple((status.st_mtime_ns, status.st_size, status.st_ino) for status in (path.stat() for path in paths))


class GraphExplorer:
    """Read-only visualization adapter. Its graph and query authority share one snapshot."""

    def __init__(self, graph: nx.MultiDiGraph, engine: QueryEngine, *, authority: tuple[Path, ...] = (),
                 raw_path: Path | None = None) -> None:
        self.graph = graph
        self.engine = engine
        self.raw_path = raw_path
        self._authority = authority
        self._signature = _signature(authority)
        order = {predicate: index for index, predicate in enumerate(dict.fromkeys((*DEFAULT_PREDICATES, *SIGNATURES)))}
        outgoing, incoming = defaultdict(list), defaultdict(list)
        self._nodes = {}
        self._search = []
        for key, attrs in graph.nodes(data=True):
            label = next((attrs[field] for field in (
                "title", "preferred_label", "name", "normalized_name", "label", "observed_name",
            ) if field in attrs), None)
            catalog = {
                "id": _node_id(key), "key": encode_id(key), "kind": direct_type(attrs), "label": label,
                "role": attrs.get("collection_role"), "evidence_count": len(attrs["evidence"]),
            }
            self._nodes[key] = catalog
            identifiers = (catalog["id"], key.rsplit("/", 1)[-1]) if isinstance(key, str) else (catalog["id"],)
            if isinstance(key, tuple) and key[0] == "method":
                identifiers = (*identifiers, key[1])
            self._search.append((key, _normalized(label or ""),
                                 tuple(_normalized(alias) for alias in attrs.get("aliases", ())),
                                 tuple(_normalized(identifier) for identifier in identifiers)))
        for source, target, predicate in graph.edges(keys=True):
            edge = (source, target, predicate)
            outgoing[source].append(edge)
            incoming[target].append(edge)
        self._out = {key: tuple(sorted(edges, key=lambda edge: (order[edge[2]], key_order(edge[1]))))
                     for key, edges in outgoing.items()}
        self._in = {key: tuple(sorted(edges, key=lambda edge: (order[edge[2]], key_order(edge[0]))))
                    for key, edges in incoming.items()}
        self._counts = Counter(node["kind"] for node in self._nodes.values())
        self._predicate_counts = Counter(predicate for _, _, predicate in graph.edges(keys=True))
        self._usage_count = sum(any(edge[2] == "USES_METHOD" for edge in edges) for edges in self._out.values())
        self._connections = defaultdict(list)
        for direction, index in (("out", self._out), ("in", self._in)):
            for key, adjacent in index.items():
                for edge in adjacent:
                    self._connections[key, direction, edge[2]].append(edge)

    @classmethod
    def open(cls, root: Path, review: Path) -> "GraphExplorer":
        paths = (
            *(root / name for name in (
                RAW_PATH, CLEANED_PATH, BASELINE_PATH, ENRICHED_PATH, ENRICHED_REPORT,
                "outputs/graph_build_report.json", VOCABULARY_PATH, EXTERNAL_REGISTRY_PATH,
            )),
            review,
        )
        before = _signature(paths)
        current = load_current_integration(root, review)
        engine = QueryEngine(current.graph, approved_methods=current.methods, approved_reviews=current.approvals)
        explorer = cls(current.graph, engine, authority=paths, raw_path=root / RAW_PATH)
        if explorer._signature != before:
            raise StaleAuthorityError("Graph authority changed during startup. Restart the Explorer.")
        return explorer

    def assert_current(self) -> None:
        try:
            current = _signature(self._authority)
        except OSError as exc:
            raise StaleAuthorityError("An authority file is unavailable. Restart after restoring the approved snapshot.") from exc
        if current != self._signature:
            raise StaleAuthorityError("An authority file changed. Restart the Explorer to validate the current snapshot.")

    def bootstrap(self) -> Record:
        examples = {}
        for _, query, inputs in DEMONSTRATIONS:
            examples.setdefault(query, inputs)
        collected = self._counts["ResearchPaper"]
        return {
            "snapshot": self.graph.graph["snapshot"].copy(),
            "graph_totals": {"nodes": len(self.graph), "edges": self.graph.number_of_edges(),
                             "collected": collected, "method_usage": self._usage_count},
            "kinds": [{"name": name, "count": self._counts[name]} for name in KINDS],
            "predicates": [{"name": name, "count": self._predicate_counts[name]} for name in SIGNATURES],
            "default": {"seed": DEFAULT_PAPER, "depth": 2, "direction": "out", "predicates": list(DEFAULT_PREDICATES)},
            "limits": {"depth": MAX_DEPTH, "nodes": MAX_NODES, "edges": MAX_EDGES, "examined": MAX_SCAN,
                       "expansions": MAX_EXPANSIONS},
            "queries": [
                {"id": key, "title": spec.title, "required": dict(spec.required), "optional": dict(spec.optional),
                 "options": list(spec.options), "example": copy.deepcopy(examples[key]),
                 "example_entities": self._example_entities(examples[key], dict(spec.required) | dict(spec.optional))}
                for key, spec in QUERIES.items()
            ],
        }

    def _example_entities(self, example: Record, selectors: dict[str, tuple[str, ...]]) -> Record:
        """Provide display metadata for demo selectors while preserving their exact input values."""
        entities = {}
        for field, kinds in selectors.items():
            if field in example:
                try:
                    key = self.engine.resolve(example[field], kinds)
                except QueryInputError:
                    continue
                node = self._nodes[key]
                entities[field] = {"kind": node["kind"], "label": node["label"]}
        return entities

    def _node(self, value: object) -> NodeId:
        key = decode_id(value)
        if key not in self.graph:
            raise EntityNotFoundError(f"Unknown entity {value!r}", public_message="Unknown entity.")
        return key

    def _edge(self, value: object) -> EdgeKey:
        if not isinstance(value, list) or len(value) != 3 or not isinstance(value[1], str) or value[1] not in SIGNATURES:
            raise QueryInputError("A relationship key must contain source ID, predicate and target ID")
        key = (self._node(value[0]), self._node(value[2]), value[1])
        if not self.graph.has_edge(*key):
            raise EntityNotFoundError("The asserted relationship was not found")
        return key

    def _edge_record(self, key: EdgeKey) -> Record:
        source, target, predicate = key
        return {"id": _edge_id(key), "source": _node_id(source), "target": _node_id(target), "predicate": predicate,
                "key": [encode_id(source), predicate, encode_id(target)], "asserted": True,
                "evidence_count": len(self.graph.edges[key]["evidence"])}

    def search(self, term: str, limit: int = 12) -> list[Record]:
        return self.search_page(term, limit)["matches"]

    def search_page(self, term: str, limit: int = 12) -> Record:
        needle = _normalized(term)
        if not needle:
            return {"matches": [], "total": 0, "ambiguous": False, "exact_id": False}
        matches = []
        for key, label, aliases, identifiers in self._search:
            if needle in identifiers:
                rank = 0
            elif needle == label or needle in aliases:
                rank = 1
            elif label.startswith(needle):
                rank = 2
            elif needle in label or any(needle in alias for alias in (*aliases, *identifiers)):
                rank = 3
            else:
                continue
            matches.append((rank, not bool(label), label, key_order(key), key))
        matches.sort(key=lambda row: row[:4])
        exact = sum(row[0] == 0 for row in matches)
        return {"matches": [self._search_record(row[-1]) for row in matches[:limit]], "total": len(matches),
                "ambiguous": exact > 1 or (not exact and sum(row[0] == 1 for row in matches) > 1),
                "exact_id": exact == 1}

    def _search_record(self, key: NodeId) -> Record:
        record = self._nodes[key]
        attrs = self.graph.nodes[key]
        if record["kind"] == "ResearchPaper":
            sources = self._connections.get((key, "out", "HAS_SOURCE"), ())
            primary = next((self._nodes[edge[1]]["label"] for edge in sources
                            if self.graph.edges[edge].get("is_primary") is True), None)
            preview = " · ".join(str(value) for value in (attrs.get("publication_year"), primary) if value)
        elif record["kind"] == "Authorship":
            preview = self._nodes[key[1]]["label"]
        elif record["kind"] == "Author":
            credits = len(self._connections.get((key, "in", "HAS_AUTHOR"), ()))
            preview = f"{credits} recorded authorship{'s' if credits != 1 else ''}"
        elif record["kind"] == "Work":
            preview = "External citation stub"
        elif record["kind"] == "ResearchMethod":
            preview = attrs.get("definition")
        else:
            preview = attrs.get("source_type")
        return {**record, "preview": preview}

    def _adjacent(self, node: NodeId, direction: str) -> Iterable[tuple[EdgeKey, NodeId]]:
        if direction in ("out", "both"):
            yield from ((edge, edge[1]) for edge in self._out.get(node, ()))
        if direction in ("in", "both"):
            yield from ((edge, edge[0]) for edge in self._in.get(node, ()))

    def _view(self, nodes: Iterable[NodeId], edges: Iterable[EdgeKey], scope: Record) -> Record:
        view = {"nodes": [self._nodes[key].copy() for key in nodes],
                "edges": [self._edge_record(key) for key in edges], "scope": scope}
        scope.update(nodes=len(view["nodes"]), edges=len(view["edges"]))
        return view

    def neighborhood(self, seed: object, *, depth: int = 2, direction: str = "out",
                     kinds: object = None, predicates: object = None,
                     node_limit: int = MAX_NODES, edge_limit: int = MAX_EDGES,
                     expansions: list | None = None) -> Record:
        root = self._node(seed)
        _limited(depth, MAX_DEPTH, "depth")
        _limited(node_limit, MAX_NODES, "node_limit")
        _limited(edge_limit, MAX_EDGES, "edge_limit")
        if direction not in ("out", "in", "both"):
            raise QueryInputError("direction must be out, in or both")
        selected_kinds = _subset(kinds, KINDS, "entity")
        selected_predicates = _subset(predicates, SIGNATURES, "relationship")
        if expansions is not None and (not isinstance(expansions, list) or len(expansions) > MAX_EXPANSIONS):
            raise QueryInputError(f"Supply at most {MAX_EXPANSIONS} ordered expansion anchors")
        anchors = dict.fromkeys(self._node(value) for value in expansions or [])
        nodes = {root: None}
        edges = {}
        examined: dict[EdgeKey, str | None] = {}
        visits = 0
        scan_limited = False

        def traverse(anchor: NodeId, hops: int) -> None:
            nonlocal visits, scan_limited
            queued = {anchor}
            queue = deque([(anchor, 0)])
            seen = set()
            while queue:
                node, level = queue.popleft()
                for edge, neighbor in self._adjacent(node, direction):
                    if edge in seen:
                        continue
                    if visits == MAX_SCAN:
                        scan_limited = True
                        return
                    visits += 1
                    seen.add(edge)
                    if edge[2] not in selected_predicates or (
                        neighbor != root and self._nodes[neighbor]["kind"] not in selected_kinds
                    ):
                        examined[edge] = "filtered"
                        continue
                    if edge not in edges:
                        if level == hops and neighbor not in nodes:
                            examined.setdefault(edge, "depth_boundary")
                            continue
                        if len(edges) == edge_limit or (neighbor not in nodes and len(nodes) == node_limit):
                            examined[edge] = "edge_limit" if len(edges) == edge_limit else "node_limit"
                            continue
                        edges[edge] = None
                        nodes.setdefault(neighbor)
                        examined[edge] = None
                    if level < hops and neighbor not in queued:
                        queued.add(neighbor)
                        queue.append((neighbor, level + 1))

        traverse(root, depth)
        active = []
        for anchor in anchors:
            if scan_limited:
                break
            if anchor in nodes:
                active.append(encode_id(anchor))
                traverse(anchor, 1)
        for edge, reason in examined.items():
            if reason == "depth_boundary" and edge[0] in nodes and edge[1] in nodes:
                if len(edges) < edge_limit:
                    edges[edge] = None
                    examined[edge] = None
                else:
                    examined[edge] = "edge_limit"
        omitted = Counter(value for value in examined.values() if value is not None)
        if scan_limited:
            omitted["scan_limit"] = 1
        limited = any(reason.endswith("_limit") for reason in omitted)
        return self._view(nodes, edges, {"seed": encode_id(root), "depth": depth, "direction": direction,
                                        "examined": len(examined), "scanned": visits, "expansions": active,
                                        "omitted": dict(omitted), "truncated": limited})

    def connections(self, node: object, predicate: str, direction: str, offset: int = 0,
                    limit: int = CONNECTION_PAGE) -> Record:
        key = self._node(node)
        if not isinstance(predicate, str) or predicate not in SIGNATURES or direction not in ("out", "in"):
            raise QueryInputError("Choose a valid relationship group and direction")
        _limited(limit, CONNECTION_PAGE, "limit")
        facts = self._connections.get((key, direction, predicate), ())
        if type(offset) is not int or not 0 <= offset <= len(facts):
            raise QueryInputError("Connection offset is outside the group")
        end = min(offset + limit, len(facts))
        return {"count": len(facts), "next_offset": end if end < len(facts) else None,
                "neighbors": [self._nodes[fact[1 if direction == "out" else 0]].copy() for fact in facts[offset:end]]}

    def inspect(self, *, node: object = None, edge: object = None) -> Record:
        if (node is None) == (edge is None):
            raise QueryInputError("Choose one entity or relationship to inspect")
        if node is not None:
            key = self._node(node)
            attrs = self.graph.nodes[key]
            groups = []
            for direction, adjacent in (("out", self._out.get(key, ())), ("in", self._in.get(key, ()))):
                categories = defaultdict(list)
                for fact in adjacent:
                    categories[fact[2]].append(fact)
                for predicate in categories:
                    groups.append({"predicate": predicate, "direction": direction,
                                   **self.connections(node, predicate, direction, limit=CONNECTION_PREVIEW)})
            total = len(set(self._out.get(key, ())) | set(self._in.get(key, ())))
            record = {"type": "entity", **self._nodes[key], "connections": groups, "connection_count": total}
        else:
            fact = self._edge(edge)
            attrs = self.graph.edges[fact]
            record = {"type": "relationship", **self._edge_record(fact),
                      "from": self._nodes[fact[0]].copy(), "to": self._nodes[fact[1]].copy()}
        return {**record, "metadata": copy.deepcopy({key: value for key, value in attrs.items() if key != "evidence"}),
                "evidence": self._provenance(attrs["evidence"])}

    def _provenance(self, refs: Iterable[str]) -> Record:
        registry = self.graph.graph["evidence"]
        return {ref: copy.deepcopy(registry[ref]) for ref in sorted(set(refs))}

    def _witness_view(self, match: Record) -> Record:
        nodes = dict.fromkeys(self._node(key) for key in match["entities"].values())
        edges = {}
        sequences = []
        omitted = 0
        for path in match["paths"]:
            facts = []
            for step in path["steps"]:
                key = self._edge([step["source"], step["predicate"], step["target"]])
                if sorted(step["evidence"]) != sorted(self.graph.edges[key]["evidence"]):
                    raise QueryInputError("Query witness provenance disagrees with the current graph")
                facts.append(key)
            path_nodes = dict.fromkeys(node for source, target, _ in facts for node in (source, target))
            if len(nodes.keys() | path_nodes.keys()) > MAX_NODES or len(edges.keys() | set(facts)) > MAX_EDGES:
                omitted += 1
                continue
            nodes.update(path_nodes)
            edges.update(dict.fromkeys(facts))
            sequences.append({"role": path["role"], "start": _node_id(self._node(path["start"])),
                              "edges": [_edge_id(key) for key in facts]})
        view = self._view(nodes, edges, {"truncated": bool(omitted), "omitted": {"whole_paths": omitted}})
        return {**view, "sequences": sequences}

    def query(self, query_id: str, parameters: Record, match_index: int = 0) -> Record:
        if not isinstance(parameters, dict) or type(match_index) is not int or match_index < 0:
            raise QueryInputError("Supply query parameters and a nonnegative result index")
        if parameters.keys() & {"self", "query_id"}:
            raise QueryInputError("Query parameters must contain only inputs for the selected scenario")
        result = self.engine.execute(query_id, **parameters)
        matches = result["matches"]
        if match_index >= len(matches) and (matches or match_index):
            raise EntityNotFoundError("This query result index is unavailable")
        view, match = None, None
        if matches:
            match = matches[match_index]
            view = self._witness_view(match)
        return {**result, "view": view, "selected": match_index if matches else None, "witness": match}

    def export(self, nodes: list, edges: list) -> Record:
        if not isinstance(nodes, list) or not isinstance(edges, list) or len(nodes) > MAX_NODES or len(edges) > MAX_EDGES:
            raise QueryInputError("Export exceeds the visible graph limits")
        node_keys = dict.fromkeys(self._node(node) for node in nodes)
        edge_keys = dict.fromkeys(self._edge(edge) for edge in edges)
        if any(source not in node_keys or target not in node_keys for source, target, _ in edge_keys):
            raise QueryInputError("An exported relationship is missing an endpoint")
        view = self._view(node_keys, edge_keys, {"source": "visible graph"})
        refs = set()
        for record, key in zip(view["nodes"], node_keys, strict=True):
            record["metadata"] = copy.deepcopy(dict(self.graph.nodes[key]))
            refs.update(record["metadata"]["evidence"])
        for record, key in zip(view["edges"], edge_keys, strict=True):
            record["metadata"] = copy.deepcopy(dict(self.graph.edges[key]))
            refs.update(record["metadata"]["evidence"])
        return {**view, "snapshot": self.graph.graph["snapshot"].copy(), "provenance": self._provenance(refs)}


def timed(operation, **kwargs) -> Record:
    started = perf_counter_ns()
    result = operation(**kwargs)
    return {**result, "elapsed_ms": round((perf_counter_ns() - started) / 1_000_000, 3)}
