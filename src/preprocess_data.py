"""Clean the local OpenAlex works snapshot for later knowledge graph construction."""

import json
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

type Record = dict[str, Any]
ROOT = Path(__file__).resolve().parent.parent
OPENALEX = "https://openalex.org/"
ARTICLE_TYPE = "article"
DOI_PATTERN = re.compile(
    r"(?:https?://(?:dx\.)?doi\.org/|doi:\s*)?"
    r"10\.[0-9]{4,}(?:\.[0-9]+)*/[^\s\x00-\x1f\x7f]+",
    re.IGNORECASE,
)
ID_PATTERNS = {
    "work": r"W[0-9]+",
    "author": r"A[0-9]+",
    "institution": r"I[0-9]+",
    "topic": r"T[0-9]+",
    "source": r"S[0-9]+",
    "subfield": r"subfields/[0-9]+",
    "field": r"fields/[0-9]+",
    "domain": r"domains/[0-9]+",
    "keyword": r"keywords/[^/?#\s]+",
}
HIERARCHY = ("subfield", "field", "domain")
RELATIONSHIPS = {
    "authors": "author",
    "topics": "topic",
    "keywords": "keyword",
    "publication_sources": "source",
}


def as_record(value: Any) -> Record:
    return value if isinstance(value, dict) else {}


def as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def clean_text(value: Any) -> str | None:
    return (value.strip() or None) if isinstance(value, str) else None


def openalex_id(value: Any, kind: str) -> str | None:
    """Accept a typed OpenAlex ID or URL and return its canonical URL."""
    text = clean_text(value) or ""
    path = re.sub(r"^https?://openalex\.org/", "", text)
    return OPENALEX + path if re.fullmatch(ID_PATTERNS[kind], path) else None


def entity(raw: Record, kind: str) -> Record | None:
    identifier = openalex_id(raw.get("id"), kind)
    name = clean_text(raw.get("display_name"))
    return {"id": identifier, "name": name} if identifier or name else None


def normalize_keyword(name: str) -> str:
    return unicodedata.normalize("NFC", " ".join(name.split()).casefold())


def clean_authors(raw_authorships: Any) -> list[Record]:
    """Keep institutions on the authorship that supplied them."""
    authors = []
    for item in as_list(raw_authorships):
        authorship = as_record(item)
        raw_author = as_record(authorship.get("author"))
        author_id = openalex_id(raw_author.get("id"), "author")
        name = clean_text(raw_author.get("display_name")) or clean_text(
            authorship.get("raw_author_name")
        )
        if not author_id and not name:
            continue
        institutions = [
            institution
            for raw in as_list(authorship.get("institutions"))
            if (institution := entity(as_record(raw), "institution")) is not None
        ]
        known_ids = {institution["id"] for institution in institutions}
        # Some authorships may supply a matched ID only in the affiliations array.
        for item in as_list(authorship.get("affiliations")):
            for value in as_list(as_record(item).get("institution_ids")):
                identifier = openalex_id(value, "institution")
                if identifier and identifier not in known_ids:
                    institutions.append({"id": identifier, "name": None})
                    known_ids.add(identifier)
        authors.append({"id": author_id, "name": name, "institutions": institutions})
    return authors


def clean_sources(paper: Record) -> list[Record]:
    """Keep distinct sources and indicate their role on this work."""
    primary = as_record(paper.get("primary_location"))
    locations = as_list(paper.get("locations")).copy()
    for location in (primary, as_record(paper.get("best_oa_location"))):
        if location and location not in locations:
            locations.append(location)

    sources = []
    for item in locations:
        location = as_record(item)
        raw_source = as_record(location.get("source"))
        source = entity(raw_source, "source")
        if source is None:
            raw_name = clean_text(location.get("raw_source_name"))
            if not raw_name:
                continue
            source = {"id": None, "name": raw_name}
        source.update(
            type=clean_text(raw_source.get("type")),
            issn_l=clean_text(raw_source.get("issn_l")),
            issns=[issn for value in as_list(raw_source.get("issn")) if (issn := clean_text(value))],
            is_primary=location == primary,
            has_published_location=location.get("is_published") is True,
        )
        sources.append(source)
    return sources


def clean_paper(raw: Record, paper_id: str, malformed: Counter[str]) -> Record:
    """Extract the paper fields and relationships used by the cleaned dataset."""
    topics = []
    for item in as_list(raw.get("topics")):
        raw_topic = as_record(item)
        topic = entity(raw_topic, "topic")
        if topic is not None:
            topic.update({level: entity(as_record(raw_topic.get(level)), level) for level in HIERARCHY})
            topics.append(topic)

    keywords = []
    for item in as_list(raw.get("keywords")):
        keyword = entity(as_record(item), "keyword")
        if keyword is not None:
            if keyword["name"] is not None:
                keyword["name"] = normalize_keyword(keyword["name"])
            keywords.append(keyword)

    references = []
    for value in as_list(raw.get("referenced_works")):
        identifier = openalex_id(value, "work")
        if identifier is None:
            malformed["reference_ids"] += 1
        else:
            references.append(identifier)

    paper = {
        "id": paper_id,
        "title": clean_text(raw.get("title")),
        "type": clean_text(raw.get("type")),
        "doi": clean_text(raw.get("doi")),
        "authors": clean_authors(raw.get("authorships")),
        "topics": topics,
        "keywords": keywords,
        "referenced_work_ids": references,
        "publication_sources": clean_sources(raw),
    }
    for field, minimum in (("publication_year", 1), ("cited_by_count", 0)):
        value = raw.get(field)
        if value is not None and (type(value) is not int or value < minimum):
            malformed[field] += 1
            value = None
        paper[field] = value
    return paper


def merge_metadata(
    existing: Record,
    incoming: Record,
    conflicts: list[Record],
    context: Record,
    field_prefix: str = "",
) -> None:
    """Combine relationships and log disagreements between populated metadata fields."""
    for field, value in incoming.items():
        current = existing.get(field)
        if value is None:
            continue
        if current is None:
            existing[field] = value
        elif isinstance(current, list):
            current.extend(value)
        elif isinstance(current, bool):
            # Source flags describe whether any of the work's locations has the role.
            existing[field] = current or value
        elif (
            isinstance(current, dict)
            and isinstance(value, dict)
            and (not current.get("id") or not value.get("id") or current["id"] == value["id"])
        ):
            merge_metadata(current, value, conflicts, context, field_prefix + field + ".")
        elif current != value:
            conflicts.append(
                {
                    **context,
                    "field": field_prefix + field,
                    "retained_value": current.copy() if isinstance(current, dict) else current,
                    "discarded_value": value.copy() if isinstance(value, dict) else value,
                }
            )


def relationship_key(row: Record, kind: str) -> str | None:
    if row["id"] is not None:
        return row["id"]
    if kind == "keyword" and row["name"] is not None:
        return "name:" + row["name"]
    return None


def deduplicate_entities(
    rows: list[Record],
    kind: str,
    removed: Counter[str],
    count_key: str,
    conflicts: list[Record],
    paper_id: str,
) -> list[Record]:
    """Merge repeated identities while keeping separately listed unresolved entities."""
    unique = []
    by_key: dict[str, Record] = {}
    for row in rows:
        key = relationship_key(row, kind)
        if key is not None and key in by_key:
            merge_metadata(
                by_key[key], row, conflicts,
                {"paper_id": paper_id, "entity_type": kind, "entity_id": row["id"]},
            )
            removed[count_key] += 1
        else:
            unique.append(row)
            if key is not None:
                by_key[key] = row
    return unique


def deduplicate_paper(paper: Record, removed: Counter[str], conflicts: list[Record]) -> None:
    for field, kind in RELATIONSHIPS.items():
        paper[field] = deduplicate_entities(
            paper[field], kind, removed, field, conflicts, paper["id"]
        )
    for author in paper["authors"]:
        author["institutions"] = deduplicate_entities(
            author["institutions"], "institution", removed, "author_institutions",
            conflicts, paper["id"],
        )
    for source in paper["publication_sources"]:
        source["issns"] = list(dict.fromkeys(source["issns"]))
    references = paper["referenced_work_ids"]
    paper["referenced_work_ids"] = list(dict.fromkeys(references))
    removed["referenced_works"] += len(references) - len(paper["referenced_work_ids"])


def validate_entity(row: Record, kind: str) -> bool:
    identifier, name = row["id"], row["name"]
    return (
        (identifier is not None or name is not None)
        and (identifier is None or openalex_id(identifier, kind) == identifier)
        and (name is None or (isinstance(name, str) and clean_text(name) == name))
    )


def validate_entities(rows: list[Record], kind: str) -> bool:
    keys = [key for row in rows if (key := relationship_key(row, kind)) is not None]
    return len(keys) == len(set(keys)) and all(validate_entity(row, kind) for row in rows)


def validate_paper(paper: Record) -> list[str]:
    """Check required fields, optional scalars, and nested relationship identities."""
    issues = []
    if not paper["id"] or openalex_id(paper["id"], "work") != paper["id"]:
        issues.append("invalid_work_id")
    if not paper["title"]:
        issues.append("missing_title")
    if paper["title"] is not None and clean_text(paper["title"]) != paper["title"]:
        issues.append("invalid_title")
    if paper["type"] != ARTICLE_TYPE:
        issues.append("invalid_document_type")
    doi = paper["doi"]
    if doi is not None and (not isinstance(doi, str) or not DOI_PATTERN.fullmatch(doi)):
        issues.append("invalid_doi")
    for field, minimum in (("publication_year", 1), ("cited_by_count", 0)):
        value = paper[field]
        if value is not None and (type(value) is not int or value < minimum):
            issues.append(f"invalid_{field}")
    for field, kind in RELATIONSHIPS.items():
        if not validate_entities(paper[field], kind):
            issues.append(f"invalid_or_duplicate_{field}")
    if any(not validate_entities(author["institutions"], "institution") for author in paper["authors"]):
        issues.append("invalid_or_duplicate_author_institutions")
    if any(
        topic[level] is not None and not validate_entity(topic[level], level)
        for topic in paper["topics"]
        for level in HIERARCHY
    ):
        issues.append("invalid_topic_hierarchy")
    if any(k["name"] is not None and k["name"] != normalize_keyword(k["name"]) for k in paper["keywords"]):
        issues.append("unnormalized_keyword")
    references = paper["referenced_work_ids"]
    if len(references) != len(set(references)) or any(
        openalex_id(ref, "work") != ref for ref in references
    ):
        issues.append("invalid_or_duplicate_references")
    return issues


def unique_count(rows: list[Record], field: str = "id") -> int:
    return len({row[field] for row in rows if row[field] is not None})


def summarize(papers: list[Record]) -> Record:
    """Report coverage and count reference links both inside and outside the collection."""
    fields = ("title", "type", "publication_year", "doi", "cited_by_count")
    missing = {field: sum(paper[field] is None for paper in papers) for field in fields}
    missing.update(
        {field: sum(not paper[field] for paper in papers) for field in (*RELATIONSHIPS, "referenced_work_ids")}
    )
    missing["institutions"] = sum(
        not any(author["institutions"] for author in paper["authors"]) for paper in papers
    )
    missing["primary_source"] = sum(
        not any(source["is_primary"] for source in paper["publication_sources"]) for paper in papers
    )
    authors = [author for paper in papers for author in paper["authors"]]
    institutions = [institution for author in authors for institution in author["institutions"]]
    topics = [topic for paper in papers for topic in paper["topics"]]
    keywords = [keyword for paper in papers for keyword in paper["keywords"]]
    sources = [source for paper in papers for source in paper["publication_sources"]]
    ids = {paper["id"] for paper in papers}
    references = [ref for paper in papers for ref in paper["referenced_work_ids"]]
    external = {ref for ref in references if ref not in ids}
    years = [paper["publication_year"] for paper in papers if paper["publication_year"] is not None]

    return {
        "document_types": dict(Counter(paper["type"] for paper in papers if paper["type"] is not None)),
        "publication_year_range": {"min": min(years, default=None), "max": max(years, default=None)},
        "unique_entities": {
            "authors_by_id": unique_count(authors),
            "institutions_by_id": unique_count(institutions),
            "topics_by_id": unique_count(topics),
            **{f"{level}s_by_id": unique_count([topic[level] for topic in topics if topic[level]]) for level in HIERARCHY},
            "keywords_by_id": unique_count(keywords),
            "keywords_by_normalized_name": unique_count(keywords, "name"),
            "publication_sources_by_id": unique_count(sources),
        },
        "missing_information": {
            "papers_without": missing,
            "authorships_without_author_id": sum(author["id"] is None for author in authors),
            "authorships_without_author_name": sum(author["name"] is None for author in authors),
            "authorships_without_institutions": sum(not author["institutions"] for author in authors),
            "institution_links_without_id": sum(institution["id"] is None for institution in institutions),
            "keyword_links_without_id": sum(keyword["id"] is None for keyword in keywords),
            "topic_links_without": {level: sum(topic[level] is None for topic in topics) for level in HIERARCHY},
        },
        "relationship_counts": {
            "authorships": len(authors),
            "author_institutions": len(institutions),
            "paper_topics": len(topics),
            "paper_keywords": len(keywords),
            "paper_sources": len(sources),
            "references": len(references),
            "references_inside_collection": sum(ref in ids for ref in references),
            "references_outside_collection": sum(ref not in ids for ref in references),
            "distinct_referenced_works": len(set(references)),
            "distinct_referenced_works_outside_collection": len(external),
        },
    }


def preprocess(raw_papers: list[Any]) -> tuple[list[Record], Record]:
    """Merge duplicate work IDs, then retain only records that pass validation."""
    by_id: dict[str, Record] = {}
    rejected = []
    malformed: Counter[str] = Counter()
    malformed_dois: list[Record] = []
    conflicts: list[Record] = []
    duplicate_papers = 0
    duplicate_links: Counter[str] = Counter(
        dict.fromkeys((*RELATIONSHIPS, "author_institutions", "referenced_works"), 0)
    )
    for index, item in enumerate(raw_papers, start=1):
        raw = as_record(item)
        identifier = openalex_id(raw.get("id"), "work")
        if identifier is None:
            rejected.append({"input_row": index, "issues": ["invalid_or_missing_work_id"]})
            continue
        paper = clean_paper(raw, identifier, malformed)
        raw_doi = raw.get("doi")
        doi = paper["doi"]
        if (doi is not None and not DOI_PATTERN.fullmatch(doi)) or (
            raw_doi is not None and not isinstance(raw_doi, str)
        ):
            malformed["doi"] += 1
            malformed_dois.append({"paper_id": identifier, "input_row": index, "value": raw_doi})
            paper["doi"] = None

        if identifier in by_id:
            existing = by_id[identifier]
            if paper["type"] == ARTICLE_TYPE and existing["type"] != ARTICLE_TYPE:
                # Prefer the confirmed article when duplicate rows disagree on type.
                existing, paper = paper, existing
                by_id[identifier] = existing
            merge_metadata(
                existing, paper, conflicts,
                {"paper_id": identifier, "entity_type": "work", "entity_id": identifier},
            )
            duplicate_papers += 1
        else:
            by_id[identifier] = paper

    cleaned = []
    for identifier, paper in by_id.items():
        deduplicate_paper(paper, duplicate_links, conflicts)
        issues = validate_paper(paper)
        if issues:
            rejected.append({"id": identifier, "issues": issues})
        else:
            cleaned.append(paper)

    status = "passed_with_rejections" if rejected else "passed"
    report = {
        "record_counts": {
            "raw": len(raw_papers),
            "cleaned": len(cleaned),
            "duplicate_paper_records_merged": duplicate_papers,
            "rejected": len(rejected),
        },
        "duplicate_relationships_merged": dict(duplicate_links),
        "malformed_values_removed": dict(malformed),
        "malformed_dois": malformed_dois,
        "metadata_conflicts": {"count": len(conflicts), "details": conflicts},
        "validation": {
            "status": status if cleaned else "failed",
            "records_checked": len(raw_papers) - duplicate_papers,
            "records_passed": len(cleaned),
            "records_failed": len(rejected),
            "rejected_records": rejected,
        },
        **summarize(cleaned),
    }
    return cleaned, report


def write_json(path: Path, data: Any) -> None:
    """Replace an output only after writing its full UTF-8 JSON content."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False
        ) as stream:
            temporary_path = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
        temporary_path.replace(path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def main() -> int:
    input_path = ROOT / "data" / "raw_papers.json"
    output_path = ROOT / "data" / "cleaned_papers.json"
    report_path = ROOT / "outputs" / "preprocessing_report.json"
    try:
        raw_papers = json.loads(input_path.read_text(encoding="utf-8"))
        if not isinstance(raw_papers, list):
            raise TypeError("Expected a JSON array of OpenAlex work records.")
        papers, report = preprocess(raw_papers)
        write_json(output_path, papers)
        write_json(report_path, report)
    except (OSError, TypeError, ValueError) as error:
        print(f"Preprocessing failed: {error}", file=sys.stderr)
        return 1

    counts = report["record_counts"]
    print(f"Saved {len(papers)} validated papers from {counts['raw']} raw records.")
    print(f"Merged {counts['duplicate_paper_records_merged']} duplicate papers; rejected {counts['rejected']}.")
    print(f"Cleaned dataset: {output_path}")
    print(f"Preprocessing report: {report_path}")
    if not papers:
        print("Preprocessing failed: no valid research articles remain.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
