# Step 48 · Multi-hop knowledge queries

The backend queries the enriched NetworkX MultiDiGraph and returns JSON-ready pages with evidence. In production, open the graph through the current vocabulary, review ledger and external evidence registry. This checks the published graph and report against current authority before building the query indexes. Refresh the engine if its authoritative inputs change.

```python
from pathlib import Path

from src.query_engine import AmbiguousEntityError, QueryEngine

root = Path.cwd()
engine = QueryEngine.from_enrichment(root, root / "data/method_review_ledger.json")

try:
    result = engine.execute("Q10", method="Random forest")
except AmbiguousEntityError as error:
    print(error.candidates)
else:
    print(result["matches"])
```

The caller keeps the graph immutable for the engine's lifetime. Tests can construct an engine over a validated fixture with explicitly supplied approval records.

## Query catalogue

All queries accept `edge_limit` and `result_limit`. Parameters in parentheses are optional. Each row represents a matching witness or comparison as described below. Multiple rows can refer to the same entity.

| ID | Selectors and options | Result and witness |
| --- | --- | --- |
| Q1 | `category` of kind Field or Domain | One row per paper and assigned topic reaching the category. The complete taxonomy chain supports R4. |
| Q2 | `author`, `institution` | One row per owning paper and matching authorship. The author and institution link to the same authorship, with R5 and R7 evidence. |
| Q3 | `topic` | One row per paper, authorship and represented institution for the selected exact topic. Unresolved authorships can supply R7 evidence. |
| Q4 | `author`, `source` | One row per identified coauthor and shared paper with the selected source. R8 and the paper's source link have separate witnesses. |
| Q5 | `paper` | One row per other collected paper and shared direct reference to an external Work, with R9. |
| Q6 | `work`, (`depth`) | One row per reached Work. R6 supplies the shortest positive-length witness and any alternatives discovered within search scope. |
| Q7 | `source`, (`topic`, `primary_only`) | One row per paper and topic with the available taxonomy chain, or a source-linked paper with unobserved topic data if no topic filter is supplied. The filter accepts a topic, subfield, field or domain. `primary_only=True` requires a sole recorded primary source on that paper. |
| Q8 | (`collection_role`) | One row per Work. Collected articles inherit Work through ResearchPaper under R2. External stubs have direct membership. Filter by `collected_article` or `external_stub`. |
| Q9 | `paper`, (`keyword`) | One row per other paper and shared identified keyword. Scoped observations can be resolved as selectors but supply no cross-paper keyword join. |
| Q10 | `method` | One row per credited author on an accepted usage paper, or a paper row with unresolved credit if it has no identified authors. R5 establishes publication credit only. |
| Q11 | `method`, `topic` | One row per paper, authorship and institution with accepted use and a qualifying topic on that paper. A broader selector requires an active taxonomy path and R4. |
| Q12 | `author`, `institution`, `method`, (`topic`) | One row per paper and matching authorship with accepted use. The optional exact topic must be assigned to that paper. |
| Q13 | `method`, `topic` | One row per paper with the exact topic. Descriptor mappings, textual mentions and accepted usage are reported separately with their own paths. |

## Inputs and evidence

Canonical identifiers use OpenAlex URLs and the schema's structured tuples or JSON arrays. The backend also accepts short OpenAlex Work, Author, Source, Institution and Topic IDs, as well as method accessions such as `m0004`. Label resolution uses Unicode NFKC, case folding and collapsed whitespace. Approved method aliases participate in lookup. Ambiguous matches raise `AmbiguousEntityError` with a canonically sorted list of candidates. Malformed or mismatched identifiers raise `InvalidIdentifierError`. Unknown identifiers or labels raise `EntityNotFoundError`. Unknown parameters, missing required parameters and invalid options raise `QueryInputError`. A valid query with no matches returns an empty page.

Each page includes its effective parameters, graph snapshot, match count, entity catalogue, proof validation and search scope. Match roles reference canonical IDs in the catalogue, which supplies labels, Work roles and evidence references. External citation stubs can have no available title. Each path lists contiguous steps with a traversal direction and hop count. Fact endpoints always retain the graph's asserted direction. Inferred conclusions include the rule ID, ordered premises, limitations and available alternative proofs. The page's provenance map carries the full records behind the returned references, including external passage locators and review references for method evidence.

`DESCRIBES_METHOD` connects a keyword or topic to a method. `MENTIONS_METHOD` records an accepted textual mention by a paper. `USES_METHOD` records accepted evidence of a procedure performed in a specified scope. Keywords, topics, mentions, coauthorships and citations supply no usage claim. The public snapshot retains a keyword-backed descriptor and has zero accepted usage or mention assertions. The Q10–Q12 examples return valid empty results because they require verified use. Q13 presents the available descriptor paths and reports the unobserved evidence levels. Q13 uses `unknown` when usage evidence is missing. It reports a level as `unobserved` when the graph provides no supported assertion for that level on the paper.

## Ordering, bounds and timing

The engine builds sorted forward and reverse typed neighbor indexes and a label index once. References point back to the authoritative graph. Joins follow canonical neighbor order from their documented selectors. Q8 emits inherited memberships before direct memberships when unfiltered. Inference witnesses are verified against the asserted graph on demand.

Non-citation queries examine at most 5,000 typed steps or explicit lookups and return at most 100 rows. Both limits are configurable downward. Each visited edge or explicit edge test consumes one step. Indexed empty neighborhoods require no visits. A row whose witness is interrupted by the work limit is omitted. The result limit is reported when another complete match is encountered. An omitted row is unresolved when the page is truncated.

Citation traversal uses the existing two-hop default, five-hop ceiling, 5,000-edge limit and 100-target limit. Results are ordered by shortest hop count, then canonical target ID. The reasoning verifier independently checks the bounded page, including tie-breaking and stop reasons. External stubs terminate the branch. Reaching the seed requires a positive-length cycle.

Run the demonstrations and regression suite from the repository root.

```powershell
.\.venv\Scripts\python.exe -B -m src.run_queries
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
```

The runner uses the Step 47 ledger by default. It writes [query results](../outputs/query_results.json) and a [validation report](../outputs/query_validation_report.json) with the result checksum, input hashes, and proof counts. All 13 scenarios are demonstrated, including separate direct Work membership and a valid empty logistic-regression usage query. The report records one warmup and five timed calls per example in one process. The timed calls include resolution, search, proof verification and result construction. JSON serialization, disk I/O and authority load are outside those calls. The report records authority load and engine setup separately. The report is committed last, and both files inherit the `outputs` directory's Windows permissions.
