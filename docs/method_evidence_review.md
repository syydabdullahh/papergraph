# Step 47 research method evidence review

## Discovery

Run `python -B -m src.method_integration --reviews data/method_review_ledger.json` from the repository using its virtual environment. It reads the raw and cleaned snapshots, the validated baseline graph and the separately supplied approval ledger. The candidate file lists every detected term with its work ID, field, source checksum and exact character span. The evidence report distinguishes abstract withholding from original unavailability and records review and publication outcomes.

An abstract is rendered by ordering the inverted-index tokens by position and inserting one space between them. A gap, duplicate position or invalid token prevents reconstruction. Offsets are zero-based Unicode character positions with an exclusive end, measured in the rendered source. The original abstract spacing is unavailable from the index.

The first review priority is the specific logistic-regression keyword candidate on `https://openalex.org/W2606916050`, at `data/cleaned_papers.json#/30/keywords/18/name`, characters 0–19. This supports reviewing a descriptor mapping. The candidate file gives the exact work IDs and spans for every generic term that needs disambiguation. The report's `papers_requiring_source_collection` list identifies records where source collection is needed for a usage review. A missing candidate leaves the paper's method usage unresolved.

## Vocabulary and reviewer input

Vocabulary 0.3.0 distinguishes the logit link in binary logistic regression from the inverse logistic function. The project owner approved logistic regression, random forest, k-fold cross-validation and principal component analysis. K-means clustering remains proposed. [Current vocabulary](../data/research_method_vocabulary.json) · [Archived vocabulary 0.2.0](../data/research_method_vocabulary_v0.2.0.json)

A curator reviews the definition, aliases, ambiguous terms and scope before changing an entry to `approved`. Provide an `approval` object with a unique `review_id`, `reviewer`, ISO `review_date`, `rationale`, `reference`, `vocabulary_release`, and `content_sha256`. Compute the digest with `vocabulary_content_sha256(release, entry)` from `src.method_integration`. It covers the release and all entry fields except the approval and its status. A change in content or release requires a new approval.

A human reviewer supplies a separate JSON ledger using `--reviews <path>`. Its envelope has `origin: "human_review"` and a `records` array. Entries always have a unique `review_id` and a `status`. The supported states are `unassessed`, `unavailable`, `ambiguous`, `reviewed_insufficient`, `contested`, and `accepted`. The last three require a reviewed assessment with the fields below. The publication command refuses a ledger marked `synthetic`. The reviewer and origin declarations are operator-supplied trust inputs.

| Assessment fields | Required content |
| --- | --- |
| `paper_id`, `method_id`, `predicate`, `vocabulary_release` | Collected work, vocabulary accession, relationship under review and exact release. |
| `reviewer`, `review_date`, `rationale`, `scope` | Reviewer identity, ISO date, reasoning and a consistent identifier for the study component or descriptor mapping. |
| `source` | Candidate locator object with kind, path, JSON pointer and both checksums. Expand its span to include the supporting statement when reviewing usage. The text checksum remains tied to the entire rendered source. |
| `context`, `attribution`, `text_kind`, `passage_or_paraphrase`, `access_date` | Required for textual assessments. Context is `own_performed`, `background`, `prior_work`, `future_work`, `negated` or `unclear`. Use an exact permitted excerpt of at most 25 words or an attributable paraphrase. Record the ISO access date. |
| `reviewer_role`, `reviewer_registration_id`, `approval_basis`, `access_date_basis` | Optional provenance for the approval and, for textual assessments, the recorded source access. |
| `vocabulary_content_sha256` | Required for accepted relationships. Compute it with `vocabulary_content_sha256(release, entry)` for the exact reviewed entry in the named release. Other reviewed assessments can omit it. A supplied value must always match. |
| `resolves` | Optional list of contested or negated review IDs from the same usage scope. An accepted resolution requires a second reviewer and a date at or after each disputed review. |

## Acceptance and publication

A reviewed keyword or topic can supply `DESCRIBES_METHOD`. A reviewed title, abstract or registered publication passage can supply `MENTIONS_METHOD`. `USES_METHOD` requires locatable abstract or publication text that links the identified method to a specific performed procedure. The checks reject unrelated actions and inspect surrounding text for attribution and denial. The reviewer still judges the complete context, actual performance and the precise study scope. Unusual or implicit phrasing may need stronger evidence before the workflow can admit it.

Contested or explicitly negated usage assessments block positive assertions in the same normalized scope, including malformed competing reviews. A competing assessment without an identifiable scope blocks all scopes for the named work and method until corrected. Invalid competing records need correction before a second reviewer can adjudicate them. Independently supported scopes remain eligible when the dispute has a clear scope.

The [public registry](../data/external_method_evidence.json) contains no exact excerpts. A future registered excerpt must pass the same DOI, title, locator, and checksum checks. A registry checksum binds its record and an excerpt checksum binds the passage alone. Following the URL, version, section, page where applicable, and anchor is necessary to judge surrounding context and redistribution rights.

Syed Abdullah Bin Masood is PaperGraph's developer, project owner, and reviewer. The [public ledger](../data/method_review_ledger.json) activates review 47-01 against vocabulary 0.3.0. It records the five historically accepted reviews 47-02 through 47-06 as withheld from the public graph for redistribution reasons. The [public queue derivative](../outputs/method_approval_queue.json) records their pre-approval identifiers and relationship types without the source excerpts or anchor fragments.

Use `load_current_enrichment(root, review_path)` to reload the separate enriched graph against live approval inputs. It verifies the published JSON against current integration results, checksums and approval registries. The CLI invalidates the previous enrichment report before processing and retires both enriched files when no accepted evidence remains. It stages both files directly in `outputs` so they inherit that directory's permissions, validates the staged pair, and commits the report last. A failed run leaves no valid enrichment commit.

## Public release derivation

The public ledger, vocabulary, external registry, and pre-approval queue are labelled derivatives. The ledger retains the original approval envelope and binds the public queue separately from the historical queue. It records historical ledger, vocabulary, and registry digests. The archived vocabulary 0.2.0 keeps its original bytes. The four 0.3.0 vocabulary content digests still bind the original approved definitions. The rebinding of 47-01 changed only its snapshot digest after the work identity, keyword pointer, text digest, and character span were verified. Its research scope and reviewer attribution are preserved. No new academic approval was recorded.

The public snapshot retains 100 paper records. Eighty-four records use an abstract withholding marker in place of their reconstructable indexes. Sixteen had no abstract in the original snapshot. The public external registry contains zero excerpts. The public graph retains four vocabulary definitions and one keyword-backed descriptor. Verified method use remains unknown in this release.

The privacy edits also removed the project owner's optional registration field, 10 author email addresses from both affiliation representations, and a session parameter in a publication-source URL. The URL still identifies the same repository document. The paper, author, affiliation, and citation identifiers are preserved.

## Rebuild order

1. Run `src.preprocess_data` on the public raw snapshot. Run `src.build_graph` to regenerate the baseline and its build report.
2. If the cleaned snapshot changes, verify review 47-01's work, keyword pointer, span, and text digest before recording its new snapshot binding. Keep the historical locator in the public queue derivative.
3. Run `src.method_integration --reviews data/method_review_ledger.json` to rebuild the enriched graph, integration report, candidate inventory, and evidence report.
4. Run `src.run_reasoning`, then `src.run_queries`. Run the offline integration, Python, and browser checks described in [final quality assurance](final_quality_assurance.md).
