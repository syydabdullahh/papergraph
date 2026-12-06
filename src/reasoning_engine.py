"""On-demand, evidence-backed views for the nine approved inference rules."""

from collections import defaultdict, deque
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cached_property
from itertools import pairwise

import networkx as nx

from .graph_schema import NodeId, Record, direct_type, identifier_kind, require
from .knowledge_graph import key_order, validate_graph

CITATION_DEPTH = 2
MAX_CITATION_DEPTH = 5
MAX_EXAMINED_EDGES = 5_000
MAX_RESULTS = 100

RULES = {
    "R1": ("subclassOf", ("Strict subclass ancestry follows the approved class hierarchy.",)),
    "R2": ("inferredInstanceOf", ("Only class membership inherits. Attributes and domain relationships do not.",)),
    "R3": ("broaderTaxonomy", ("Only active taxonomy edges contribute. Taxonomy ancestry grants no class membership.",)),
    "R4": ("indexedUnder", ("Broader indexing is a retrieval view. It supplies no evidence of method usage.",)),
    "R5": ("creditedAuthor", ("Credit is limited to resolved authors on this publication.",)),
    "R6": ("reachableByCitation", ("Reachability follows recorded outgoing citations within the search scope.",
                                  "External works end traversal. A multi-hop path supplies no direct citation.")),
    "R7": ("institutionRepresentedOn", ("Representation applies to this publication and its recorded participation.",
                                       "It supplies no current affiliation or institutional endorsement.")),
    "R8": ("coauthoredOn", ("The shared publication witnesses coauthorship for distinct resolved authors.",)),
    "R9": ("sharedReference", ("A shared direct reference supplies no evidence of collaboration.",)),
}


@dataclass(frozen=True, slots=True)
class AssertedFact:
    """One directed graph edge and all its original provenance references."""

    source: NodeId
    predicate: str
    target: NodeId
    evidence: tuple[str, ...]


type Proof = tuple[AssertedFact, ...]


@dataclass(frozen=True, slots=True)
class Inference:
    """A logical result with one or more ordered proofs over asserted facts."""

    rule_id: str
    predicate: str
    arguments: tuple[NodeId, ...]
    proofs: tuple[Proof, ...]
    limitations: tuple[str, ...]
    external_target: bool | None = None
    alternative_proofs: tuple[Proof, ...] = ()

    @property
    def subject(self) -> NodeId:
        return self.arguments[0]


@dataclass(frozen=True, slots=True)
class ReasoningResult:
    """A bounded result whose omissions carry no negative interpretation."""

    conclusions: tuple[Inference, ...] = ()
    stop_reasons: tuple[str, ...] = ()
    examined_edges: int | None = None
    depth_limit: int | None = None
    external_seed: bool = False

    @property
    def truncated(self) -> bool:
        return bool(self.stop_reasons)


@dataclass(frozen=True, slots=True)
class CitationVerification:
    """A valid citation proof whose canonical path may be unverified within budget."""

    shortest_verified: bool
    examined_edges: int


@dataclass(frozen=True, slots=True)
class _CitationAudit:
    paths: dict[NodeId, tuple[NodeId, ...]]
    examined_edges: int
    stop_reasons: tuple[str, ...]


def _inference(rule: str, args: tuple[NodeId, ...], proofs: tuple[Proof, ...],
               external_target: bool | None = None, alternative_proofs: tuple[Proof, ...] = ()) -> Inference:
    predicate, limitations = RULES[rule]
    return Inference(rule, predicate, args, proofs, limitations, external_target, alternative_proofs)


def _check_limit(value: int, maximum: int, name: str) -> None:
    require(type(value) is int and 1 <= value <= maximum, f"{name} must be an integer from 1 to {maximum}")


def _citation_adjacency(graph: nx.MultiDiGraph) -> dict[NodeId, tuple[NodeId, ...]]:
    """Index authoritative citation edges before the ordered expansion budget starts."""
    by_paper = defaultdict(list)
    for source, target, predicate in graph.edges(keys=True):
        if predicate == "CITES":
            by_paper[source].append(target)
    return {paper: tuple(sorted(targets, key=key_order)) for paper, targets in by_paper.items()}


class ReasoningEngine:
    """Read a validated snapshot. Callers must keep it immutable for this engine's lifetime."""

    def __init__(self, graph: nx.MultiDiGraph, *, approved_methods: Mapping[NodeId, Record] | None = None,
                 approved_reviews: Mapping[str, Record] | None = None) -> None:
        validate_graph(graph, approved_methods=approved_methods, approved_reviews=approved_reviews)
        self._graph = graph

    def _require_kind(self, key: NodeId, *kinds: str) -> None:
        identifier_kind(key)
        require(key in self._graph, f"Unknown graph identifier {key!r}")
        require(direct_type(self._graph.nodes[key]) in kinds, f"{key!r}: expected {' or '.join(kinds)}")

    def _targets(self, source: NodeId, predicate: str) -> list[NodeId]:
        return sorted((target for target, edges in self._graph.succ[source].items() if predicate in edges),
                      key=key_order)

    def _fact(self, source: NodeId, target: NodeId, predicate: str) -> AssertedFact:
        refs = self._graph.edges[source, target, predicate]["evidence"]
        return AssertedFact(source, predicate, target, tuple(sorted(refs)))

    def _ancestors(self, seed: NodeId, predicate: str) -> dict[NodeId, list[Proof]]:
        """Enumerate asserted paths in the validated class or taxonomy DAG."""
        paths = defaultdict(list)
        pending: deque[tuple[NodeId, Proof]] = deque([(seed, ())])
        while pending:
            source, prefix = pending.popleft()
            for target in self._targets(source, predicate):
                path = (*prefix, self._fact(source, target, predicate))
                paths[target].append(path)
                pending.append((target, path))
        return paths

    def _grouped(self, rule: str, seed: NodeId, paths: Mapping[NodeId, list[Proof]]) -> ReasoningResult:
        return ReasoningResult(tuple(
            _inference(rule, (target, seed) if rule == "R7" else (seed, target), tuple(paths[target]))
            for target in sorted(paths, key=key_order)
        ))

    def subclass_ancestors(self, child: NodeId) -> ReasoningResult:
        """R1. Return strict superclass ancestry."""
        self._require_kind(child, "KnowledgeClass")
        return self._grouped("R1", child, self._ancestors(child, "IS_A"))

    def inherited_classes(self, individual: NodeId) -> ReasoningResult:
        """R2. Extend direct instance membership along the class hierarchy."""
        identifier_kind(individual)
        require(individual in self._graph, f"Unknown graph identifier {individual!r}")
        require(self._graph.nodes[individual]["kind"] != "KnowledgeClass", "R2 requires an individual")
        return self._prefixed_ancestry("R2", individual, "INSTANCE_OF", "IS_A")

    def broader_taxonomy(self, concept: NodeId) -> ReasoningResult:
        """R3. Follow only active PART_OF edges to strict broader concepts."""
        self._require_kind(concept, "ResearchTopic", "Subfield", "Field", "Domain")
        return self._grouped("R3", concept, self._ancestors(concept, "PART_OF"))

    def indexed_categories(self, paper: NodeId) -> ReasoningResult:
        """R4. Retrieve broader categories supported by a paper's assigned topics."""
        self._require_kind(paper, "ResearchPaper")
        return self._prefixed_ancestry("R4", paper, "HAS_TOPIC", "PART_OF")

    def _prefixed_ancestry(self, rule: str, seed: NodeId, first: str, ancestor: str) -> ReasoningResult:
        paths = defaultdict(list)
        for direct in self._targets(seed, first):
            premise = self._fact(seed, direct, first)
            for target, proofs in self._ancestors(direct, ancestor).items():
                paths[target].extend((premise, *proof) for proof in proofs)
        return self._grouped(rule, seed, paths)

    def _authorship_paths(self, paper: NodeId, predicate: str) -> dict[NodeId, list[Proof]]:
        paths = defaultdict(list)
        for authorship in self._targets(paper, "HAS_AUTHORSHIP"):
            premise = self._fact(paper, authorship, "HAS_AUTHORSHIP")
            for target in self._targets(authorship, predicate):
                paths[target].append((premise, self._fact(authorship, target, predicate)))
        return paths

    def credited_authors(self, paper: NodeId) -> ReasoningResult:
        """R5. Resolve the identified authors credited on a single paper."""
        self._require_kind(paper, "ResearchPaper")
        return self._grouped("R5", paper, self._authorship_paths(paper, "HAS_AUTHOR"))

    def represented_institutions(self, paper: NodeId) -> ReasoningResult:
        """R7. Retain institution evidence on each credit, including unresolved authorships."""
        self._require_kind(paper, "ResearchPaper")
        return self._grouped("R7", paper, self._authorship_paths(paper, "HAS_AFFILIATION"))

    @cached_property
    def _citation_index(self) -> dict[NodeId, tuple[NodeId, ...]]:
        """Index asserted citations once so budgets apply to ordered neighbor scans."""
        return _citation_adjacency(self._graph)

    def citation_reachability(self, seed: NodeId, *, depth: int = CITATION_DEPTH,
                              edge_limit: int = MAX_EXAMINED_EDGES,
                              result_limit: int = MAX_RESULTS) -> ReasoningResult:
        """R6. Return bounded shortest positive-length outgoing citation witnesses."""
        self._require_kind(seed, "ResearchPaper", "Work")
        _check_limit(depth, MAX_CITATION_DEPTH, "depth")
        _check_limit(edge_limit, MAX_EXAMINED_EDGES, "edge_limit")
        _check_limit(result_limit, MAX_RESULTS, "result_limit")
        if self._graph.nodes[seed]["collection_role"] == "external_stub":
            return ReasoningResult(examined_edges=0, depth_limit=depth, external_seed=True)

        pending: deque[tuple[NodeId, Proof]] = deque([(seed, ())])
        witnesses: dict[NodeId, Proof] = {}
        alternatives: dict[NodeId, list[Proof]] = defaultdict(list)
        boundary = []
        reasons = []
        examined = 0
        while pending:
            source, prefix = pending.popleft()
            targets = self._citation_index.get(source, ())
            if len(prefix) == depth:
                if targets:
                    boundary.append(targets)
                continue
            for target in targets:
                if examined == edge_limit:
                    reasons.append("edge_limit")
                    break
                examined += 1
                path = (*prefix, self._fact(source, target, "CITES"))
                if target not in witnesses:
                    witnesses[target] = path
                    if target != seed and self._graph.nodes[target]["collection_role"] != "external_stub":
                        pending.append((target, path))
                else:
                    alternatives[target].append(path)
            if reasons:
                break

        # A boundary adjacency can show that the requested depth omitted a target.
        # Charge these probes to the same work budget and stop at the first such witness.
        if not reasons:
            for targets in boundary:
                for target in targets:
                    if examined == edge_limit:
                        reasons.append("edge_limit")
                        break
                    examined += 1
                    if target not in witnesses:
                        reasons.append("depth_limit")
                        break
                if reasons:
                    break

        ordered = sorted(witnesses, key=lambda target: (len(witnesses[target]), key_order(target)))
        if len(ordered) > result_limit:
            reasons.append("result_limit")
        return ReasoningResult(
            tuple(_inference("R6", (seed, target), (witnesses[target],),
                             self._graph.nodes[target]["collection_role"] == "external_stub",
                             tuple(alternatives.get(target, ())))
                  for target in ordered[:result_limit]),
            tuple(reasons), examined, depth,
        )

    def coauthors(self, paper: NodeId, author: NodeId, *, edge_limit: int = MAX_EXAMINED_EDGES,
                  result_limit: int = MAX_RESULTS) -> ReasoningResult:
        """R8. Find distinct identified coauthors for one author on one paper."""
        self._require_kind(paper, "ResearchPaper")
        self._require_kind(author, "Author")
        _check_limit(edge_limit, MAX_EXAMINED_EDGES, "edge_limit")
        _check_limit(result_limit, MAX_RESULTS, "result_limit")
        anchor = ("authorship", paper, "author", author)
        if not self._graph.has_edge(paper, anchor, "HAS_AUTHORSHIP"):
            return ReasoningResult(examined_edges=0)
        anchor_path = (self._fact(paper, anchor, "HAS_AUTHORSHIP"), self._fact(anchor, author, "HAS_AUTHOR"))
        conclusions = []
        examined = 0
        # Scoped authorship keys place resolved author IDs in canonical order.
        for authorship in self._targets(paper, "HAS_AUTHORSHIP"):
            if examined == edge_limit:
                return ReasoningResult(tuple(conclusions), ("edge_limit",), examined)
            examined += 1
            if authorship == anchor or authorship[2] == "row":
                continue
            if len(conclusions) == result_limit:
                return ReasoningResult(tuple(conclusions), ("result_limit",), examined)
            other = authorship[3]
            other_path = (self._fact(paper, authorship, "HAS_AUTHORSHIP"), self._fact(authorship, other, "HAS_AUTHOR"))
            if key_order(author) < key_order(other):
                args, proof = (author, other, paper), anchor_path + other_path
            else:
                args, proof = (other, author, paper), other_path + anchor_path
            conclusions.append(_inference("R8", args, (proof,)))
        return ReasoningResult(tuple(conclusions), examined_edges=examined)

    def shared_references(self, paper: NodeId, other: NodeId, *, edge_limit: int = MAX_EXAMINED_EDGES,
                          result_limit: int = MAX_RESULTS) -> ReasoningResult:
        """R9. Find shared direct references for two distinct collected papers."""
        self._require_kind(paper, "ResearchPaper")
        self._require_kind(other, "ResearchPaper")
        _check_limit(edge_limit, MAX_EXAMINED_EDGES, "edge_limit")
        _check_limit(result_limit, MAX_RESULTS, "result_limit")
        if paper == other:
            return ReasoningResult(examined_edges=0)
        first, second = sorted((paper, other), key=key_order)
        targets = self._citation_index.get(first, ())
        conclusions = []
        examined = 0
        for target in targets:
            if examined == edge_limit:
                return ReasoningResult(tuple(conclusions), ("edge_limit",), examined)
            examined += 1
            if self._graph.has_edge(second, target, "CITES"):
                if len(conclusions) == result_limit:
                    return ReasoningResult(tuple(conclusions), ("result_limit",), examined)
                proof = (self._fact(first, target, "CITES"), self._fact(second, target, "CITES"))
                conclusions.append(_inference("R9", (first, second, target), (proof,)))
        return ReasoningResult(tuple(conclusions), examined_edges=examined)


def _proves(rule: str, args: tuple[NodeId, ...], proof: Proof) -> bool:
    predicates = tuple(fact.predicate for fact in proof)
    if rule in ("R1", "R2", "R3", "R4", "R6"):
        tail = {"R1": "IS_A", "R2": "IS_A", "R3": "PART_OF", "R4": "PART_OF", "R6": "CITES"}[rule]
        first = {"R2": "INSTANCE_OF", "R4": "HAS_TOPIC"}.get(rule)
        chain = predicates[1:] if first else predicates
        return (
            len(args) == 2 and (args[0] != args[1] or rule == "R6")
            and bool(chain) and all(predicate == tail for predicate in chain)
            and (first is None or predicates[0] == first)
            and (proof[0].source, proof[-1].target) == args
            and all(left.target == right.source for left, right in pairwise(proof))
        )
    if rule in ("R5", "R7"):
        expected = "HAS_AUTHOR" if rule == "R5" else "HAS_AFFILIATION"
        return (predicates == ("HAS_AUTHORSHIP", expected) and proof[0].target == proof[1].source
                and (proof[0].source, proof[1].target) == (args if rule == "R5" else args[::-1]))
    if rule == "R8":
        return (
            len(args) == 3 and key_order(args[0]) < key_order(args[1])
            and predicates == ("HAS_AUTHORSHIP", "HAS_AUTHOR") * 2
            and proof[0].source == proof[2].source == args[2]
            and proof[0].target == proof[1].source and proof[2].target == proof[3].source
            and (proof[1].target, proof[3].target) == args[:2]
        )
    return (
        rule == "R9" and len(args) == 3 and key_order(args[0]) < key_order(args[1])
        and predicates == ("CITES", "CITES") and (proof[0].source, proof[1].source) == args[:2]
        and proof[0].target == proof[1].target == args[2]
    )


def _verify_asserted_inference(graph: nx.MultiDiGraph, inference: Inference, depth: int) -> None:
    """Check rule premises and provenance independently of witness selection."""
    rule = inference.rule_id
    require(rule in RULES and (inference.predicate, inference.limitations) == RULES[rule],
            f"Unknown or inconsistent inference rule {rule!r}")
    proofs = inference.proofs + inference.alternative_proofs
    require(bool(inference.proofs) and len(set(proofs)) == len(proofs),
            f"{rule}: a unique asserted proof is required for each witness")
    if rule == "R6":
        require(len(inference.proofs) == 1, "R6: exactly one primary citation witness is required")
        require(all(len(proof) <= depth for proof in proofs), f"R6: citation proof exceeds depth limit {depth}")
    else:
        require(not inference.alternative_proofs, f"{rule}: additional proofs belong in the primary proof list")
    registry = graph.graph["evidence"]
    for proof in proofs:
        require(_proves(rule, inference.arguments, proof), f"{rule}: proof does not establish the conclusion")
        for fact in proof:
            key = (fact.source, fact.target, fact.predicate)
            require(graph.has_edge(*key), f"{rule}: missing asserted fact {key!r}")
            actual = tuple(sorted(graph.edges[key]["evidence"]))
            require(fact.evidence == actual and bool(actual) and all(ref in registry for ref in actual),
                    f"{rule}: invalid or incomplete provenance for {key!r}")
    external = graph.nodes[inference.arguments[1]]["collection_role"] == "external_stub" if rule == "R6" else None
    require(inference.external_target is external, f"{rule}: incorrect external-target status")
    if rule == "R6":
        def by_path(proof: Proof) -> tuple[int, tuple[tuple[bool, str], ...]]:
            return len(proof), tuple(key_order(fact.target) for fact in proof)

        require(inference.proofs[0] == min(proofs, key=by_path),
                "R6: citation witness is not the shortest canonical path among the supplied proofs")


def _audit_citation_search(graph: nx.MultiDiGraph, seed: NodeId, depth: int, edge_limit: int,
                           *, target: NodeId | None = None) -> _CitationAudit:
    """Independently find canonical paths using depth layers of node sequences."""
    def targets(node: NodeId) -> list[NodeId]:
        return sorted(key for key, edges in graph.succ[node].items() if "CITES" in edges)

    reached: dict[NodeId, tuple[NodeId, ...]] = {}
    frontier = [(seed,)]
    examined = 0
    for _ in range(depth):
        following = []
        for path in frontier:
            for neighbor in targets(path[-1]):
                if examined == edge_limit:
                    return _CitationAudit(reached, examined, ("edge_limit",))
                examined += 1
                if neighbor in reached:
                    continue
                witness = (*path, neighbor)
                reached[neighbor] = witness
                if neighbor == target:
                    return _CitationAudit(reached, examined, ())
                if neighbor != seed and graph.nodes[neighbor]["collection_role"] != "external_stub":
                    following.append(witness)
        frontier = following
    if target is None:
        for path in frontier:
            for neighbor in targets(path[-1]):
                if examined == edge_limit:
                    return _CitationAudit(reached, examined, ("edge_limit",))
                examined += 1
                if neighbor not in reached:
                    return _CitationAudit(reached, examined, ("depth_limit",))
    return _CitationAudit(reached, examined, ())


def _require_canonical(inference: Inference, path: tuple[NodeId, ...]) -> None:
    submitted = (inference.subject, *(fact.target for fact in inference.proofs[0]))
    require(submitted == path, "R6: citation witness is not the shortest canonical path in the graph")


def verify_inference(graph: nx.MultiDiGraph, inference: Inference, *,
                     depth: int = MAX_CITATION_DEPTH,
                     edge_limit: int = MAX_EXAMINED_EDGES) -> CitationVerification | None:
    """Verify evidence. For R6, separately certify shortestness when the search reaches its target.

    An exhausted independent search leaves a sound reachability proof unverified for
    shortestness. Invalid evidence or a known noncanonical path raises an error.
    """
    if inference.rule_id == "R6":
        _check_limit(depth, MAX_CITATION_DEPTH, "depth")
        _check_limit(edge_limit, MAX_EXAMINED_EDGES, "edge_limit")
    _verify_asserted_inference(graph, inference, depth)
    if inference.rule_id != "R6":
        return None

    seed, target = inference.arguments
    audit = _audit_citation_search(graph, seed, len(inference.proofs[0]), edge_limit, target=target)
    canonical = audit.paths.get(target)
    if canonical is None:
        require(audit.stop_reasons == ("edge_limit",), "R6: verified premises were not reachable in the graph")
        return CitationVerification(False, audit.examined_edges)
    _require_canonical(inference, canonical)
    return CitationVerification(True, audit.examined_edges)


def verify_citation_result(graph: nx.MultiDiGraph, seed: NodeId, result: ReasoningResult, *,
                           depth: int = CITATION_DEPTH, edge_limit: int = MAX_EXAMINED_EDGES,
                           result_limit: int = MAX_RESULTS) -> None:
    """Verify the canonical result page and its truncation against an independent bounded search."""
    _check_limit(depth, MAX_CITATION_DEPTH, "depth")
    _check_limit(edge_limit, MAX_EXAMINED_EDGES, "edge_limit")
    _check_limit(result_limit, MAX_RESULTS, "result_limit")
    identifier_kind(seed)
    require(seed in graph and graph.nodes[seed]["kind"] == "Work", "R6: verification requires a Work seed")
    external_seed = graph.nodes[seed]["collection_role"] == "external_stub"
    audit = _CitationAudit({}, 0, ()) if external_seed else _audit_citation_search(graph, seed, depth, edge_limit)
    ordered = sorted(audit.paths, key=lambda target: (len(audit.paths[target]), key_order(target)))
    reasons = audit.stop_reasons + (("result_limit",) if len(ordered) > result_limit else ())
    require(
        (result.depth_limit, result.examined_edges, result.stop_reasons, result.external_seed)
        == (depth, audit.examined_edges, reasons, external_seed),
        "R6: result scope, examined edges or truncation disagree with the bounded graph search",
    )
    require(all(item.rule_id == "R6" for item in result.conclusions)
            and tuple(item.arguments for item in result.conclusions) == tuple(
                (seed, target) for target in ordered[:result_limit]
            ), "R6: conclusions disagree with the canonical result page")
    for item in result.conclusions:
        _verify_asserted_inference(graph, item, depth)
        _require_canonical(item, audit.paths[item.arguments[1]])


def infer_from_proof(graph: nx.MultiDiGraph, rule: str, arguments: tuple[NodeId, ...], proof: Proof) -> Inference:
    """Verify a rule conclusion for a witness selected by a more restrictive join."""
    require(rule in RULES and rule != "R6", "Use the bounded citation search for R6")
    inference = _inference(rule, arguments, (proof,))
    verify_inference(graph, inference)
    return inference
