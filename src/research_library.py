"""Search and paginate collected articles over a validated read model."""

from copy import deepcopy
from functools import cached_property
from json import dumps
from unicodedata import combining, normalize

from .graph_schema import Record
from .query_engine import QueryInputError
from .research_discovery import ResearchDiscovery

PAGE_SIZE = 10
SORTS = {
    "most-cited": ("citation_count", True), "least-cited": ("citation_count", False),
    "newest": ("publication_year", True), "oldest": ("publication_year", False),
    "title-asc": ("title", False), "title-desc": ("title", True),
}
FACETS = {
    "topic": "topics", "author": "authors", "institution": "institutions",
    "source": "sources", "method": "verified_methods",
}
FILTERS = {*FACETS, "year_from", "year_to", "abstract"}
SEARCH_FIELDS = {
    "Topic": "topics", "Keyword": "keywords", "Author": "authors", "Institution": "institutions",
    "Publication source": "sources", "Verified method use": "verified_methods",
    "Method mention": "method_mentions", "Method descriptor": "method_descriptors",
}


def _search_text(value: str) -> str:
    decomposed = normalize("NFKD", value.casefold())
    return " ".join("".join(char for char in decomposed if not combining(char)).split())


def _facet_value(entity: Record) -> str:
    key = entity["key"]
    if isinstance(key, str):
        return key
    # The browser uses JSON.stringify for structured canonical identifiers.
    return dumps(key, ensure_ascii=False, separators=(",", ":"))


def _entities(paper: Record, field: str) -> list[Record]:
    if field == "sources":
        return [row["entity"] for row in paper[field]]
    return paper[field]


class ResearchLibrary:
    """Cache a small snapshot-backed article index for local discovery."""

    def __init__(self, discovery: ResearchDiscovery) -> None:
        self.discovery = discovery

    @cached_property
    def _index(self) -> tuple[list[Record], Record, list[tuple[str, str, str]]]:
        articles = []
        facet_catalogue: dict[str, dict] = {key: {} for key in FACETS}
        candidates = set()
        years = set()
        for paper in self.discovery.library_previews():
            labels = {("Paper title", paper["label"])}
            if paper["publication_year"] is not None:
                years.add(paper["publication_year"])
                labels.add(("Publication year", str(paper["publication_year"])))
            if paper["doi"]:
                labels.add(("DOI", paper["doi"]))
            for kind, field in SEARCH_FIELDS.items():
                labels.update((kind, entity["label"]) for entity in _entities(paper, field) if entity["label"])
            terms = {_search_text(label) for _, label in labels if label}
            candidates.update((kind, label, _search_text(label)) for kind, label in labels if label)
            matches = {}
            for facet, field in FACETS.items():
                entities = {_facet_value(entity): entity["label"] for entity in _entities(paper, field)}
                matches[facet] = entities.keys()
                for value, label in entities.items():
                    if label:
                        option = facet_catalogue[facet].setdefault(value, {"value": value, "label": label, "count": 0})
                        option["count"] += 1
            preview = {key: value for key, value in paper.items() if key not in {"keywords", "institutions", "sources"}}
            preferred = next((source for source in paper["sources"] if source["primary"]), None)
            available = preferred or next(iter(paper["sources"]), None)
            preview["publication_source"] = available["entity"]["label"] if available else None
            articles.append({"terms": terms, "facets": matches, "paper": preview,
                             "title": _search_text(paper["label"] or ""), "id": paper["key"]})
        options = {key: sorted(items.values(), key=lambda row: (_search_text(row["label"]), row["value"]))
                   for key, items in facet_catalogue.items()}
        return articles, {"facets": options, "years": sorted(years, reverse=True)}, sorted(candidates)

    def options(self) -> Record:
        """Return the available snapshot filter values and distinct article counts."""
        articles, options, _ = self._index
        return {**deepcopy(options), "available": len(articles)}

    @staticmethod
    def _terms(q: object) -> list[str]:
        if not isinstance(q, str) or len(q) > 240:
            raise QueryInputError("Enter up to 240 characters of search text")
        return _search_text(q).split()

    def suggestions(self, q: str = "") -> Record:
        """Suggest matching labels from collected article metadata and reviewed methods."""
        terms = self._terms(q)
        if not terms:
            return {"suggestions": []}
        hits = [(not value.startswith(" ".join(terms)), len(value), value, kind, label)
                for kind, label, value in self._index[2] if all(term in value for term in terms)]
        return {"suggestions": [{"kind": kind, "label": label} for *_, kind, label in sorted(hits)[:8]]}

    def search(self, q: str = "", filters: Record | None = None, sort: str = "most-cited", page: int = 1) -> Record:
        """Return a bounded page using combined facets and stable sorting."""
        terms = self._terms(q)
        if not isinstance(sort, str) or sort not in SORTS:
            raise QueryInputError("Choose an available library sort order")
        if type(page) is not int or page < 1:
            raise QueryInputError("Page must be a positive integer")
        if filters is None:
            filters = {}
        if not isinstance(filters, dict) or filters.keys() - FILTERS:
            raise QueryInputError("Choose filters from the library controls")
        articles, options, _ = self._index
        filters_by_entity = {key: value for key, value in filters.items() if key in FACETS}
        for key, value in filters_by_entity.items():
            if not isinstance(value, str) or not any(row["value"] == value for row in options["facets"][key]):
                raise QueryInputError(f"Choose an available {key} filter")
        first, last = filters.get("year_from", 1), filters.get("year_to", 9999)
        if any(type(year) is not int or not 1 <= year <= 9999 for year in (first, last)) or first > last:
            raise QueryInputError("Choose a valid publication year range with the starting year first")
        abstract = filters.get("abstract")
        if "abstract" in filters and abstract not in ("available", "unavailable", "withheld"):
            raise QueryInputError("Choose an available abstract filter")
        year_filter = "year_from" in filters or "year_to" in filters

        def matches(item: Record) -> bool:
            paper = item["paper"]
            year = paper["publication_year"]
            return (all(any(term in field for field in item["terms"]) for term in terms)
                    and all(value in item["facets"][key] for key, value in filters_by_entity.items())
                    and (not year_filter or year is not None and first <= year <= last)
                    and (abstract is None or paper["abstract_status"] == abstract))

        ordered = sorted((item for item in articles if matches(item)), key=lambda item: (item["title"], item["id"]))
        field, descending = SORTS[sort]
        if field == "title":
            ordered.sort(key=lambda item: item["title"], reverse=descending)
        else:
            known = [item for item in ordered if item["paper"][field] is not None]
            missing = [item for item in ordered if item["paper"][field] is None]
            ordered = sorted(known, key=lambda item: item["paper"][field], reverse=descending) + missing
        pages = (len(ordered) + PAGE_SIZE - 1) // PAGE_SIZE
        page = min(page, max(1, pages))
        start = (page - 1) * PAGE_SIZE
        return {"available": len(articles), "matching": len(ordered), "page": page, "pages": pages, "page_size": PAGE_SIZE,
                "papers": [deepcopy(item["paper"]) for item in ordered[start:start + PAGE_SIZE]]}
