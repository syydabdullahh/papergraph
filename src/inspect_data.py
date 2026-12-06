
import json
from pathlib import Path

data_path = Path(__file__).resolve().parent.parent / "data" / "raw_papers.json"

with open(data_path, "r", encoding="utf-8") as file:
    papers = json.load(file)

paper_ids = set()
authors = set()
institutions = set()
topics = set()
keywords = set()
years = []

duplicates = 0
missing_titles = 0
missing_authors = 0
missing_dois = 0
missing_institutions = 0

for paper in papers:

    paper_id = paper["id"]

    if paper_id in paper_ids:
        duplicates += 1

    paper_ids.add(paper_id)

    if not paper.get("title"):
        missing_titles += 1

    if not paper.get("doi"):
        missing_dois += 1

    if not paper.get("authorships"):
        missing_authors += 1

    if paper.get("publication_year"):
        years.append(paper["publication_year"])

    has_institution = False

    for authorship in paper.get("authorships", []):
        author_id = authorship["author"].get("id")

        if author_id:
            authors.add(author_id)

        for institution in authorship.get("institutions", []):
            has_institution = True

            if institution.get("id"):
                institutions.add(institution["id"])

    if not has_institution:
        missing_institutions += 1

    for topic in paper.get("topics", []):
        if topic.get("id"):
            topics.add(topic["id"])

    for keyword in paper.get("keywords", []):
        if keyword.get("display_name"):
            keywords.add(keyword["display_name"].strip().lower())

print("=" * 50)
print("DATASET INSPECTION REPORT")
print("=" * 50)

print("Total Research Papers:", len(papers))
print("Unique Research Papers:", len(paper_ids))
print("Duplicate Records:", duplicates)
print("Unique Authors:", len(authors))
print("Unique Institutions:", len(institutions))
print("Unique Research Topics:", len(topics))
print("Unique Keywords:", len(keywords))

print("\nMissing Information:")
print("Papers Without Titles:", missing_titles)
print("Papers Without Authors:", missing_authors)
print("Papers Without DOI:", missing_dois)
print("Papers Without Institutions:", missing_institutions)

if years:
    print("\nPublication Year Range:", min(years), "to", max(years))

print("=" * 50)
print("Dataset inspection completed.")
