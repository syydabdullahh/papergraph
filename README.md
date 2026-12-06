# PaperGraph

**Research Paper Knowledge Graph Finder**  
Developed by **Syed Abdullah Bin Masood**

PaperGraph is a local research discovery and knowledge representation project. It turns a fixed OpenAlex metadata snapshot into a graph of papers, authorships, institutions, publication sources, research topics, methods, and citations. The interface lets researchers follow a connection back to its source record and see which recorded relationships support a query result or inferred conclusion.

## Features

| Workspace | What you can do |
| --- | --- |
| Home | View collection totals, find entities in the local snapshot, and explore a sample paper's connections. |
| Research Library | Browse, search, sort, and filter the 100 collected papers by their metadata. Open paper profiles with publication-specific author credit, affiliations, sources, and citations. |
| Graph Explorer | Expand bounded neighborhoods, filter by relationship or entity type, inspect directed edges, and switch between semantic group, force-directed, hierarchy, and circular layouts. Export the visible graph as JSON, SVG, or PNG with provenance. |
| Query Studio | Run 13 predefined queries, step through evidence paths, and download complete query results as JSON. |
| Research Analytics | Examine publication years, topic coverage, author and institution participation, citation destinations, and method evidence coverage within the collection. |
| Evidence Inspector | Inspect snapshot records and the reviewed keyword mapping, or replay the premises behind a query conclusion. |

## Technology stack

- The **backend** uses Python 3.13, the standard-library HTTP server, and NetworkX 3.7.
- The **frontend** uses HTML, CSS, browser JavaScript modules, bundled Cytoscape.js 3.33.1, and Inter. The interface uses local assets and requires no frontend build step.
- The **data layer** uses JSON snapshots, canonical OpenAlex identifiers, a controlled research-method vocabulary, and a review ledger.
- **Verification** uses Python `unittest`, an offline integration replay, and browser regression tests with Node.js and Chrome or Chromium.

## System architecture

```mermaid
flowchart TD
    subgraph build["Offline snapshot build and verification"]
        Raw["Public OpenAlex metadata snapshot"] --> Prep["Preprocess and validate records"]
        Prep --> Clean["Cleaned records and preprocessing report"]
        Clean --> BuildGraph["Build and round-trip the graph"]
        BuildGraph --> Base["Baseline graph and build report"]
        Raw --> Integrate["Validate and integrate method evidence"]
        Clean --> Integrate
        Base --> Integrate
        Review["Method vocabulary, review ledger, and evidence registry"] --> Integrate
        Integrate --> Enriched["Enriched graph and integration report"]
        Base --> Replay["Verify reasoning rules and query demonstrations"]
        Enriched --> Replay
    end

    subgraph runtime["Read-only application"]
        Validate["Validate and load the snapshot"]
        Validate --> Engines["Query and reasoning engines"]
        Validate --> Views["Graph, profile, library, and analytics views"]
        Engines --> Views
        Views --> HTTP["Shared pages and JSON API"]
        HTTP --- Local["Loopback HTTP server"]
        HTTP --- Hosted["Uvicorn ASGI server"]
        Browser["Browser interface and Cytoscape.js"] <--> Local
        Browser <--> Hosted
    end

    Raw --> Validate
    Clean --> Validate
    Base --> Validate
    Review --> Validate
    Enriched --> Validate
```

The offline workflow produces the graph artifacts and reports. Both servers validate the graph and its inputs at startup. Browser queries run against that validated snapshot. See the [application architecture](docs/application_architecture.md) and [integration workflow](docs/system_integration.md).

## Knowledge graph statistics

| Metric | Baseline graph | Public enriched graph |
| --- | ---: | ---: |
| Nodes | 10,596 | 10,600 |
| Directed relationships | 23,033 | 23,038 |
| Evidence records | 13,268 | 13,273 |
| Collected research papers | 100 | 100 |
| External work references | 8,576 | 8,576 |
| Direct citations within the collection | 38 | 38 |
| Direct citations to external works | 9,529 | 9,529 |
| Approved research-method definitions | 0 | 4 |
| Reviewed keyword-to-method mappings | 0 | 1 |

The public pipeline replay verified 116 proofs across nine inference rules. It ran 15 demonstrations covering all 13 query scenarios and verified 84 query witness paths and 69 query inference proofs. Figures come from the [baseline build report](outputs/graph_build_report.json), [enriched graph report](outputs/method_integration_report.json), and [public integration report](outputs/public_integration_report.json).

## Knowledge representation and reasoning

- A **typed directed multigraph** built with NetworkX `MultiDiGraph` stores typed nodes and predicate-labelled edges. Canonical OpenAlex identifiers join records where available. Structured identifiers preserve observations whose identity is scoped to a work.
- **Authorship nodes** connect each paper to its credited authors and their recorded affiliations. This preserves which institution was recorded for which author on which paper.
- **On-demand inference** uses nine rules covering subclass ancestry, inherited class membership, broader taxonomy, broader indexing, publication credit, citation reachability, institutional representation on a paper, coauthorship, and shared references. Inferred conclusions carry ordered proofs over recorded edges and are kept separate from the stored graph.
- **Directed citation traversal** uses breadth-first search with depth, result, and work limits. Query results include recorded premises, evidence references, and search scope. Missing evidence leaves a claim unknown.

See the [knowledge graph schema](docs/knowledge_graph_schema.md), [reasoning implementation](src/reasoning_engine.py), and [query catalogue](docs/query_engine.md).

## Project structure

```text
PaperGraph-Public/
├── data/                 # Public raw and cleaned data, vocabulary, and review inputs
├── docs/                 # Architecture, schema, query, and verification guides
├── outputs/              # Baseline and enriched graphs, query results, and reports
│   └── footer-verification/
├── src/                  # Preprocessing, graph construction, reasoning, queries, and HTTP server
├── tests/                # Python and Chromium regression tests
├── web/
│   └── explorer/         # Browser interface, templates, styles, and bundled assets
├── requirements.txt      # Python dependencies for the runtime and optional collection tools
└── README.md
```

## Installation and local startup

Run these commands from the project root. The included public snapshot is ready to serve after installing NetworkX. A normal local run requires no OpenAlex API key or frontend dependency installation.

**Windows PowerShell**

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install networkx==3.7
.\.venv\Scripts\python.exe -B -m src.run_explorer
```

**POSIX shell with Python 3.13**

```sh
python3.13 -m venv .venv
.venv/bin/python -m pip install networkx==3.7
.venv/bin/python -B -m src.run_explorer
```

Open [PaperGraph on loopback](http://127.0.0.1:8765/). Pass `--port 8777` to the server command if the default port is busy. Stop the server with **Ctrl+C**. The interface and snapshot work offline after installation. Opening an original paper or DOI can require an internet connection and publisher access.

For public hosting, use the separate [Render deployment guide](docs/deployment.md) and the [pinned deployment requirements](requirements-deploy.txt).

## Usage

1. Open **Research Library** and search for `Machine learning models and bankruptcy prediction`. Open the profile and inspect an affiliation attached to a specific authorship.
2. Choose **Explore graph**, select an edge, and open its evidence. Use the direction, depth, and relationship filters to keep the neighborhood focused.
3. In **Query Studio**, run **Q6** with the example parameters. Select a result and step through the citation path in the Evidence Inspector.
4. Run **Q13** to compare method evidence levels. The public snapshot supports a logistic regression keyword mapping. It records the mention and usage levels as unobserved for that paper.

## Testing and verification

Run the Python suite and offline replay from the project root. On POSIX, use `.venv/bin/python` in place of the PowerShell executable path.

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -B -m src.verify_integration --report .venv/qa/integration.json
.\.venv\Scripts\python.exe -B -m src.verify_release
```

The replay rebuilds the pipeline in a disposable directory, compares eight deterministic artifacts, and verifies proof witnesses, API behavior, and public evidence boundaries.

With the local app running, use **Node.js 22 or newer** and **Chrome or Chromium**. Set `PAPERGRAPH_CHROME` to your browser executable if it differs from the test runner's default.

```powershell
node tests/verify_explorer_browser.mjs http://127.0.0.1:8765 .venv/qa/explorer checks-only
node tests/verify_explorer_browser.mjs http://127.0.0.1:8765 .venv/qa/library library
node tests/verify_explorer_browser.mjs http://127.0.0.1:8765 .venv/qa/footer footer
```

See the [public integration results](outputs/public_integration_report.json) and [responsive footer results](outputs/footer-verification/footer-verification.json).

## OpenAlex attribution and public dataset limits

PaperGraph's scholarly metadata comes from a fixed OpenAlex snapshot. The public files are metadata-first derivatives of that snapshot and preserve canonical identifiers and available source provenance. OpenAlex makes its own data available under CC0. Rights to individual publications and text depend on the source and version. [OpenAlex](https://openalex.org/) · [OpenAlex license reference](https://help.openalex.org/data/licenses/)

- Library and entity search operate on the **bundled collection and its graph**. The 8,576 external work references are citation endpoints with limited metadata. Citation traversal ends at external stubs, and analytics describe the local snapshot.
- **Abstract text** is withheld for redistribution on 84 records. The other 16 records originally had no abstract. The public bundle also withholds five exact research excerpts and their associated reviewed relationships.
- The public graph contains **four approved method definitions** and one `DESCRIBES_METHOD` relationship. It contains zero verified `USES_METHOD` relationships and zero reviewed `MENTIONS_METHOD` relationships. A keyword mapping documents indexing. Scientific method use remains unknown without supporting evidence.

See the [public evidence record and rebuild order](docs/method_evidence_review.md).

## Privacy and security

- The public snapshot omits private reviewer identifiers, the author email addresses identified in the raw metadata, and the session value previously present in a publication-source URL. Scholarly names, canonical IDs, and recorded institutional affiliations are retained.
- Both servers expose read-only research operations and refuse requests tied to stale graph authority or a previous server instance. The offline entry point binds to `127.0.0.1`. The [production entry point](docs/deployment.md) adds explicit hostname validation, readiness checks, and resource limits.
- The application serves its browser assets locally. The public integration tests check all 100 profiles for abstract withholding and confirm that graph inspection and exports refuse the five withheld relationships.

## Future development

- Expand the curated collection through versioned snapshots with documented selection criteria and comparable verification reports.
- Add reviewed method assertions when their source evidence can be verified and redistributed, while preserving the distinction between descriptors, mentions, and demonstrated use.
- Extend query and traversal regression coverage with larger snapshots and additional browsers.

## License

PaperGraph's original source code and accompanying software documentation are licensed under MIT. Copyright 2026 Syed Abdullah Bin Masood. Bundled third-party software and fonts retain their own licenses. OpenAlex metadata and publication content follow their applicable source terms. The public snapshot withholds abstract and excerpt text whose redistribution remains unresolved. [MIT license](LICENSE) · [Third-party notices and dataset redistribution limitations](THIRD_PARTY_NOTICES.md#openalex-metadata-and-research-content)

## Developer and acknowledgements

**Syed Abdullah Bin Masood** developed PaperGraph and is its project owner. The project acknowledges OpenAlex for the source metadata, NetworkX for graph representation, Cytoscape.js for graph rendering, and Inter for typography. The bundled [Cytoscape.js notice](web/explorer/vendor/cytoscape-LICENSE.txt) and [Inter notice](web/explorer/vendor/inter-OFL.txt) accompany their respective assets.
