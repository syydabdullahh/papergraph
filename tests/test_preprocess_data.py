"""Regression tests for local OpenAlex preprocessing and its command-line entry point."""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch

from src import preprocess_data

OPENALEX = "https://openalex.org/"


def article(work_id: str = "W1", **fields: Any) -> dict[str, Any]:
    return {"id": work_id, "title": "Example paper", "type": "article", **fields}


def entity(identifier: str, name: str) -> dict[str, str]:
    return {"id": identifier, "display_name": name}


class PreprocessTests(unittest.TestCase):
    def test_valid_article(self) -> None:
        location = {
            "source": {**entity("S1", "Journal"), "type": "journal", "issn": ["1234-5678"]},
            "is_published": True,
        }
        raw = article(
            title="  Example paper  ",
            publication_year=2024,
            cited_by_count=0,
            doi="https://doi.org/10.1234/example",
            primary_location=location,
        )
        papers, report = preprocess_data.preprocess([raw])

        self.assertEqual(papers, [{
            "id": OPENALEX + "W1",
            "title": "Example paper",
            "type": "article",
            "doi": "https://doi.org/10.1234/example",
            "publication_year": 2024,
            "cited_by_count": 0,
            "authors": [],
            "topics": [],
            "keywords": [],
            "referenced_work_ids": [],
            "publication_sources": [{
                "id": OPENALEX + "S1",
                "name": "Journal",
                "type": "journal",
                "issn_l": None,
                "issns": ["1234-5678"],
                "is_primary": True,
                "has_published_location": True,
            }],
        }])
        self.assertEqual(report["validation"]["status"], "passed")
        self.assertEqual(report["validation"]["records_passed"], 1)

    def test_duplicate_paper_ids_fill_gaps_and_merge_links(self) -> None:
        papers, report = preprocess_data.preprocess([
            article(title=None, referenced_works=["W2"]),
            article(OPENALEX + "W1", title="Recovered title", referenced_works=["W3"]),
        ])

        self.assertEqual(len(papers), 1)
        self.assertEqual(papers[0]["title"], "Recovered title")
        self.assertEqual(papers[0]["referenced_work_ids"], [OPENALEX + "W2", OPENALEX + "W3"])
        self.assertEqual(report["record_counts"]["duplicate_paper_records_merged"], 1)
        self.assertEqual(report["record_counts"]["rejected"], 0)

    def test_duplicate_nested_relationships(self) -> None:
        institution = entity("I1", "Institute")
        first_author = {"author": entity("A1", "Author"), "institutions": [institution]}
        second_author = {"author": entity(OPENALEX + "A1", "Author"), "institutions": [institution]}
        topic = entity("T1", "Topic")
        keyword = entity("keywords/learning", "Learning")
        source = entity("S1", "Journal")
        primary = {"source": source, "is_published": False}
        other_location = {"source": source, "is_published": True}
        papers, report = preprocess_data.preprocess([article(
            authorships=[first_author, second_author],
            topics=[topic, topic],
            keywords=[keyword, keyword],
            referenced_works=["W2", OPENALEX + "W2"],
            primary_location=primary,
            locations=[primary, other_location],
        )])

        cleaned = papers[0]
        self.assertEqual(len(cleaned["authors"]), 1)
        self.assertEqual(len(cleaned["authors"][0]["institutions"]), 1)
        self.assertEqual(len(cleaned["publication_sources"]), 1)
        self.assertTrue(cleaned["publication_sources"][0]["is_primary"])
        self.assertTrue(cleaned["publication_sources"][0]["has_published_location"])
        counts = report["duplicate_relationships_merged"]
        self.assertEqual(counts, dict.fromkeys(counts, 1))
        self.assertEqual(report["metadata_conflicts"]["count"], 0)

    def test_missing_doi_is_optional(self) -> None:
        papers, report = preprocess_data.preprocess([article(), article("W2", doi="  ")])

        self.assertEqual([paper["doi"] for paper in papers], [None, None])
        self.assertEqual(report["missing_information"]["papers_without"]["doi"], 2)
        self.assertEqual(report["malformed_dois"], [])

    def test_malformed_doi_is_reported_and_papers_are_retained(self) -> None:
        malformed = ["https://doi.org/10.1234/", "10.1234/has spaces", 123]
        papers, report = preprocess_data.preprocess([
            article(f"W{row}", doi=value) for row, value in enumerate(malformed, start=1)
        ])

        self.assertEqual([paper["doi"] for paper in papers], [None] * 3)
        self.assertEqual(report["malformed_values_removed"]["doi"], 3)
        self.assertEqual(report["malformed_dois"], [
            {"paper_id": OPENALEX + f"W{row}", "input_row": row, "value": value}
            for row, value in enumerate(malformed, start=1)
        ])
        self.assertEqual(report["validation"]["status"], "passed")

    def test_valid_doi_survives_a_malformed_duplicate(self) -> None:
        papers, report = preprocess_data.preprocess([
            article(doi="bad DOI"),
            article(doi="10.1234/valid"),
        ])

        self.assertEqual(papers[0]["doi"], "10.1234/valid")
        self.assertEqual(report["malformed_values_removed"]["doi"], 1)
        self.assertEqual(report["metadata_conflicts"]["count"], 0)

    def test_missing_institution_information(self) -> None:
        papers, report = preprocess_data.preprocess([article(
            authorships=[{"author": entity("A1", "Author"), "institutions": None}],
        )])

        self.assertEqual(papers[0]["authors"][0]["institutions"], [])
        self.assertEqual(report["missing_information"]["papers_without"]["institutions"], 1)
        self.assertEqual(report["missing_information"]["authorships_without_institutions"], 1)

    def test_authors_without_ids_remain_separate(self) -> None:
        papers, report = preprocess_data.preprocess([article(authorships=[
            {"author": {"display_name": "Same name"}, "institutions": [entity("I1", "Lab One")]},
            {"raw_author_name": "Same name", "institutions": [entity("I2", "Lab Two")]},
        ])])

        self.assertEqual(papers[0]["authors"], [
            {"id": None, "name": "Same name", "institutions": [
                {"id": OPENALEX + "I1", "name": "Lab One"},
            ]},
            {"id": None, "name": "Same name", "institutions": [
                {"id": OPENALEX + "I2", "name": "Lab Two"},
            ]},
        ])
        self.assertEqual(report["missing_information"]["authorships_without_author_id"], 2)

    def test_affiliations_belong_to_each_author_on_each_paper(self) -> None:
        author = entity("A1", "Same name")
        papers, _ = preprocess_data.preprocess([
            article(authorships=[
                {"author": author, "institutions": [entity("I1", "First Institute")]},
                {"author": entity("A2", "Same name"), "institutions": [entity("I2", "Second Institute")]},
            ]),
            article("W2", authorships=[
                {"author": author, "affiliations": [{"institution_ids": ["I3"]}]},
            ]),
        ])

        affiliation_ids = [
            {a["id"]: [i["id"] for i in a["institutions"]] for a in paper["authors"]}
            for paper in papers
        ]
        self.assertEqual(affiliation_ids, [
            {OPENALEX + "A1": [OPENALEX + "I1"], OPENALEX + "A2": [OPENALEX + "I2"]},
            {OPENALEX + "A1": [OPENALEX + "I3"]},
        ])

    def test_invalid_work_ids_are_rejected(self) -> None:
        papers, report = preprocess_data.preprocess([
            article("A1"), article("https://example.org/W2"), article("W\u0663"), article("W4"),
        ])

        self.assertEqual([paper["id"] for paper in papers], [OPENALEX + "W4"])
        self.assertEqual(report["validation"]["rejected_records"], [
            {"input_row": row, "issues": ["invalid_or_missing_work_id"]}
            for row in range(1, 4)
        ])

    def test_invalid_nested_ids_do_not_discard_the_paper(self) -> None:
        papers, report = preprocess_data.preprocess([article(
            authorships=[{"author": entity("I1", "Author")}],
            referenced_works=["https://example.org/W9", "W8"],
        )])

        self.assertIsNone(papers[0]["authors"][0]["id"])
        self.assertEqual(papers[0]["referenced_work_ids"], [OPENALEX + "W8"])
        self.assertEqual(report["malformed_values_removed"]["reference_ids"], 1)

    def test_keyword_normalization_keeps_ids_and_deduplicates_idless_labels(self) -> None:
        papers, _ = preprocess_data.preprocess([article(keywords=[
            entity("keywords/cafe", "  CAFE\u0301\tScience  "),
            {"display_name": "  STRAẞE  Learning "},
            {"display_name": "strasse learning"},
        ])])

        self.assertEqual(papers[0]["keywords"], [
            {"id": OPENALEX + "keywords/cafe", "name": "café science"},
            {"id": None, "name": "strasse learning"},
        ])

    def test_internal_and_external_references_are_preserved(self) -> None:
        papers, report = preprocess_data.preprocess([
            article(referenced_works=["W2", "W999"]),
            article("W2", referenced_works=["W1"]),
        ])

        self.assertEqual(papers[0]["referenced_work_ids"], [OPENALEX + "W2", OPENALEX + "W999"])
        self.assertEqual(papers[1]["referenced_work_ids"], [OPENALEX + "W1"])
        counts = report["relationship_counts"]
        self.assertEqual(counts["references_inside_collection"], 2)
        self.assertEqual(counts["references_outside_collection"], 1)

    def test_topic_hierarchy_is_preserved(self) -> None:
        topic = {
            **entity("T1", "Research topic"),
            "subfield": entity("subfields/1702", "Artificial Intelligence"),
            "field": entity("fields/17", "Computer Science"),
            "domain": entity("domains/3", "Physical Sciences"),
        }
        papers, _ = preprocess_data.preprocess([article(topics=[topic])])

        self.assertEqual(papers[0]["topics"], [{
            "id": OPENALEX + "T1",
            "name": "Research topic",
            "subfield": {"id": OPENALEX + "subfields/1702", "name": "Artificial Intelligence"},
            "field": {"id": OPENALEX + "fields/17", "name": "Computer Science"},
            "domain": {"id": OPENALEX + "domains/3", "name": "Physical Sciences"},
        }])

    def test_conflicting_work_and_author_metadata_are_reported(self) -> None:
        papers, report = preprocess_data.preprocess([
            article(title="First title", authorships=[{"author": entity("A1", "First spelling")}]),
            article(title="Other title", authorships=[{"author": entity("A1", "Other spelling")}]),
        ])

        self.assertEqual(papers[0]["title"], "First title")
        self.assertEqual(papers[0]["authors"][0]["name"], "First spelling")
        self.assertEqual(report["metadata_conflicts"], {"count": 2, "details": [
            {
                "paper_id": OPENALEX + "W1", "entity_type": "work", "entity_id": OPENALEX + "W1",
                "field": "title", "retained_value": "First title", "discarded_value": "Other title",
            },
            {
                "paper_id": OPENALEX + "W1", "entity_type": "author", "entity_id": OPENALEX + "A1",
                "field": "name", "retained_value": "First spelling", "discarded_value": "Other spelling",
            },
        ]})

    def test_conflicting_topic_hierarchies_are_reported(self) -> None:
        topic = {**entity("T1", "Topic"), "subfield": entity("subfields/1702", "AI")}
        duplicate = {**topic, "subfield": entity("subfields/1703", "Other subfield")}
        renamed = {**topic, "subfield": entity("subfields/1702", "Artificial Intelligence")}
        papers, report = preprocess_data.preprocess([article(topics=[topic, duplicate, renamed])])

        self.assertEqual(papers[0]["topics"][0]["subfield"], {
            "id": OPENALEX + "subfields/1702", "name": "AI",
        })
        conflicts = report["metadata_conflicts"]
        self.assertEqual(conflicts["count"], 2)
        hierarchy, name = conflicts["details"]
        self.assertEqual(hierarchy["entity_id"], OPENALEX + "T1")
        self.assertEqual(hierarchy["field"], "subfield")
        self.assertEqual(hierarchy["discarded_value"]["id"], OPENALEX + "subfields/1703")
        self.assertEqual(name["field"], "subfield.name")
        self.assertEqual(name["discarded_value"], "Artificial Intelligence")

    def test_invalid_document_types_are_rejected(self) -> None:
        papers, report = preprocess_data.preprocess([
            article("W2", type="book"), article("W3", type=None), article(),
        ])

        self.assertEqual([paper["id"] for paper in papers], [OPENALEX + "W1"])
        self.assertEqual(report["validation"]["status"], "passed_with_rejections")
        self.assertEqual(report["validation"]["rejected_records"], [
            {"id": OPENALEX + work_id, "issues": ["invalid_document_type"]}
            for work_id in ("W2", "W3")
        ])

    def test_article_metadata_takes_priority_over_a_non_article_duplicate(self) -> None:
        papers, report = preprocess_data.preprocess([
            article(type="book", title="Book title"),
            article(title="Article title"),
        ])

        self.assertEqual(papers[0]["type"], "article")
        self.assertEqual(papers[0]["title"], "Article title")
        self.assertIn("type", [item["field"] for item in report["metadata_conflicts"]["details"]])
        self.assertEqual(report["record_counts"]["rejected"], 0)


class PreprocessCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = self.enterContext(TemporaryDirectory())
        self.root = Path(directory)
        self.input_path = self.root / "data" / "raw_papers.json"
        self.input_path.parent.mkdir()
        self.output_path = self.root / "data" / "cleaned_papers.json"
        self.report_path = self.root / "outputs" / "preprocessing_report.json"
        self.enterContext(patch.object(preprocess_data, "ROOT", self.root))
        self.enterContext(redirect_stdout(io.StringIO()))
        self.stderr = self.enterContext(redirect_stderr(io.StringIO()))

    def test_unicode_is_written_to_json_as_utf8(self) -> None:
        self.input_path.write_text(json.dumps([article(authorships=[{
            "author": entity("A1", "李明"),
            "institutions": [entity("I1", "Universität Würzburg")],
        }])]), encoding="utf-8")

        self.assertEqual(preprocess_data.main(), 0)
        output = self.output_path.read_bytes()
        self.assertIn("李明".encode(), output)
        self.assertIn("Universität Würzburg".encode(), output)
        self.assertEqual(json.loads(output)[0]["authors"][0]["name"], "李明")
        self.assertEqual(json.loads(self.report_path.read_bytes())["validation"]["status"], "passed")

    def test_empty_dataset_returns_failure_and_writes_a_report(self) -> None:
        self.input_path.write_text("[]", encoding="utf-8")

        self.assertNotEqual(preprocess_data.main(), 0)
        self.assertIn("no valid research articles", self.stderr.getvalue())
        self.assertEqual(json.loads(self.output_path.read_bytes()), [])
        report = json.loads(self.report_path.read_bytes())
        self.assertEqual(report["validation"]["status"], "failed")
        self.assertEqual(report["validation"]["records_checked"], 0)

    def test_all_invalid_rows_return_failure(self) -> None:
        self.input_path.write_text(json.dumps([article(type="book")]), encoding="utf-8")

        self.assertNotEqual(preprocess_data.main(), 0)
        report = json.loads(self.report_path.read_bytes())
        self.assertEqual(report["record_counts"]["rejected"], 1)
        self.assertEqual(report["validation"]["status"], "failed")

    def test_malformed_json_returns_failure(self) -> None:
        self.input_path.write_text('[{"title":', encoding="utf-8")

        self.assertNotEqual(preprocess_data.main(), 0)
        self.assertIn("Preprocessing failed:", self.stderr.getvalue())
        self.assertFalse(self.output_path.exists())
        self.assertFalse(self.report_path.exists())

    def test_valid_json_of_the_wrong_type_keeps_the_cli_error_handling(self) -> None:
        self.input_path.write_text("{}", encoding="utf-8")

        self.assertEqual(preprocess_data.main(), 1)
        self.assertIn("Preprocessing failed: Expected a JSON array", self.stderr.getvalue())
        self.assertFalse(self.output_path.exists())
        self.assertFalse(self.report_path.exists())

    def test_missing_input_file_returns_failure(self) -> None:
        self.assertNotEqual(preprocess_data.main(), 0)
        self.assertIn("raw_papers.json", self.stderr.getvalue())
        self.assertFalse(self.output_path.exists())
        self.assertFalse(self.report_path.exists())


if __name__ == "__main__":
    unittest.main()
