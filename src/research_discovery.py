"""Read models for PaperGraph profiles, analytics and evidence navigation."""

from collections import Counter, defaultdict
from copy import deepcopy
from functools import cached_property
from urllib.parse import urlsplit

from .graph_explorer import GraphExplorer
from .graph_schema import NodeId, Record, decode_id, direct_type, encode_id
from .knowledge_graph import entries, key_order, parse_json, sha256_bytes
from .method_evidence import RAW_PATH
from .query_engine import EntityNotFoundError

METHOD_PREDICATES = ("USES_METHOD", "MENTIONS_METHOD", "DESCRIBES_METHOD")


def _publication_url(value: object) -> str | None:
    if isinstance(value, str) and value and not any(char.isspace() or ord(char) < 32 for char in value):
        try:
            url = urlsplit(value)
            if url.scheme in {"http", "https"} and url.hostname and url.username is None and url.password is None:
                return value
        except ValueError:
            pass
    return None


def recover_abstract(value: object) -> str | None:
    """Join OpenAlex words by position where the complete sequence is available."""
    if not isinstance(value, dict) or not value:
        return None
    words = {}
    for word, positions in value.items():
        if not isinstance(word, str) or not word.strip() or not isinstance(positions, list) or not positions:
            return None
        for index in positions:
            if type(index) is not int or index < 0 or index in words:
                return None
            words[index] = word
    if set(words) != set(range(len(words))):
        return None
    return " ".join(words[index] for index in range(len(words)))


class ResearchDiscovery:
    """Read the same validated graph as the Explorer and the protected abstract snapshot."""

    def __init__(self, explorer: GraphExplorer) -> None:
        self.explorer = explorer
        self.graph = explorer.graph
        explorer.assert_current()
        self.abstracts = {}
        self.withheld_abstracts = set()
        self.publication_urls = defaultdict(list)
        if explorer.raw_path is None:
            return
        raw_bytes = explorer.raw_path.read_bytes()
        checksum = sha256_bytes(raw_bytes)
        for index, record in enumerate(entries(parse_json(raw_bytes, RAW_PATH), RAW_PATH)):
            if not isinstance(record, dict) or not isinstance(record.get("id"), str):
                continue
            work = record["id"]
            for location in (record.get("primary_location"), record.get("best_oa_location")):
                if isinstance(location, dict) and (url := _publication_url(location.get("landing_page_url"))):
                    self.publication_urls[work].append(url)
                    break
            if record.get("abstract_withheld") is True:
                self.withheld_abstracts.add(work)
            elif work not in self.withheld_abstracts and (text := recover_abstract(record.get("abstract_inverted_index"))):
                self.abstracts.setdefault(work, []).append({
                    "text": text, "path": RAW_PATH, "locator": f"/{index}/abstract_inverted_index",
                    "sha256": checksum,
                })
        explorer.assert_current()

    def _entity(self, key: NodeId) -> Record:
        attrs = self.graph.nodes[key]
        label = next((attrs[name] for name in ("title", "name", "preferred_label", "normalized_name", "label", "observed_name")
                      if attrs.get(name)), None)
        return {"key": encode_id(key), "kind": direct_type(attrs), "label": label}

    def _link(self, source: NodeId, target: NodeId, predicate: str, *, incoming: bool = False) -> Record:
        attrs = self.graph.edges[source, target, predicate]
        return {"entity": self._entity(source if incoming else target),
                "edge": [encode_id(source), predicate, encode_id(target)],
                "primary": attrs.get("is_primary"), "published_location": attrs.get("has_published_location")}

    def _out(self, key: NodeId, predicate: str) -> list[NodeId]:
        return sorted((target for _, target, label in self.graph.out_edges(key, keys=True) if label == predicate), key=key_order)

    def _out_links(self, key: NodeId, predicate: str) -> list[Record]:
        return [self._link(key, target, predicate) for target in self._out(key, predicate)]

    def _related(self, paper: NodeId, topics: list[NodeId]) -> list[Record]:
        shared = defaultdict(list)
        for topic in topics:
            for source, _, predicate in self.graph.in_edges(topic, keys=True):
                if source != paper and predicate == "HAS_TOPIC":
                    shared[source].append(self._entity(topic))
        ordered = sorted(shared, key=lambda key: (-len(shared[key]), key_order(key)))
        return [{"paper": self._entity(key), "topics": shared[key]} for key in ordered[:8]]

    def _authorships(self, key: NodeId) -> list[Record]:
        authorships = []
        credits = sorted(self._out(key, "HAS_AUTHORSHIP"), key=lambda credit: self.graph.nodes[credit]["row_index"])
        for credit in credits:
            authors = self._out(credit, "HAS_AUTHOR")
            authorships.append({"credit": self._entity(credit), "credit_edge": [encode_id(key), "HAS_AUTHORSHIP", encode_id(credit)],
                                "author": self._entity(authors[0]) if authors else None,
                                "affiliations": self._out_links(credit, "HAS_AFFILIATION")})
        return authorships

    def _descriptors(self, key: NodeId) -> list[Record]:
        return [{**self._link(concept, method, "DESCRIBES_METHOD"), "from": self._entity(concept)}
                for predicate in ("HAS_TOPIC", "HAS_KEYWORD") for concept in self._out(key, predicate)
                for method in self._out(concept, "DESCRIBES_METHOD")]

    def _abstract(self, key: NodeId) -> Record | None:
        abstracts = self.abstracts.get(key, [])
        return abstracts[0] if len(abstracts) == 1 and key not in self.withheld_abstracts else None

    def _abstract_status(self, key: NodeId, abstract: Record | None) -> str:
        if key in self.withheld_abstracts:
            return "withheld"
        return "available" if abstract else "unavailable"

    def profile(self, node: object) -> Record:
        """Build a paper profile with publication-specific credit and directed edge keys."""
        key = decode_id(node)
        if key not in self.graph or direct_type(self.graph.nodes[key]) != "ResearchPaper":
            raise EntityNotFoundError("This work does not have a collected research paper profile")
        paper = self.explorer.inspect(node=node)
        incoming = [self._link(source, key, "CITES", incoming=True)
                    for source, _, predicate in sorted(self.graph.in_edges(key, keys=True), key=lambda edge: key_order(edge[0]))
                    if predicate == "CITES"]
        abstract = self._abstract(key)
        return {"paper": paper, "abstract": abstract, "abstract_status": self._abstract_status(key, abstract),
                "authorships": self._authorships(key),
                "sources": self._out_links(key, "HAS_SOURCE"), "topics": self._out_links(key, "HAS_TOPIC"),
                "keywords": self._out_links(key, "HAS_KEYWORD"), "methods": self._out_links(key, "USES_METHOD"),
                "mentions": self._out_links(key, "MENTIONS_METHOD"), "descriptors": self._descriptors(key),
                "references": self._out_links(key, "CITES"), "incoming": incoming,
                "related": self._related(key, self._out(key, "HAS_TOPIC"))}

    def library_previews(self) -> list[Record]:
        """Project collected articles with the same credit, abstract and evidence as profiles."""
        previews = []
        for key, attrs in self.graph.nodes(data=True):
            if direct_type(attrs) != "ResearchPaper":
                continue
            credits = self._authorships(key)
            abstract = self._abstract(key)
            text = abstract["text"] if abstract else None
            if text and len(text) > 300:
                text = text[:300].rsplit(" ", 1)[0].rstrip() + "…"
            urls = self.publication_urls.get(key, [])
            sources = self._out_links(key, "HAS_SOURCE")
            doi = attrs.get("doi")
            previews.append({
                **self._entity(key), "publication_year": attrs.get("publication_year"),
                "citation_count": attrs.get("cited_by_count"), "doi": doi,
                "authors": [credit["author"] or credit["credit"] for credit in credits],
                "institutions": [link["entity"] for credit in credits for link in credit["affiliations"]],
                "sources": sources, "topics": [self._entity(topic) for topic in self._out(key, "HAS_TOPIC")],
                "keywords": [self._entity(keyword) for keyword in self._out(key, "HAS_KEYWORD")],
                "verified_methods": [link["entity"] for link in self._out_links(key, "USES_METHOD")],
                "method_mentions": [link["entity"] for link in self._out_links(key, "MENTIONS_METHOD")],
                "method_descriptors": [link["entity"] for link in self._descriptors(key)],
                "abstract_preview": text, "abstract_status": self._abstract_status(key, abstract),
                "original_url": _publication_url(doi) or (urls[0] if len(urls) == 1 else None),
            })
        return previews

    def analytics(self) -> Record:
        """Count observed facts, with each participant counted once per collected paper."""
        return deepcopy(self._analytics_snapshot)

    @cached_property
    def _analytics_snapshot(self) -> Record:
        """Calculate counts once for this server's validated graph."""
        papers = {key for key, attrs in self.graph.nodes(data=True) if direct_type(attrs) == "ResearchPaper"}
        years, topics, authors, institutions, citations = (Counter() for _ in range(5))
        for paper in papers:
            attrs = self.graph.nodes[paper]
            years[attrs.get("publication_year")] += 1
            topics.update(self._out(paper, "HAS_TOPIC"))
            credits = self._out(paper, "HAS_AUTHORSHIP")
            authors.update({author for credit in credits for author in self._out(credit, "HAS_AUTHOR")})
            institutions.update({institution for credit in credits for institution in self._out(credit, "HAS_AFFILIATION")})
            citations.update("collected" if target in papers else "external" for target in self._out(paper, "CITES"))
        counts = self.explorer.bootstrap()
        predicates = {item["name"]: item["count"] for item in counts["predicates"]}

        def participation(counter: Counter) -> list[Record]:
            keys = sorted(counter, key=lambda key: (-counter[key], key_order(key)))
            return [{**self._entity(key), "count": counter[key]} for key in keys]

        return {"snapshot": counts["snapshot"], "collected": len(papers),
                "years": [{"year": year, "count": years[year]} for year in sorted(year for year in years if year is not None)],
                "unknown_year": years[None], "topics": participation(topics), "authors": participation(authors),
                "institutions": participation(institutions), "citations": {key: citations[key] for key in ("collected", "external")},
                "entities": counts["kinds"], "relationships": counts["predicates"],
                "method_papers": counts["graph_totals"]["method_usage"],
                "method_relationships": [{"name": name, "count": predicates[name]} for name in METHOD_PREDICATES]}

    def evidence_examples(self) -> Record:
        """Index approved graph relationships without promoting mentions or descriptors."""
        links = []
        for source, target, predicate in sorted(self.graph.edges(keys=True), key=lambda fact: (
            fact[2], key_order(fact[0]), key_order(fact[1]),
        )):
            if predicate in METHOD_PREDICATES:
                links.append({**self._link(source, target, predicate), "from": self._entity(source)})
        return {"methods": links}
