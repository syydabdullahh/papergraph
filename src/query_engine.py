"""Bounded, explainable queries over a validated knowledge graph snapshot."""

import copy
import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from typing import Self

import networkx as nx

from .graph_schema import (
    GraphValidationError,
    NodeId,
    Record,
    decode_id,
    direct_type,
    encode_id,
    identifier_kind,
    require,
)
from .knowledge_graph import key_order
from .method_integration import load_current_integration
from .reasoning_engine import (
    CITATION_DEPTH,
    MAX_CITATION_DEPTH,
    MAX_EXAMINED_EDGES,
    MAX_RESULTS,
    AssertedFact,
    Inference,
    Proof,
    ReasoningEngine,
    infer_from_proof,
    verify_citation_result,
)

MAX_JOIN_STEPS = 5_000
TOPIC = ("ResearchTopic",)
CATEGORY = ("Field", "Domain")
TAXONOMY = (*TOPIC, "Subfield", *CATEGORY)
PAPER = ("ResearchPaper",)
WORK = (*PAPER, "Work")
AUTHOR = ("Author",)
INSTITUTION = ("Institution",)
SOURCE = ("PublicationSource",)
METHOD = ("ResearchMethod",)
KEYWORD = ("Keyword",)
WORK_CLASS = ("class", "Work")
COLLECTION_ROLES = ("collected_article", "external_stub")
METHOD_LEVELS = ("DESCRIBES_METHOD", "MENTIONS_METHOD", "USES_METHOD")

SNAPSHOT_LIMIT = "Results describe the recorded graph snapshot. Missing or omitted evidence does not establish a negative fact."
METHOD_LIMIT = "Only accepted USES_METHOD relationships establish reported use. Missing usage evidence leaves use unknown."


class QueryInputError(ValueError):
    """A query or one of its parameters is unsupported."""

    def __init__(self, message: str, *, public_message: str | None = None) -> None:
        super().__init__(message)
        self.public_message = message if public_message is None else public_message


class InvalidIdentifierError(QueryInputError):
    """The supplied identifier fails the graph's syntax or type contract."""


class EntityNotFoundError(QueryInputError):
    """No entity matches the identifier or normalized label."""


class AmbiguousEntityError(QueryInputError):
    """A label matches multiple entities of the requested kinds."""

    def __init__(self, label: str, candidates: list[Record]) -> None:
        self.candidates = candidates
        self.parameter: str | None = None
        super().__init__(f"Ambiguous label {label!r}. Choose a canonical identifier from the candidates.",
                         public_message="Ambiguous label. Choose a canonical identifier from the candidates.")


class SearchLimitReachedError(Exception):
    """A bounded join could not complete its next lookup."""


@dataclass(frozen=True, slots=True)
class QuerySpec:
    title: str
    handler: str
    required: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    optional: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    options: tuple[str, ...] = ()


QUERIES = {
    "Q1": QuerySpec("Papers under a field or domain", "_papers_under", {"category": CATEGORY}),
    "Q2": QuerySpec("Papers by author and publication affiliation", "_affiliated_papers",
                    {"author": AUTHOR, "institution": INSTITUTION}),
    "Q3": QuerySpec("Institutions represented on papers about a topic", "_topic_institutions", {"topic": TOPIC}),
    "Q4": QuerySpec("Coauthors filtered by publication source", "_coauthors", {"author": AUTHOR, "source": SOURCE}),
    "Q5": QuerySpec("Papers sharing external references", "_shared_references", {"paper": PAPER}),
    "Q6": QuerySpec("Bounded citation reachability", "_citations", {"work": WORK}, options=("depth",)),
    "Q7": QuerySpec("Publication source and topic coverage", "_source_coverage",
                    {"source": SOURCE}, {"topic": TAXONOMY}, ("primary_only",)),
    "Q8": QuerySpec("Direct and inherited Work instances", "_work_instances", options=("collection_role",)),
    "Q9": QuerySpec("Papers sharing identified keywords", "_shared_keywords", {"paper": PAPER}, {"keyword": KEYWORD}),
    "Q10": QuerySpec("Verified method usage and credited authors", "_method_authors", {"method": METHOD}),
    "Q11": QuerySpec("Institutions linked by method usage and topic", "_method_institutions",
                     {"method": METHOD, "topic": TAXONOMY}),
    "Q12": QuerySpec("Papers by author, affiliation and verified method", "_affiliated_papers",
                     {"author": AUTHOR, "institution": INSTITUTION, "method": METHOD}, {"topic": TOPIC}),
    "Q13": QuerySpec("Method descriptors, mentions and verified usage", "_method_comparison",
                     {"method": METHOD, "topic": TOPIC}),
}


def _normalized_label(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _limit(value: object, maximum: int, name: str) -> int:
    if type(value) is not int or not 1 <= value <= maximum:
        raise QueryInputError(f"{name} must be an integer from 1 to {maximum}")
    return value


@dataclass(frozen=True, slots=True)
class TraversalStep:
    fact: AssertedFact
    reverse: bool = False

    @property
    def start(self) -> NodeId:
        return self.fact.target if self.reverse else self.fact.source

    @property
    def end(self) -> NodeId:
        return self.fact.source if self.reverse else self.fact.target


type PathWitness = tuple[TraversalStep, ...]
type NeighborKey = tuple[NodeId, str, bool]


def _reverse(path: PathWitness) -> PathWitness:
    return tuple(TraversalStep(step.fact, not step.reverse) for step in reversed(path))


@dataclass(frozen=True, slots=True)
class Match:
    entities: dict[str, NodeId]
    paths: tuple[tuple[str, PathWitness], ...]
    inferences: tuple[Inference, ...] = ()
    details: Record = field(default_factory=dict)


class Search:
    """Charge each visited typed edge and each explicit edge lookup to one join budget."""

    def __init__(self, graph: nx.MultiDiGraph, neighbors: Mapping[NeighborKey, tuple[NodeId, ...]], limit: int) -> None:
        self.graph = graph
        self.neighbors = neighbors
        self.limit = limit
        self.examined = 0

    def _charge(self) -> None:
        if self.examined == self.limit:
            raise SearchLimitReachedError
        self.examined += 1

    def _fact(self, source: NodeId, target: NodeId, predicate: str) -> AssertedFact:
        evidence = self.graph.edges[source, target, predicate]["evidence"]
        return AssertedFact(source, predicate, target, tuple(sorted(evidence)))

    def edge(self, source: NodeId, predicate: str, target: NodeId) -> TraversalStep | None:
        self._charge()
        if self.graph.has_edge(source, target, predicate):
            return TraversalStep(self._fact(source, target, predicate))
        return None

    def steps(self, start: NodeId, relationship: str) -> Iterator[TraversalStep]:
        reverse = relationship.startswith("<")
        predicate = relationship.removeprefix("<")
        for end in self.neighbors.get((start, predicate, reverse), ()):
            self._charge()
            source, target = (end, start) if reverse else (start, end)
            yield TraversalStep(self._fact(source, target, predicate), reverse)

    def follow(self, start: NodeId, *relationships: str) -> Iterator[PathWitness]:
        """Enumerate the requested relationship sequence using canonical neighbor order."""
        if not relationships:
            yield ()
            return
        first, *rest = relationships
        for step in self.steps(start, first):
            for tail in self.follow(step.end, *rest):
                yield (step, *tail)


class QueryEngine:
    """Query a validated graph whose facts stay immutable for the engine's lifetime."""

    def __init__(
        self, graph: nx.MultiDiGraph, *, approved_methods: Mapping[NodeId, Record] | None = None,
        approved_reviews: Mapping[str, Record] | None = None,
    ) -> None:
        self._reasoning = ReasoningEngine(graph, approved_methods=approved_methods, approved_reviews=approved_reviews)
        self._graph = graph
        neighbors = defaultdict(list)
        for source, target, predicate in graph.edges(keys=True):
            neighbors[source, predicate, False].append(target)
            neighbors[target, predicate, True].append(source)
        self._neighbors = {key: tuple(sorted(values, key=key_order)) for key, values in neighbors.items()}
        labels = defaultdict(set)
        self._labels = {}
        for key, attrs in graph.nodes(data=True):
            label = next((attrs[field] for field in (
                "title", "preferred_label", "name", "normalized_name", "label", "observed_name",
            ) if field in attrs), None)
            self._labels[key] = label
            for text in (label, *attrs.get("aliases", ())):
                if text:
                    labels[_normalized_label(text)].add(key)
        self._by_label = {label: tuple(sorted(keys, key=key_order)) for label, keys in labels.items()}
        self._collected = sum(attrs.get("collection_role") == "collected_article" for _, attrs in graph.nodes(data=True))
        self._usage_papers = sum(
            predicate == "USES_METHOD" and not reversed_edge for _, predicate, reversed_edge in self._neighbors
        )

    @classmethod
    def from_enrichment(cls, root: Path, review_path: Path) -> Self:
        """Load the published enrichment against the live ledger, vocabulary and source registry."""
        current = load_current_integration(root, review_path)
        return cls(current.graph, approved_methods=current.methods, approved_reviews=current.approvals)

    def _entity(self, key: NodeId) -> Record:
        attrs = self._graph.nodes[key]
        entity = {"id": encode_id(key), "kind": direct_type(attrs), "label": self._labels[key]}
        for attribute in ("collection_role", "vocabulary_release"):
            if attribute in attrs:
                entity[attribute] = attrs[attribute]
        return entity

    def resolve(self, value: object, kinds: tuple[str, ...]) -> NodeId:
        """Resolve an identifier, a Unicode-normalized label or an approved method alias."""
        if isinstance(value, tuple | list):
            try:
                if isinstance(value, tuple):
                    identifier_kind(value)
                    key = value
                else:
                    key = decode_id(value)
            except GraphValidationError as exc:
                raise InvalidIdentifierError(str(exc)) from exc
        elif isinstance(value, str) and (text := value.strip()):
            if re.fullmatch(r"[WASIT][0-9]+", text, flags=re.IGNORECASE):
                key = "https://openalex.org/" + text.upper()
            elif re.fullmatch(r"m[0-9]{4,}", text, flags=re.IGNORECASE):
                key = ("method", text.lower())
            elif "://" in text or text.startswith("openalex.org/"):
                key = text
            else:
                candidates = [key for key in self._by_label.get(_normalized_label(text), ())
                              if direct_type(self._graph.nodes[key]) in kinds]
                if len(candidates) == 1:
                    return candidates[0]
                if candidates:
                    raise AmbiguousEntityError(text, [self._entity(candidate) for candidate in candidates])
                raise EntityNotFoundError(f"No {' or '.join(kinds)} matches label {text!r}",
                                          public_message=f"No {' or '.join(kinds)} matches the supplied label.")
        else:
            raise QueryInputError("An entity selector must be a nonempty label or canonical identifier")
        try:
            kind = identifier_kind(key)
        except GraphValidationError as exc:
            raise InvalidIdentifierError(str(exc)) from exc
        if key not in self._graph:
            raise EntityNotFoundError(f"No graph entity has identifier {key!r}",
                                      public_message="No graph entity has the supplied identifier.")
        if direct_type(self._graph.nodes[key]) not in kinds:
            raise InvalidIdentifierError(f"{key!r} identifies a {kind}, expected {' or '.join(kinds)}")
        return key

    def _inputs(self, spec: QuerySpec, parameters: Record) -> tuple[Record, Record]:
        selectors = {**spec.required, **spec.optional}
        unsupported = parameters.keys() - selectors.keys() - set(spec.options) - {"edge_limit", "result_limit"}
        if unsupported:
            raise QueryInputError(f"Unsupported query parameters {sorted(unsupported)}",
                                  public_message="Unsupported parameters for this query.")
        missing = spec.required.keys() - parameters.keys()
        if missing:
            raise QueryInputError(f"Missing query parameters {sorted(missing)}")
        keys = {}
        for name, kinds in selectors.items():
            if name in parameters:
                try:
                    keys[name] = self.resolve(parameters[name], kinds)
                except AmbiguousEntityError as exc:
                    exc.parameter = name
                    raise
        options = {}
        if "primary_only" in spec.options:
            value = parameters.get("primary_only", False)
            if type(value) is not bool:
                raise QueryInputError("primary_only must be a Boolean")
            options["primary_only"] = value
        if "collection_role" in parameters:
            value = parameters["collection_role"]
            if value not in COLLECTION_ROLES:
                raise QueryInputError(f"collection_role must be one of {COLLECTION_ROLES}")
            options["collection_role"] = value
        return keys, options

    def execute(self, query_id: str, **parameters: object) -> Record:
        """Run a named query and return a JSON-ready page of verified witnesses."""
        if not isinstance(query_id, str) or query_id not in QUERIES:
            raise QueryInputError(f"Unsupported query {query_id!r}. Expected Q1 through Q13.",
                                  public_message="Unsupported query. Expected Q1 through Q13.")
        spec = QUERIES[query_id]
        keys, options = self._inputs(spec, parameters)
        maximum_edges = MAX_EXAMINED_EDGES if query_id == "Q6" else MAX_JOIN_STEPS
        edge_limit = _limit(parameters.get("edge_limit", maximum_edges), maximum_edges, "edge_limit")
        result_limit = _limit(parameters.get("result_limit", MAX_RESULTS), MAX_RESULTS, "result_limit")
        effective = {**{field: encode_id(key) for field, key in keys.items()}, **options,
                     "edge_limit": edge_limit, "result_limit": result_limit}
        if query_id == "Q6":
            depth = _limit(parameters.get("depth", CITATION_DEPTH), MAX_CITATION_DEPTH, "depth")
            effective["depth"] = depth
            matches, scope = self._citations(keys["work"], depth, edge_limit, result_limit)
        else:
            search = Search(self._graph, self._neighbors, edge_limit)
            matches, reasons = self._page(getattr(self, spec.handler)(search, **keys, **options), result_limit)
            scope = {"examined_steps": search.examined, "stop_reasons": reasons}
        scope.update(edge_limit=edge_limit, result_limit=result_limit, truncated=bool(scope["stop_reasons"]))
        return self._render(query_id, spec.title, effective, keys, matches, scope)

    @staticmethod
    def _page(rows: Iterator[Match], result_limit: int) -> tuple[list[Match], list[str]]:
        matches = []
        try:
            for row in rows:
                if len(matches) == result_limit:
                    return matches, ["result_limit"]
                matches.append(row)
        except SearchLimitReachedError:
            return matches, ["edge_limit"]
        return matches, []

    def _infer(self, rule: str, args: tuple[NodeId, ...], path: PathWitness) -> Inference:
        return infer_from_proof(self._graph, rule, args, tuple(step.fact for step in path))

    def _encode_fact(self, fact: AssertedFact, entities: set[NodeId], refs: set[str]) -> Record:
        key = (fact.source, fact.target, fact.predicate)
        require(self._graph.has_edge(*key), f"Query witness uses an unknown edge {key!r}")
        actual = tuple(sorted(self._graph.edges[key]["evidence"]))
        require(bool(actual) and actual == fact.evidence, f"Query witness has incomplete provenance for {key!r}")
        entities.update((fact.source, fact.target))
        refs.update(actual)
        return {"source": encode_id(fact.source), "predicate": fact.predicate,
                "target": encode_id(fact.target), "evidence": list(actual)}

    def _encode_path(self, role: str, path: PathWitness, entities: set[NodeId], refs: set[str]) -> Record:
        require(bool(path) and all(a.end == b.start for a, b in pairwise(path)), "Disconnected query witness")
        return {"role": role, "start": encode_id(path[0].start), "end": encode_id(path[-1].end),
                "hop_count": len(path), "steps": [
                    {**self._encode_fact(step.fact, entities, refs), "direction": "reverse" if step.reverse else "forward"}
                    for step in path
                ]}

    def _encode_proof(self, proof: Proof, entities: set[NodeId], refs: set[str]) -> Record:
        return {"hop_count": len(proof), "premises": [self._encode_fact(fact, entities, refs) for fact in proof]}

    def _encode_inference(self, inference: Inference, entities: set[NodeId], refs: set[str]) -> Record:
        entities.update(inference.arguments)
        return {"rule_id": inference.rule_id, "predicate": inference.predicate,
                "arguments": [encode_id(key) for key in inference.arguments],
                "proofs": [self._encode_proof(proof, entities, refs) for proof in inference.proofs],
                "alternative_proofs": [
                    self._encode_proof(proof, entities, refs) for proof in inference.alternative_proofs
                ], "limitations": list(inference.limitations)}

    def _render(self, query_id: str, title: str, parameters: Record, keys: Record,
                matches: list[Match], scope: Record) -> Record:
        entities = set(keys.values())
        refs: set[str] = set()
        rows = []
        for match in matches:
            entities.update(match.entities.values())
            rows.append({
                "entities": {role: encode_id(key) for role, key in match.entities.items()},
                "paths": [self._encode_path(role, path, entities, refs) for role, path in match.paths],
                "inferences": [self._encode_inference(inference, entities, refs) for inference in match.inferences],
                **match.details,
            })
        catalogue = []
        for key in sorted(entities, key=key_order):
            evidence = sorted(self._graph.nodes[key]["evidence"])
            refs.update(evidence)
            catalogue.append({**self._entity(key), "evidence": evidence})
        registry = self._graph.graph["evidence"]
        require(all(ref in registry for ref in refs), "Missing query provenance record")
        limitations = [SNAPSHOT_LIMIT]
        if query_id in ("Q10", "Q11", "Q12", "Q13"):
            limitations.append(METHOD_LIMIT)
        if query_id == "Q10":
            limitations.append("Authorship records give publication credit. They do not attribute the procedure to an author.")
        if query_id == "Q6":
            limitations.append("External works terminate traversal because their references were not collected.")
        if query_id == "Q9":
            limitations.append("Scoped keyword observations do not establish shared keyword identity.")
        if scope["truncated"]:
            limitations.append("The search hit a bound. Additional matches may exist outside this page.")
        return {
            "query_id": query_id, "title": title, "parameters": parameters, "result_count": len(rows),
            "schema_version": self._graph.graph["schema_version"], "snapshot": self._graph.graph["snapshot"].copy(),
            "matches": rows, "entities": catalogue, "provenance": {ref: copy.deepcopy(registry[ref]) for ref in sorted(refs)},
            "search": scope, "limitations": limitations,
            "method_usage_coverage": {"collected_articles": self._collected, "articles_with_accepted_usage": self._usage_papers},
            "validation": {"status": "passed", "paths_verified": sum(len(row["paths"]) for row in rows),
                           "inference_proofs_verified": sum(
                               len(i.proofs) + len(i.alternative_proofs) for match in matches for i in match.inferences
                           )},
        }

    def _papers_under(self, search: Search, category: NodeId) -> Iterator[Match]:
        levels = 2 if self._graph.nodes[category]["kind"] == "Field" else 3
        for incoming in search.follow(category, *("<PART_OF",) * levels, "<HAS_TOPIC"):
            path = _reverse(incoming)
            paper, topic = path[0].start, path[0].end
            yield Match({"paper": paper, "topic": topic, "category": category}, (("taxonomy", path),),
                        (self._infer("R4", (paper, category), path),))

    def _affiliated_papers(
        self, search: Search, author: NodeId, institution: NodeId, method: NodeId | None = None,
        topic: NodeId | None = None,
    ) -> Iterator[Match]:
        for credit in search.follow(author, "<HAS_AUTHOR", "<HAS_AUTHORSHIP"):
            authorship, paper = credit[0].end, credit[-1].end
            affiliation = search.edge(authorship, "HAS_AFFILIATION", institution)
            if affiliation is None:
                continue
            entities = {"paper": paper, "author": author, "authorship": authorship, "institution": institution}
            credit_path = _reverse(credit)
            affiliation_path = (credit_path[0], affiliation)
            paths = [("credit", credit_path), ("author_affiliation", (credit[0], affiliation))]
            if method is not None:
                usage = search.edge(paper, "USES_METHOD", method)
                if usage is None:
                    continue
                entities["method"] = method
                paths.append(("method_usage", (usage,)))
            if topic is not None:
                assignment = search.edge(paper, "HAS_TOPIC", topic)
                if assignment is None:
                    continue
                entities["topic"] = topic
                paths.append(("topic", (assignment,)))
            yield Match(entities, tuple(paths), (
                self._infer("R5", (paper, author), credit_path),
                self._infer("R7", (institution, paper), affiliation_path),
            ))

    def _topic_institutions(self, search: Search, topic: NodeId) -> Iterator[Match]:
        for path in search.follow(topic, "<HAS_TOPIC", "HAS_AUTHORSHIP", "HAS_AFFILIATION"):
            paper, authorship, institution = (step.end for step in path)
            yield Match({"topic": topic, "paper": paper, "authorship": authorship, "institution": institution},
                        (("topic_affiliation", path),), (self._infer("R7", (institution, paper), path[1:]),))

    def _coauthors(self, search: Search, author: NodeId, source: NodeId) -> Iterator[Match]:
        for anchor in search.follow(author, "<HAS_AUTHOR", "<HAS_AUTHORSHIP"):
            paper = anchor[-1].end
            publication = search.edge(paper, "HAS_SOURCE", source)
            if publication is None:
                continue
            for peer in search.follow(paper, "HAS_AUTHORSHIP", "HAS_AUTHOR"):
                coauthor = peer[-1].end
                if coauthor == author:
                    continue
                branches = sorted(((author, _reverse(anchor)), (coauthor, peer)), key=lambda item: key_order(item[0]))
                (first, first_path), (second, second_path) = branches
                inference = self._infer("R8", (first, second, paper), first_path + second_path)
                yield Match({"author": author, "coauthor": coauthor, "paper": paper, "source": source},
                            (("coauthorship", anchor + peer), ("publication_source", (publication,))), (inference,))

    def _shared_references(self, search: Search, paper: NodeId) -> Iterator[Match]:
        for citation in search.steps(paper, "CITES"):
            reference = citation.end
            if self._graph.nodes[reference]["collection_role"] != "external_stub":
                continue
            for peer in search.steps(reference, "<CITES"):
                other = peer.end
                if other == paper:
                    continue
                path = (citation, peer)
                first, second = sorted((paper, other), key=key_order)
                premises = tuple(sorted(path, key=lambda step: key_order(step.fact.source)))
                yield Match({"paper": paper, "other_paper": other, "external_reference": reference},
                            (("shared_reference", path),),
                            (self._infer("R9", (first, second, reference), premises),))

    def _citations(self, work: NodeId, depth: int, edge_limit: int, result_limit: int) -> tuple[list[Match], Record]:
        limits = {"depth": depth, "edge_limit": edge_limit, "result_limit": result_limit}
        result = self._reasoning.citation_reachability(work, **limits)
        verify_citation_result(self._graph, work, result, **limits)
        matches = [
            Match({"seed": work, "target": inference.arguments[1]},
                  (("citation", tuple(TraversalStep(fact) for fact in inference.proofs[0])),), (inference,))
            for inference in result.conclusions
        ]
        return matches, {"examined_steps": result.examined_edges, "stop_reasons": list(result.stop_reasons),
                         "depth_limit": depth, "external_seed": result.external_seed, "canonical_paths_verified": True}

    @staticmethod
    def _topic_chain(search: Search, assignment: TraversalStep) -> PathWitness:
        path = [assignment]
        # Graph validation allows at most one active parent per taxonomy node.
        while parent := next(search.steps(path[-1].end, "PART_OF"), None):
            path.append(parent)
        return tuple(path)

    def _source_coverage(
        self, search: Search, source: NodeId, topic: NodeId | None = None, *, primary_only: bool,
    ) -> Iterator[Match]:
        for link in search.steps(source, "<HAS_SOURCE"):
            paper = link.end
            flags = self._graph.edges[paper, source, "HAS_SOURCE"]
            if primary_only:
                primary = [edge.end for edge in search.steps(paper, "HAS_SOURCE")
                           if self._graph.edges[paper, edge.end, "HAS_SOURCE"].get("is_primary") is True]
                if primary != [source]:
                    continue
            fields = {"source": source, "paper": paper}
            paths = (("publication_source", (link,)),)
            details = {"source_flags": {name: flags[name] for name in ("is_primary", "has_published_location")
                                        if name in flags}}
            has_topics = False
            for assignment in search.steps(paper, "HAS_TOPIC"):
                has_topics = True
                chain = self._topic_chain(search, assignment)
                if topic is not None and all(step.end != topic for step in chain):
                    continue
                inferences = tuple(self._infer("R4", (paper, step.end), chain[:index + 1])
                                   for index, step in enumerate(chain) if index)
                yield Match({**fields, "topic": assignment.end}, (*paths, ("topic_coverage", chain)), inferences, details)
            if not has_topics and topic is None:
                yield Match(fields, paths, details={**details, "topic_status": "unobserved"})

    def _work_instances(self, search: Search, collection_role: str | None = None) -> Iterator[Match]:
        if collection_role != "external_stub":
            for incoming in search.follow(WORK_CLASS, "<IS_A", "<INSTANCE_OF"):
                work, path = incoming[-1].end, _reverse(incoming)
                yield Match({"work": work, "class": WORK_CLASS}, (("membership", path),),
                            (self._infer("R2", (work, WORK_CLASS), path),), {"membership": "inherited"})
        if collection_role != "collected_article":
            for incoming in search.steps(WORK_CLASS, "<INSTANCE_OF"):
                work = incoming.end
                yield Match({"work": work, "class": WORK_CLASS}, (("membership", _reverse((incoming,))),),
                            details={"membership": "direct"})

    @staticmethod
    def _keywords(search: Search, paper: NodeId, keyword: NodeId | None) -> Iterator[TraversalStep]:
        if keyword is None:
            yield from search.steps(paper, "HAS_KEYWORD")
        elif assignment := search.edge(paper, "HAS_KEYWORD", keyword):
            yield assignment

    def _shared_keywords(self, search: Search, paper: NodeId, keyword: NodeId | None = None) -> Iterator[Match]:
        for assignment in self._keywords(search, paper, keyword):
            if not isinstance(assignment.end, str):
                continue
            for peer in search.steps(assignment.end, "<HAS_KEYWORD"):
                if peer.end != paper:
                    yield Match({"paper": paper, "keyword": assignment.end, "other_paper": peer.end},
                                (("shared_keyword", (assignment, peer)),))

    def _method_authors(self, search: Search, method: NodeId) -> Iterator[Match]:
        for usage in search.steps(method, "<USES_METHOD"):
            paper = usage.end
            fields = {"method": method, "paper": paper}
            found = False
            for credit in search.follow(paper, "HAS_AUTHORSHIP", "HAS_AUTHOR"):
                found = True
                author = credit[-1].end
                yield Match({**fields, "author": author, "authorship": credit[0].end},
                            (("usage_and_credit", (usage, *credit)),), (self._infer("R5", (paper, author), credit),))
            if not found:
                yield Match(fields, (("method_usage", (usage,)),), details={"credited_author_status": "unresolved"})

    def _selected_topics(self, search: Search, paper: NodeId, topic: NodeId) -> Iterator[PathWitness]:
        if self._graph.nodes[topic]["kind"] == "ResearchTopic":
            if assignment := search.edge(paper, "HAS_TOPIC", topic):
                yield (assignment,)
            return
        for assignment in search.steps(paper, "HAS_TOPIC"):
            chain = self._topic_chain(search, assignment)
            for index, step in enumerate(chain):
                if step.end == topic:
                    yield chain[:index + 1]

    def _method_institutions(self, search: Search, method: NodeId, topic: NodeId) -> Iterator[Match]:
        for usage in search.steps(method, "<USES_METHOD"):
            paper = usage.end
            topic_paths = tuple(self._selected_topics(search, paper, topic))
            if not topic_paths:
                continue
            indexing = tuple(self._infer("R4", (paper, topic), path) for path in topic_paths if len(path) > 1)
            for affiliation in search.follow(paper, "HAS_AUTHORSHIP", "HAS_AFFILIATION"):
                institution = affiliation[-1].end
                yield Match(
                    {"method": method, "paper": paper, "topic": topic,
                     "authorship": affiliation[0].end, "institution": institution},
                    (("usage_and_affiliation", (usage, *affiliation)),
                     *(("topic", path) for path in topic_paths)),
                    (*indexing, self._infer("R7", (institution, paper), affiliation)),
                )

    def _method_comparison(self, search: Search, method: NodeId, topic: NodeId) -> Iterator[Match]:
        for assignment in search.steps(topic, "<HAS_TOPIC"):
            paper = assignment.end
            paths = [("selected_topic", (assignment,))]
            levels = dict.fromkeys(METHOD_LEVELS, "unobserved")
            for predicate in ("HAS_TOPIC", "HAS_KEYWORD"):
                for descriptor in search.steps(paper, predicate):
                    if mapping := search.edge(descriptor.end, "DESCRIBES_METHOD", method):
                        paths.append(("DESCRIBES_METHOD", (descriptor, mapping)))
                        levels["DESCRIBES_METHOD"] = "supported"
            for predicate in ("MENTIONS_METHOD", "USES_METHOD"):
                if assessment := search.edge(paper, predicate, method):
                    paths.append((predicate, (assessment,)))
                    levels[predicate] = "supported"
            yield Match({"paper": paper, "method": method, "topic": topic}, tuple(paths),
                        details={"evidence_levels": levels,
                                 "usage_status": "verified" if levels["USES_METHOD"] == "supported" else "unknown"})
