# Research Paper Knowledge Graph Finder

## Step 44 · Knowledge graph schema design

**Status** · Final design refinement following independent review.

### Objectives

Represent the OpenAlex snapshot as a directed, labelled semantic network. Preserve publication-specific authorships, topic classification and citations. Use stable identifiers for shared entities, retain partial observations and make each answer traceable to the underlying data or a named rule. Support class inheritance, typed multi-hop traversal and research-method queries with explicit evidence.

The proposed architecture has four parts. A loader maps the cleaned JSON to identified graph records and evidence references. A schema validator checks identifiers, endpoint types and cardinalities. A limited rule layer provides derived views with proof paths. Queries traverse asserted and derived facts and return the evidence used. These are design responsibilities for a later implementation.

### Verified input

The design was checked against [the cleaned dataset](../data/cleaned_papers.json), [the preprocessing script](../src/preprocess_data.py), [its tests](../tests/test_preprocess_data.py) and [the report](../outputs/preprocessing_report.json).

| Area | Observed in the cleaned snapshot |
| --- | --- |
| Works | 100 distinct OpenAlex work IDs, all with type `article`, published 1959–2024. Titles, years and citation counts are present. Seven DOIs are missing. |
| Authorship | 382 rows, 353 distinct author IDs and 18 rows without an author ID. All rows have names. Sixteen of the 18 unresolved rows have institution links. |
| Institutions | 520 authorship–institution links and 217 distinct institution IDs. There are 32 authorship rows without a linked institution and 12 papers with no linked institution on any row. |
| Taxonomy | 300 paper–topic links, 140 topics, 55 subfields, 20 fields and four domains. All topic rows include all three levels. Grouping by child ID yielded one observed immediate parent per child at each level. |
| Keywords | 758 paper–keyword links with 547 distinct IDs and 547 distinct normalized names. |
| Sources | 332 paper–source rows, 157 distinct source IDs and 31 rows with a name and no source ID. One paper has no source row and two have no primary source. At most one row per paper is marked primary. |
| Citations | 9,567 direct links, split into 38 internal and 9,529 external links. They point to 8,597 distinct work IDs, of which 8,576 are outside the collection. Eight papers have an empty reference list. |

The preprocessing report records zero rejected papers, duplicate paper records, malformed DOIs and preprocessing metadata conflicts. A separate scan found no distinct names for a shared author, institution, topic, keyword or source ID in this snapshot. These are input observations and provide baselines for implementation tests.

## Entity definitions

Every individual or class has one required, unique graph key and an explicit kind. In the tables, `Text` means nonempty, trimmed Unicode text. `Int` is a JSON integer (Boolean values excluded), and `Bool` is a Boolean. Optional unknown scalars are omitted in the graph. A list contains unique elements where stated. A required OpenAlex identifier is a canonical `https://openalex.org/` URL with the specified path pattern. Numeric suffixes use ASCII digits.

A **Work** is the shared identity and kind for collected research papers and externally cited works. A collected article is a Work with a validated input record. An external work is a Work observed only as a citation target in this snapshot. This design uses a derived collection role, `external_stub`, for the second case, so the same key can later gain article metadata while keeping its citation links.

| Entity | Purpose and key | Required attributes beyond key and kind | Optional attributes and validation |
| --- | --- | --- | --- |
| Research Paper | Collected article; Work URL with path `W[0-9]+` | `title: Text`, `document_type: Text` equal to `article` | `publication_year: Int ≥ 1`, `doi: Text` passing the preprocessing syntax check, `cited_by_count: Int ≥ 0`. DOI and title are descriptive, and citation count is the supplied snapshot metric. |
| Author | Resolved person identity; URL with path `A[0-9]+` | OpenAlex ID carried by key | `name: Text`. Use the key to resolve identity. Record differing observed labels with evidence. |
| Authorship | One author's participation in one collected paper; local key specified below | Exactly one incoming `HAS_AUTHORSHIP`; `row_index: Int ≥ 0` from the cleaned `authors` list | `observed_name: Text`, mandatory when `HAS_AUTHOR` is absent. Index identifies the cleaned row and carries no author-position semantics. |
| Institution | Institution observed on an authorship; URL with path `I[0-9]+` or authorship-scoped observation key | Valid OpenAlex ID or local observation key; local key requires a name | `name: Text`. Shared IDs and scoped observations follow separate identity rules. |
| Research Topic | Topic linked to a paper; URL with path `T[0-9]+` or paper-scoped observation key | Valid OpenAlex ID or local observation key; local key requires a name | `name: Text`. Taxonomic ancestry uses eligible direct `PART_OF` links. |
| Subfield | Taxonomy level immediately above topic; URL with path `subfields/[0-9]+` | OpenAlex ID carried by key | `name: Text`. Keep an unidentifiable hierarchy label in the input evidence instead of creating a shared concept from it. |
| Field | Taxonomy level immediately above subfield; URL with path `fields/[0-9]+` | OpenAlex ID carried by key | `name: Text`. Same policy for unidentifiable hierarchy labels. |
| Domain | Top level of the imported taxonomy; URL with path `domains/[0-9]+` | OpenAlex ID carried by key | `name: Text`. Same policy for unidentifiable hierarchy labels. |
| Keyword | Search concept attached to a paper; URL with path `keywords/<slug>` or paper-scoped observation key | Valid OpenAlex ID or local observation key; local key requires a normalized name | `normalized_name: Text` when present. Apply the cleaned Unicode case-folding, whitespace and NFC convention. Slug is nonempty and excludes whitespace and `/`, `?`, `#`. |
| Research Method | Controlled concept describing a research procedure; local key `("method", accession)` | `preferred_label: Text`, `definition: Text`, `status: active or retired`; vocabulary release and entry provenance | `aliases: list[Text]` of distinct candidate terms, `scope_note: Text`, `external_refs: list[URI]` of reviewed absolute references. Aliases can be ambiguous across concepts. Only active entries can receive new assertions. |
| Publication Source | Observed venue or repository; URL with path `S[0-9]+` or paper-scoped observation key | Valid OpenAlex ID or local observation key; local key requires a name | `name: Text`, `source_type: Text`, `issn_l: Text`, `issns: list[Text]` of distinct values. Preserve supplied type and ISSN strings. A source's role for a specific work belongs on `HAS_SOURCE`. |
| External Work | Citation-target view of Work; same `W[0-9]+` URL as any other work | OpenAlex ID and citation evidence; `external_stub` derived from collection membership | This loader supplies no optional bibliographic attributes for a citation-only work. A later validated record may enrich the same key. |
| Knowledge Class | Schema term for grouping individuals; local class key | `label: Text`, `definition: Text` | Classes have curated definitions. Subclass links have schema provenance. Class keys never identify domain individuals. |

### Identifier and evidence policy

- Use the canonical OpenAlex URL directly as the graph key for recognized IDs. Validate the namespace and type prefix. Create or enrich all collected Work entries before resolving citation endpoints, or compute the collection ID set first. Both approaches produce one Work per ID.
- Use structured local keys so namespaces and component boundaries remain unambiguous. Let `P` be a canonical Work key, `A` a canonical Author key, `H` an Authorship key, and `i` a zero-based index in the specified cleaned array. Resolved authorships use `("authorship", P, "author", A)`. Unresolved authorships use `("authorship", P, "row", i)`. Identical labels in distinct rows remain distinct. For serialization, encode the tuple recursively as a JSON array rather than concatenating arbitrary strings.
- Local source, keyword and topic observations use `("observation", "source" or "keyword" or "topic", P, i)` with the index from the respective array. Local institution observations use `("observation", "institution", H, i)` with the institution index. The cleaned snapshot defines index order. This is repeatable for identical input, and index-based keys can change when a revised snapshot rearranges rows. Knowledge Class keys use `("class", stable_slug)`.
- An OpenAlex-derived fact or attribute observation carries one or more evidence pointers with snapshot SHA-256, cleaned file path, owning work ID and JSON Pointer (for example `/0/authors/0/institutions/0`). Deduplicating an edge unions its evidence pointers. A schema fact carries the approved schema version and definition reference. Method assertions carry the reviewed evidence specified below. A derived result carries its rule ID and premise fact keys or witness path, with references back to the premises and the schema version.
- Evidence kinds distinguish **OpenAlex-derived assertions**, **schema declarations**, **loader mappings** (such as class membership and the identification of an authorship row), **reviewed method assessments**, and **rule inferences**. The preprocessing output does not provide a full mapping back to raw API fields or every prior metadata observation.
- Method accessions use the project vocabulary namespace and match `m[0-9]{4,}`. A method key encodes as a JSON array using the existing tuple convention. Decode structured identifiers by checking namespace, arity, component types and nested keys before restoring tuples. OpenAlex keys remain strings. For canonical ordering, serialize structured keys as compact JSON with literal Unicode encoded in UTF-8. Keep vocabulary version in provenance. Label and alias edits preserve the accession, and a change in concept scope that changes its meaning requires a new accession.

## Semantic relationships

Edges are directed from left to right. For each edge, **out** is the number of targets per source and **in** the number of sources per target within the snapshot. `*` denotes an unbounded count. For an optional inverse, traverse incoming edges or expose a query view. Persist each base fact once, keyed by `(source, predicate, target)`.

| Predicate | Source → target and meaning | Cardinality | Relationship attributes | Provenance and inverse / inference |
| --- | --- | --- | --- | --- |
| `HAS_AUTHORSHIP` | Research Paper → Authorship. The paper contains this credited participation. | Out 0..*, in exactly 1 | None; index lives on Authorship. | Loader maps `authors[i]`. Inverse finds the owning paper. |
| `HAS_AUTHOR` | Authorship → Author. This participation is linked to the identified person. | Out 0..1, in 0..* | None | Asserted ID from `authors[i].id`. Reverse traversal finds that person's authorships. Paper-to-author is a derived view, R5. |
| `HAS_AFFILIATION` | Authorship → Institution. The institution is supplied for this person on this paper. | Out 0..*, in 0..* | None; scope comes from Authorship. | Asserted from `authors[i].institutions`. Reverse traversal finds matching publication roles. R7 can project paper-level evidence. |
| `HAS_TOPIC` | Research Paper → Research Topic. OpenAlex assigned this topic to the paper. | Out 0..*, in 0..* | None; input has no score or rank. | Asserted from `topics`. Inverse finds directly tagged papers. R4 provides ancestor retrieval. |
| `HAS_KEYWORD` | Research Paper → Keyword. A cleaned keyword labels the paper. | Out 0..*, in 0..* | None; input has no keyword weight. | Asserted from `keywords`. Inverse finds papers sharing a keyword ID or an explicitly selected local observation. |
| `DESCRIBES_METHOD` | Keyword or Research Topic → Research Method. A curator approved the descriptor as referring to or covering this method for discovery. | Out 0..*, in 0..* | Optional `scope_note: Text`. | Reviewed mapping with descriptor reference, vocabulary release and rationale. Inverse finds mapped descriptors. A paper can be retrieved through its descriptors at this evidence level. |
| `MENTIONS_METHOD` | Research Paper → Research Method. An identifiable passage in a verified version of the paper names the method in context. | Out 0..*, in 0..* | Optional context tags on evidence records, such as `background`, `prior_work` or `study`. | Requires accepted passage and identity evidence. Inverse finds documented mentions. Mention includes discussion or comparison and does not establish use. |
| `USES_METHOD` | Research Paper → Research Method. Accepted evidence explicitly reports that the paper's own study applied the method within the documented scope. | Out 0..*, in 0..* | Optional role tags and scope detail per evidence record. A method may have several supported roles. | Requires accepted usage evidence under I13. Inverse finds papers with verified reported use. Any contribution or affiliation query keeps the paper as the witness. |
| `PART_OF` | Research Topic → Subfield, Subfield → Field, Field → Domain. An immediate parent in the research taxonomy. | Out 0..1 eligible parent at the next level; in 0..* | None | Asserted from adjacent identified levels in the same topic row, subject to conflict policy. Inverse lists immediate children. R3 computes strict ancestors. |
| `CITES` | Research Paper → Work. The source's reference list contains the target ID. | Out 0..*, in 0..* | None | Asserted from `referenced_work_ids`. Incoming links give known local citers. R6 derives reachability without adding direct citations. |
| `HAS_SOURCE` | Research Paper → Publication Source. The source is observed for this work. | Out 0..*, in 0..*; at most one reviewed primary per paper | `is_primary: Bool`, `has_published_location: Bool`; both supplied by the current input. | Asserted from `publication_sources`. Reverse traversal finds associated papers. Flags apply to the pair. A false flag means the role was unmarked in the snapshot. |
| `IS_A` | Knowledge Class → Knowledge Class. Every instance of the child is an instance of the parent. | Out 0..*, in 0..*; approved links form a strict directed acyclic graph. | None | Curated declaration. Inverse lists direct subclasses. R1 provides subclass reachability. |
| `INSTANCE_OF` | Individual → Knowledge Class. The individual is classified as a member of the class. | At least one direct mapped type per admitted individual; in 0..* | None | Initial class from loader mapping. Incoming edges list explicitly classified individuals. R2 supplies inherited membership. |

Unmarked source roles, sparse reference lists and zero authorship links are observations about this data boundary. Endpoint typing validates the graph before inference. It does not turn an invalid edge into evidence that its endpoints have the expected types.

### Semantic network

```mermaid
flowchart LR
    Paper["Research Paper · collected Work"] -->|HAS_AUTHORSHIP| Authorship
    Authorship -->|HAS_AUTHOR| Author
    Authorship -->|HAS_AFFILIATION| Institution
    Paper -->|HAS_TOPIC| Topic["Research Topic"]
    Topic -->|PART_OF| Subfield
    Subfield -->|PART_OF| Field
    Field -->|PART_OF| Domain
    Paper -->|HAS_KEYWORD| Keyword
    Keyword -->|DESCRIBES_METHOD| Method["Research Method"]
    Topic -->|DESCRIBES_METHOD| Method
    Paper -->|MENTIONS_METHOD| Method
    Paper -->|USES_METHOD| Method
    Method -->|INSTANCE_OF| MethodClass["ResearchMethod class"]
    Paper -->|HAS_SOURCE| Source["Publication Source"]
    Paper -->|CITES| Work["Work · collected or external target"]
    Paper -->|INSTANCE_OF| PaperClass["ResearchPaper class"]
    PaperClass -->|IS_A| WorkClass["Work class"]
```

The citation target box shows the allowed endpoint type. When the target is collected, the endpoint is its existing Work node. The diagram shows an example class membership for the paper; the same `INSTANCE_OF` predicate applies to the other mapped individuals.

## Class hierarchy and integrity

The class catalogue describes entity kinds. A topic, field or domain with an OpenAlex ID is an individual in its corresponding class. For example, a Subfield individual can have a Field parent in the research taxonomy. `Subfield IS_A Field` is absent because being a subfield does not make an entity an instance of the Field class.

The loader declares `ResearchPaper` membership for a validated collected article and `Work` membership for a citation-only stub. The latter's collection role conveys evidence availability and carries no article classification. Resolved authors, authorships, institutions, research topics, subfields, fields, domains, keywords and sources are mapped to their corresponding classes. Approved vocabulary entries are individuals of the `ResearchMethod` class. Local observation nodes with a kind receive that kind's class membership, with local identification status still visible.

```mermaid
flowchart BT
    ResearchPaper -->|IS_A| Work
    Work -->|IS_A| Entity
    Author -->|IS_A| Entity
    Authorship -->|IS_A| Entity
    Institution -->|IS_A| Entity
    ResearchTopic -->|IS_A| TaxonomyConcept
    Subfield -->|IS_A| TaxonomyConcept
    Field -->|IS_A| TaxonomyConcept
    Domain -->|IS_A| TaxonomyConcept
    TaxonomyConcept -->|IS_A| Entity
    Keyword -->|IS_A| Entity
    PublicationSource -->|IS_A| Entity
    ResearchMethod -->|IS_A| Entity
```

`Entity` is the root for domain individuals. `TaxonomyConcept` groups the four research classification levels. `Knowledge Class` is the schema-level kind of all vertices in this diagram. It is outside the individual hierarchy.

### Integrity constraints

These conditions govern validity. They produce errors or review records rather than inferred facts.

| ID | Constraint |
| --- | --- |
| I1 | Each key maps to one kind and one entity; an OpenAlex Work key is shared by article metadata and citations. Class and local observation keys are distinct from OpenAlex keys. |
| I2 | Every fact has existing endpoints and passes the relationship signature and attribute types. A `ResearchPaper` requires a validated collected work record. |
| I3 | A row admitted as Authorship has exactly one owning paper and at most one resolved Author. Each identified author has at most one authorship per paper in this snapshot. Absence of a resolved author requires an observed name. |
| I4 | `HAS_AFFILIATION` is valid only on Authorship. This also applies when the authorship has no resolved Author. |
| I5 | Each active immediate taxonomy link advances exactly one level and comes from one record with both identified endpoints. One child has at most one active parent. No shortcut is stored as direct `PART_OF`. |
| I6 | Every declared `IS_A` joins two distinct approved classes and matches an approved child–parent pair in the class catalogue. Check the catalogue for cycles and reject any extension that routes a class into an incompatible individual family, such as Author → Institution. `INSTANCE_OF` starts at an individual, ends at a class and must agree with the individual's mapped kind and available evidence. |
| I7 | Direct and derived predicates remain distinguishable. Multiple proofs for one conclusion add evidence without duplicating the logical result. |
| I8 | Every asserted fact has provenance. Scalar conflicts retain their alternatives and provenance; unresolved hierarchy and primary-source conflicts are excluded from authoritative role queries until resolved. |
| I9 | Source flags are edge-local. A direct citation must have a recorded reference in the cleaned input. Citation cycles are admissible and are handled by the bounded traversal contract below. |
| I10 | DOI, labels and source text are descriptive. A null value or empty list creates no placeholder fact claiming a negative and does not justify cross-record identity. |
| I11 | Every method endpoint resolves to an approved vocabulary entry. New assertions require an active accession and a pinned vocabulary release. Aliases generate candidates and need context to resolve ambiguity. |
| I12 | `DESCRIBES_METHOD` requires a reviewed mapping of the specific descriptor key and scope. `MENTIONS_METHOD` requires a locatable passage from the identified paper and a reviewed link from its wording to the method accession. Instance typing and descriptor mapping cannot satisfy passage evidence. |
| I13 | `USES_METHOD` requires accepted, attributable evidence of the paper's own performed procedure. Keywords, topics, name matches and mention or citation links cannot satisfy this condition. Conflicting assessments on the same scope suspend usage in that scope until reviewed. A paper–method edge is visible only while at least one scope has accepted, uncontested evidence. |

### Candidate inference rules

Use finite rules over validated data. Variables are universally quantified over matches in their premises. `P(x,y)` abbreviates a binary relationship; inverses used for navigation are query views. The rule outputs below may be computed on demand, with proof paths. Except for inherited membership in R2, outputs are named views distinct from the direct input predicate.

| ID | Premises → conclusion | Justification | Limits |
| --- | --- | --- | --- |
| R1 | `IS_A(c,d) ⇒ subclassOf(c,d)`; `subclassOf(c,d) ∧ IS_A(d,e) ⇒ subclassOf(c,e)`. | Subclass inclusion chains upward through the approved acyclic hierarchy. | Strict, positive-length ancestry. Keep asserted links distinct and preserve their witnesses. |
| R2 | `INSTANCE_OF(x,c) ∧ subclassOf(c,d) ⇒ inferredInstanceOf(x,d)`. | All members of a subclass belong to its ancestors. | Propagates membership only; domain links, attribute values and missing fields do not inherit. |
| R3 | `PART_OF(x,y) ⇒ broaderTaxonomy(x,y)`; `broaderTaxonomy(x,y) ∧ PART_OF(y,z) ⇒ broaderTaxonomy(x,z)`. | An immediate research classification chain supports broader navigation. | Uses eligible taxonomic links only. Conclusions are strict ancestors and carry no class membership. |
| R4 | `HAS_TOPIC(p,t) ∧ broaderTaxonomy(t,b) ⇒ indexedUnder(p,b)`. | A paper can be retrieved via a broader category of one of its topics. | A search classification; the broader level was not directly assigned to the paper and gives no method evidence. |
| R5 | `HAS_AUTHORSHIP(p,h) ∧ HAS_AUTHOR(h,a) ⇒ creditedAuthor(p,a)`. | Resolves the credit through the participation record. | Applies to identified authors. The witness still carries publication-specific affiliations. |
| R6 | `CITES(p,q) ⇒ reachableByCitation(p,q)`; `reachableByCitation(p,q) ∧ CITES(q,r) ⇒ reachableByCitation(p,r)`. | A sequence of recorded citations gives directed reachability. | Positive-length semantics allow a cycle to reach its starting point. The traversal contract bounds query evaluation and selects the witness. Reachability does not produce new direct citations. |
| R7 | `HAS_AUTHORSHIP(p,h) ∧ HAS_AFFILIATION(h,i) ⇒ institutionRepresentedOn(i,p)`. | At least one credited participation on the paper records that institution. | Includes unresolved authorships with institution evidence. Says nothing about current affiliation, institutional endorsement or all authors. |
| R8 | `creditedAuthor(p,a) ∧ creditedAuthor(p,b) ∧ a ≠ b ⇒ coauthoredOn(a,b,p)`. | Distinct resolved authors credited on the same paper are coauthors on that paper. | Symmetric query view with the paper as witness. No transitive collaborator network, inferred identity or current affiliation. |
| R9 | `CITES(p,w) ∧ CITES(q,w) ∧ p ≠ q ⇒ sharedReference(p,q,w)`. | Both papers have the same directly recorded target. | Symmetric query view. Supports both collected and external targets. It is evidence of a shared reference only. |

The schema specifies 13 relationship definitions, 13 integrity constraints and nine inference rules. The transitive relations are subclass ancestry, taxonomic ancestry and citation reachability. Method evidence adds reviewed facts and query joins. The nine rules do not derive method use from descriptors, mentions or citations, infer authors from names, transfer affiliation across papers or reverse a citation as a new citation.

## Incomplete information and conflicts

| Situation | Policy |
| --- | --- |
| Author ID missing | Create the scoped Authorship with its observed name and any evidenced institution links. Leave `HAS_AUTHOR` absent. Never merge unidentified authors across publications by label. |
| DOI missing or malformed | Keep the valid article by Work ID and omit the DOI when unavailable. Reference the preprocessing malformed-DOI report when applicable. Syntax validation does not establish DOI registration. |
| Affiliation missing | Keep the authorship and return “no linked affiliation in this snapshot” for its empty result. If a name is available but an institution ID is missing, preserve the local observation and display its identification status. |
| Source missing or ID absent | Absence of a source row yields no `HAS_SOURCE` edge. Keep named source rows without IDs as separate publication-scoped observations. Keep supplied flags with their rows. A queried primary is available only when exactly one row is marked and no conflict is open. |
| External citation | Resolve the Work key and retain direct incoming citations. Classify the stub as `Work` only until the collection contains a validated article with that key. Interpret an empty outgoing set for a stub as unobserved references. |
| Partial taxonomy | Admit validated concepts and preserve labels or incomplete tuples in evidence. Assert direct parent links only for eligible adjacent pairs present together. Do not bridge a missing level or promote a name to a shared hierarchy identity. |
| Duplicate identity or edge | Merge by validated key and union distinct evidence. Keep row-specific roles and observations in scope. Matching labels alone are useful for search and do not establish identity. |
| Conflicting metadata | Retain all available conflicting observations and record the chosen display value with evidence. For non-structural scalar labels use the first nonempty observation in stable input order pending review. When a taxonomy child has multiple distinct identified immediate parents, retain all candidate links in evidence and withhold active links for that child. Treat multiple primary flags as a review item and suppress the authoritative primary result while preserving observed flags. Import any available preprocessing conflict details as upstream evidence rather than assuming the cleaned value captures all alternatives. |
| Method unknown or contested | Keep the article. Record assessment state and available evidence outside the accepted usage edges. Return the assessment state with method results when relevant. A missing, inaccessible or disputed assessment leaves use unresolved at that scope. |

## Research method vocabulary and evidence

Maintain a versioned project vocabulary reviewed by a designated curator. Each active entry has a definition and scope that can be applied to a passage. Labels and aliases are for display and candidate discovery. Keep retired accessions resolvable in historical evidence. Review overlapping definitions, proposed synonyms, abbreviations and mappings before a release. The following entries are proposed seed terminology for review, with no paper assignments.

| Proposed accession | Preferred label | Scope |
| --- | --- | --- |
| `m0001` | k-means clustering | The k-means clustering procedure. Require evidence that distinguishes it from other clustering procedures or separately catalogued variants. |
| `m0002` | k-fold cross-validation | Evaluation with a specified or clearly identified k-fold procedure. The general phrase “cross-validation” leaves the exact procedure unresolved without context. |
| `m0003` | Logistic regression | A logistic regression model. The terms “regression” and “LR” alone are insufficient to resolve this accession. |

### Evidence collection and review

The cleaned snapshot supplies titles, keywords, topics and bibliographic metadata. It contains no abstracts, full text or reviewed method assessments. Begin with no accepted method relationships. The workflow below is for later, authorized evidence collection.

1. **Locate and identify the source.** Use the work ID, DOI when present, and bibliographic metadata to locate a reliable scholarly record, abstract or lawfully accessible publication version. Check that the material describes this work and record its relation to the version being assessed. If only identifying details are available, leave usage unassessed. Similar titles are insufficient to establish source identity.
2. **Generate candidates.** Use keywords, topic labels, titles, structured scholarly metadata and accessible text to suggest vocabulary entries. Require a curated, scoped mapping for `DESCRIBES_METHOD`. A match yields a candidate for review. Acronyms, polysemy and variant names require contextual disambiguation. A title contributes a mention only if it is a verified part of the work, names the method unambiguously, and has its own passage review.
3. **Review passages and explicit method statements.** Record `MENTIONS_METHOD` for an unambiguous, locatable passage, including mentions in related work, comparisons or plans. Accept `USES_METHOD` when the authors' abstract or accessible publication text explicitly reports a procedure performed as part of their study and ties it to the controlled concept. A structured method field can support use only if its documentation states that it records procedures performed by this work and the specific value is attributable to an author statement or a traceable reviewed extraction at that scope. Review this provenance before acceptance. A proposal, future work statement, negation, citation, third-party description, or ambiguous use of the name is insufficient evidence of performance. A baseline evaluated by the study can qualify within the documented baseline role. A baseline merely cited cannot qualify.
4. **Record the decision and scope.** Record author attribution and whether the statement describes performance, a plan, a denial or a third party. Identify the study component, experiment or protocol when supplied. Each decision has a reviewer identifier, review date, vocabulary release, target accession, attributable evidence reference and rationale. Suspected use and uncertain identity remain candidates until reviewed. A second review resolves competing assessments on the same scope before any affected usage is exposed. Assessments for independently supported scopes stay distinct.

### Evidence records and unknowns

For descriptor mappings, keep the descriptor key or scoped observation, its assertion pointer or catalogue reference, the vocabulary release, reviewer and mapping rationale. For a mention or usage assessment, record the owning work ID, source type, persistent identifier or bibliographic reference, version or release, access date and a stable locator, such as a section and paragraph, page, or structured field path. Store a short permitted excerpt or an attributable paraphrase with the locator and a digest where a lawful, stable copy permits it. Preserve the method accession, scope, review decision and attribution. Separate contradictory evidence by scope and version. An edge may refer to several assessments, with each evidence record kept once. A usage assessment with a structured field and no identifiable passage does not itself create a mention.

Use assessment states such as `unassessed`, `unavailable`, `ambiguous`, `reviewed_insufficient`, `contested` and `accepted`. Store state by evidence type and by paper, candidate accession when identified, and scope when known. Assessments with no candidate can be recorded for the paper as a whole. Empty usage results mean that no accepted usage claim is available within the queried evidence scope. They do not establish that a method was absent. Evidence limited to an abstract can support an explicit claim while leaving the rest of the study unassessed. Report source coverage and the reviewed version with the result.

## Traversal and performance contract

### Bounded citation traversal

- Follow outgoing `CITES` only. Use a default depth of two hops and a proposed maximum of five. Accept only integer depths from one through five. Count the seed at depth zero for traversal and report the seed as reachable only when a positive-length cycle is found. Report an external Work as a reached endpoint and end that branch because its outgoing references were not collected.
- Use breadth-first search with outgoing targets sorted lexically by canonical Work ID. Expand each discovered non-seed Work at most once. Expand the seed initially and record the first return to it as a separate positive-length witness without expanding it again. This handles self-loops and cycles while retaining the shortest witness for each target.
- Select the fewest-hop witness. Break equal-length ties by the lexicographic sequence of canonical Work IDs along the path. Order returned targets by hop count, then target Work ID. Include every edge and its evidence pointers for the returned witness. R6 defines reachability; the depth and work limits apply to query evaluation.
- Cap an interactive citation query at 5,000 examined edges and at most 100 returned targets. A sorted adjacency index of keys can be built once per snapshot if needed to scan high-degree neighborhoods in order within the work budget. Order discovered targets before selecting the first page. Flag depth-limited scope and any additional truncation from work or output limits. Include stop reasons and treat omitted results beyond a limit as unresolved. These are initial limits to review against implementation measurements.

### Evidence-preserving safeguards

- Keep one authoritative graph of admitted nodes and direct relationships. Traverse inverse edges using adjacency. Reuse evidence references and keyed edges. Avoid a duplicate graph or reverse and transitive edge copies.
- Evaluate inheritance, taxonomy ancestry, coauthorship and other rule views on demand for the queried subgraph. Cache only measured bottlenecks. Include snapshot and schema versions, vocabulary release where relevant, and query parameters in cache keys or invalidation rules.
- Require selective starting keys or filters for broad joins. Apply explicit work and result budgets to expensive queries and report the scope of partial answers. Order other result sets by their declared ranking and use canonical fact or entity keys as final tie-breakers. Compare OpenAlex strings lexically and use the compact, recursively encoded JSON array for structured keys; compare their UTF-8 encodings when an ordering spans both key types, with a fixed type order of strings before arrays.
- Draw query witnesses or filtered neighborhoods using depth, node and edge limits. Report truncation in the view. The review interface can inspect edge evidence without drawing the full graph.
- Preserve all evidence references attached to each returned premise and the rule identifier or review decision supporting the conclusion. A shortest witness is a display choice. Keep stored evidence and discovered alternative proofs available for audit without requiring enumeration of all possible paths.

## Traceability to the cleaned file

Paths below are relative to one paper object. Array indexes in evidence are taken from the file being loaded.

| Cleaned field | Graph mapping |
| --- | --- |
| `id`, `title`, `type`, `publication_year`, `doi`, `cited_by_count` | Work key and Research Paper attributes. `type == "article"` supports the loader's `INSTANCE_OF ResearchPaper` mapping. |
| `authors[i].id`, `authors[i].name` | Authorship key, `observed_name`, and `HAS_AUTHORSHIP`. A valid author ID supplies an Author key and `HAS_AUTHOR`; the row name is also label evidence. |
| `authors[i].institutions[j].id`, `authors[i].institutions[j].name` | Institution key or local observation, optional label, and `HAS_AFFILIATION` from the enclosing Authorship. |
| `topics[i].id`, `topics[i].name` | Research Topic key or local observation, label and `HAS_TOPIC`. |
| `topics[i].subfield`, `topics[i].field`, `topics[i].domain` and their `id` / `name` members | Identified taxonomy nodes and eligible adjacent `PART_OF` edges within the observation. |
| `keywords[i].id`, `keywords[i].name` | Keyword key or local observation, `normalized_name` and `HAS_KEYWORD`. |
| `publication_sources[i].id`, `.name`, `.type`, `.issn_l`, `.issns` | Publication Source identity or local observation, label and optional source metadata. |
| `publication_sources[i].is_primary`, `.has_published_location` | Boolean properties on its paper's `HAS_SOURCE` edge. |
| `referenced_work_ids[i]` | Target Work key and `CITES` edge. Membership in the collected ID set distinguishes article records from external stubs. |
| Schema catalogue and loader mapping | `IS_A` declarations and direct `INSTANCE_OF` facts. They have schema or mapping provenance. |
| Future method vocabulary and reviewed descriptor mapping | Research Method key and class membership. A reviewed mapping can connect an identified or scoped cleaned keyword or topic to the method via `DESCRIBES_METHOD`. |
| Future reviewed versioned text or structured method evidence | `MENTIONS_METHOD` uses a locatable passage. `USES_METHOD` uses accepted evidence specific to the work and procedure. The current cleaned JSON supplies neither. |

The cleaned dataset has no abstract, method annotation, affiliation dates, author role labels, topic scores or source location IDs. `cited_by_count` is independent of the number of recorded incoming `CITES` links in this collection.

## Proposed multi-hop queries

Return identifiers, display labels when available, and a witness path. A reverse arrow denotes an incoming-edge traversal.

| Query | Path or condition |
| --- | --- |
| Papers indexed under a field or domain | Paper → `HAS_TOPIC` → Topic → `PART_OF` one or more times → selected category. Return R4 with the original topic and the taxonomy chain. |
| Publications connecting one author to an institution | Author ← `HAS_AUTHOR` ← Authorship → `HAS_AFFILIATION` → Institution, using that same Authorship ← `HAS_AUTHORSHIP` ← Paper. |
| Institutions credited on papers about a topic | Topic ← `HAS_TOPIC` ← Paper → `HAS_AUTHORSHIP` → Authorship → `HAS_AFFILIATION` → Institution. Include unresolved authorships when evidenced. |
| Coauthors with a particular publication source | Author ← `HAS_AUTHOR` ← Authorship ← `HAS_AUTHORSHIP` ← Paper → `HAS_AUTHORSHIP` → another Authorship → `HAS_AUTHOR` → another Author; filter the same Paper's `HAS_SOURCE` edge. |
| Collected papers sharing an external reference | Paper → `CITES` → external Work ← `CITES` ← other Paper. Return R9 with the common Work ID. |
| Follow references to two hops | Use the bounded citation contract. Return each target with its shortest positive-length witness, hop count and stub status. |
| Compare source and topic coverage | Source ← `HAS_SOURCE` ← Paper → `HAS_TOPIC` → Topic → taxonomy ancestors. Use the primary flag only when the query asks for a primary source. |
| Retrieve instances of Work | Select direct Work memberships plus R2 results reached through the class hierarchy. Show direct versus inherited membership and the available collection role. |
| Find articles sharing a controlled keyword | Paper → `HAS_KEYWORD` → identified Keyword ← `HAS_KEYWORD` ← other Paper. Label search can find local observations but identity joins use keys. |
| Find papers reporting a method and their credited authors | Method ← `USES_METHOD` ← Paper → `HAS_AUTHORSHIP` → Authorship → `HAS_AUTHOR` → Author. Return evidence for the paper's reported method and the authorship, without attributing the procedure to a specific author. |
| Find institutions represented on papers that use a method under a research topic | Method ← `USES_METHOD` ← Paper → `HAS_AUTHORSHIP` → Authorship → `HAS_AFFILIATION` → Institution. Require `HAS_TOPIC` to the selected Topic on that same paper, or R4 for a selected broader category. Return the method, topic and authorship witnesses. |
| Find verified-use papers by author and publication affiliation | Author ← `HAS_AUTHOR` ← Authorship → `HAS_AFFILIATION` → selected Institution. Follow that authorship's owning Paper → `USES_METHOD` → Method and optionally filter its `HAS_TOPIC`. |
| Compare a method's discovery signals with reported use within a topic | Select papers with the relevant `HAS_TOPIC`. Retrieve descriptor paths via `HAS_TOPIC` or `HAS_KEYWORD` then `DESCRIBES_METHOD`, and text or usage evidence via `MENTIONS_METHOD` or `USES_METHOD`. Return the evidence levels independently, including unknown usage when no accepted usage evidence is available. |

## Proposed tests

These are future implementation checks. Fixtures should use small synthetic IDs and relationships. Snapshot expectations below come only from the cleaned data inspection.

| Scenario | Expected behavior and verification |
| --- | --- |
| 1. Snapshot import | Load 100 distinct article keys and compare relationship counts with the observed input, including 382 authorships, 520 institution links, 332 source links and 9,567 citations. Check edge evidence against input pointers. |
| 2. Inherited Work classification | Give a collected paper direct `ResearchPaper` membership. Verify R2 returns `Work` and `Entity` with a known class path. Verify a citation-only Work does not gain `ResearchPaper` membership. |
| 3. Class cycle and incompatible inheritance | Submit `ResearchPaper IS_A Work` plus its reverse, a separate self-loop and an acyclic Author → Institution subclass link. Verify validation fails and the malformed declarations stay out of the rule graph. |
| 4. Distinct class and taxonomy axes | Attempt `IS_A` between two taxonomy individuals and a direct Subfield → Domain `PART_OF`. Check both signatures are rejected. Confirm a valid direct topic-to-subfield parent link remains queryable. |
| 5. Taxonomy multi-hop | Build Topic → Subfield → Field → Domain and attach a paper. Check field and domain results include the full witness and no direct paper-to-domain `HAS_TOPIC` edge. |
| 6. Conflicting parents and incomplete rows | Supply two identified parents for one child and a row with a missing intermediate level. Check conflict evidence is retained, neither contested parent is active, and the incomplete row creates no shortcut. |
| 7. Publication-specific affiliation | Reuse an author on two articles with distinct institutions. Verify the author–institution–paper query returns only the matching per-paper pair and an unconditional Author → Institution edge fails validation. |
| 8. Unresolved authorship | Place the same unlinked label on two articles and attach an institution to one row. Verify distinct deterministic Authorship keys, no Author node for the label and a valid R7 result for the evidenced paper only. |
| 9. Optional data gaps | Supply a valid article without DOI, author institutions or sources. Check it is kept, optional properties and edges are absent, and missing-data queries label the result as unobserved. |
| 10. Internal/external Work identity | Cite one collected article and one external ID. Verify one Work per ID, the expected classes and both citation facts. Import a validated article for the external ID in a second fixture run and verify its incoming links retain the same key. |
| 11. Citation paths and cycles | Use A → B → C and B → A. Verify C and the seed A are reachable at depth two, no A → C direct citation appears, and no vertex is expanded again because of the cycle. Test a self-loop as a one-hop return. |
| 12. Source role scope | Give two papers the same source with different flags. Verify flags remain local to each edge. Give a third paper two primary candidates and verify both evidence rows survive without an authoritative primary result. |
| 13. Same label, different IDs | Import two institutions or keywords with equal labels and different IDs, then repeat one link with new evidence. Verify distinct nodes and one logical fact for the repeated ID and endpoints. |
| 14. Invalid endpoint and attribute | Attempt a Topic → Author `HAS_AUTHOR`, a citation to an Institution and a text value for Boolean `is_primary`. Verify each fails validation. |
| 15. Unsupported method inference | Attach a topic and keyword to an article and approve descriptor mappings. Verify descriptor discovery succeeds while both paper–method edges remain absent. Adding a reference to a work that used a method also supplies no usage claim for the citing article. |
| 16. Proof and merge audit | Force a repeated scalar with differing values under the same ID and a conclusion with two witness paths. Verify both scalar observations are auditable, one result can retain both proofs and input order changes do not merge unrelated keys. |
| 17. Controlled method identity | Accept a synthetic vocabulary entry and rename its display label in a later release. Verify its structured key survives a JSON round trip, historic evidence resolves to its release, and invalid, retired or unregistered accessions are rejected for new assertions. |
| 18. Text mentions and performed methods | Use synthetic reviewed passages describing a performed procedure, prior work and planned work respectively. Verify the performed claim qualifies for `USES_METHOD` with required evidence. Each unambiguous passage can support a separately recorded mention. The prior-work and planned claims remain mentions only. |
| 19. Ambiguous terminology | Supply a synthetic source with “LR” or “cross-validation” and no resolving details. Verify the assessment is ambiguous, with no specific accession edge. Add explicit resolving context and verify the reviewer can approve the correct accession and evidence level. |
| 20. Missing and inadequate evidence | Submit a title-level candidate, an inaccessible source and a structured keyword field presented as usage. Check the article remains and that coverage or review state is exposed without usage. Reject a submitted usage assertion with no attributable locator. |
| 21. Contested usage | Use synthetic conflicting assessments for the same study scope plus an uncontested procedure in a different scope. Verify the disputed scope is withheld, both records remain auditable, and the uncontested scope remains queryable. |
| 22. Method–author–institution–topic join | Give one author different institutions on two papers, with accepted method evidence and the selected topic on only one. Verify the query returns the matching paper and institution with its evidence, without transferring the association to the other publication. |
| 23. Method endpoint and evidence validation | Try Research Topic → Research Method `USES_METHOD`, Research Paper → Research Method `DESCRIBES_METHOD`, and a `MENTIONS_METHOD` assertion backed only by a descriptor mapping. Verify each fails. |
| 24. Citation tie-breaking and limits | Insert two equal-length routes to one target in different input orders, plus a shorter direct route to another target and an external stub. Verify witness selection by hop count then lexicographic path, result ordering, stable output, stub termination and explicit truncation under restrictive work and result budgets. Reject invalid depths. |
| 25. Selective views and evidence | Query a limited method or citation neighborhood with duplicate provenance for one returned edge. Verify stored graph facts do not grow after the query, truncation is surfaced, and all evidence attached to the returned witness remains available. |
| 26. Explicit structured method evidence | Supply a synthetic field whose documented semantics and reviewed attribution identify a procedure performed by the work. Verify the accepted field can support `USES_METHOD` and preserves its field locator. Without a reviewed passage, `MENTIONS_METHOD` remains absent. |

## Assignment traceability matrix

| Requirement | Design location | Proposed verification |
| --- | --- | --- |
| Semantic networks | Semantic network diagram and directed predicate catalogue | Check diagram endpoints against the catalogue and exercise typed paths in tests 1, 4 and 14. |
| Nodes | Entity definitions, identifier policy and Work roles | Tests 1, 8, 10, 13 and 17 cover node identity and local keys. |
| Labelled links | Semantic relationships and evidence on direct facts | Tests 4, 7, 12, 14 and 23 check meaning, direction, attributes and valid endpoints. |
| `IS_A` | Class hierarchy diagram, I6 and R1 | Tests 2–4 check subclass direction and invalid hierarchies. |
| `INSTANCE_OF` | Class mappings, I6 and R2 | Tests 2, 10 and 17 check direct types and compatible classifications. |
| Inheritance | R1 and R2, with application constraints independent of derivation | Tests 2 and 3 verify ancestor membership and rejection of cycles or incompatible types. |
| Knowledge graph traversal | Bounded citation and typed path contracts | Tests 5, 11, 24 and 25 check hop limits, witness ordering and selective views. |
| Knowledge queries | Multi-hop query catalogue with witness paths | Tests 5, 7, 16 and 22 check query joins and supporting evidence. |
| Research methods | Research Method vocabulary, I11–I13 and the evidence workflow | Tests 15, 17–23 and 26 check descriptor discovery, mentions, usage and boundaries of verification. |
| Testing | Proposed tests and snapshot baselines | Use synthetic fixtures and actual input counts as appropriate. These are specifications for implementation. |

## Technology comparison and recommendation

| Criterion | Standard-library adjacency maps | NetworkX `MultiDiGraph` | RDFLib with RDF/RDFS vocabulary |
| --- | --- | --- | --- |
| Semantic correctness | Explicit node and edge records; all semantics and indexes owned by the project. | Typed, directed property graph with keyed edges; schema and validation remain explicit application responsibilities. | Native IRIs and triples; `rdf:type` and `rdfs:subClassOf` align with class membership and hierarchy. Edge-local evidence and flags require a separate statement/relationship representation or provenance convention. |
| Reasoning | Handwritten closure and rule functions. | Handwritten rule views over approved edge types; built-in graph algorithms help with cycle checks. | SPARQL can express graph patterns and property paths. Plan an explicit entailment step or query views for inferred results; retain application constraints for cardinality and ingestion validation. |
| Multi-hop traversal | Implement forward/reverse indexes, bounds and witness extraction. | Typed predecessor/successor traversal is direct in Python; filter edge types before using general traversal algorithms. | SPARQL joins and property paths offer declarative traversal; retrieving detailed path witnesses and edge provenance requires explicit query structure. |
| Visualization | Export or render selected subgraph with custom code. | Produce selected directed subgraphs with edge attributes for a later visualization layer. | Query and export a selected RDF subgraph for rendering; node/edge display labels and evidence need mapping. |
| Testing and maintenance | Zero dependency, with more project code to test and maintain. | Small fixtures and straightforward assertions over canonical edges, conflicts and proof paths. | Triples and SPARQL fixtures are testable; vocabulary, serialization and observation modelling add decisions. |
| Viva explanation | Easy to draw; traversal infrastructure is owned by the student. | Show the three-node paper–authorship–author path, then explain a validated edge and one rule proof in Python. | Useful for demonstrating standards-based class semantics and declarative queries, with more syntax and provenance modelling to explain. |

Use **NetworkX `MultiDiGraph` as the selected representation**, with the predicate as edge key for each endpoint pair and evidence references attached as edge data. Keep a single authoritative graph, explicit validation functions and on-demand rule views. This supports publication-scoped edge metadata and auditable conclusions. An RDF export remains possible if interoperability becomes a requirement. [NetworkX MultiDiGraph](https://networkx.org/documentation/stable/reference/classes/multidigraph.html) · [NetworkX shortest paths](https://networkx.org/documentation/stable/reference/algorithms/shortest_paths.html) · [RDFLib querying with SPARQL](https://rdflib.readthedocs.io/en/latest/intro_to_sparql/) · [RDFLib property paths](https://rdflib.readthedocs.io/en/stable/apidocs/rdflib.paths/) · [W3C RDF Schema](https://www.w3.org/TR/rdf-schema/)

## Design review and decisions for approval

| Review area | Finding |
| --- | --- |
| Identity and duplication | Canonical IDs are shared across appearances. Article and external roles share one Work key. The 31 ID-less source rows and 18 unresolved authorships retain their evidence. Method accessions use a separate validated key namespace and preserve identity across label changes. |
| Relationship directions and constraints | Affiliation attaches to Authorship. Citation points from citing paper to cited Work. Direct taxonomy edges advance through adjacent levels. Only Keyword and Research Topic can supply descriptor mappings. The two textual and usage predicates start at a collected paper and require different evidence. |
| Inheritance and unsupported assumptions | Strict subclass ancestry and explicit rules constrain inheritance. The ResearchMethod class inherits from Entity. Citation reachability, topic indexing and coauthorship remain distinct conclusions with witnesses. Method use requires its own review, and current affiliation and bibliographic details for external works require additional evidence. |
| Compatibility with the cleaned data | All top-level and nested fields have a mapping. Optional values, missing IDs, observable taxonomy parents and source flags fit the declared shapes. Input counts and signature expectations can be checked before traversal. |
| Human decisions before implementation | Confirm the vocabulary seed entries and scopes, who can accept or adjudicate method evidence, and the proposed traversal budgets. Confirm any course export requirements independently of the selected NetworkX representation. |
| Remaining limitations | Identity resolution is bounded by supplied IDs. Cross-snapshot reconciliation of local rows, upstream conflict provenance, external work enrichment and historical affiliation dates need evidence or policy beyond this snapshot. Method assessment depends on traceable, lawfully accessible evidence and reviewer decisions. Performance budgets and the test matrix remain implementation specifications. |

For a viva, consider one paper with an author who lists two institutions. The authorship node connects that paper to the person and both institution observations. If the same person appears on another paper, the Author key is shared and the new Authorship has its own evidence. The same distinction holds for research classification. A paper can be retrieved under a domain by following its topic chain, and the resulting path explains exactly how the domain was reached.
