# PaperGraph final quality assurance

PaperGraph serves the validated local OpenAlex snapshot. The runtime opens the published enriched graph only after checking its build report and current authority files. The graph, paper profiles, analytics, evidence inspector, query results and exports share canonical graph keys. Frontend JavaScript, Cytoscape and Inter load from the local server.

## Run PaperGraph

From the project root in PowerShell, create a Python 3.13 environment if needed and install NetworkX before the offline demonstration.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install networkx==3.7
.\.venv\Scripts\python.exe -B -m src.run_explorer
```

Open `http://127.0.0.1:8765/` and use Ctrl+C in the server terminal to stop it. A fresh environment can install the packages from `requirements.txt` before the demonstration. The running application uses NetworkX and the Python standard library. The collection tools have separate dependencies and are unnecessary for running the existing snapshot.

## Verified behavior

- A validated graph publication is tied to its input snapshot and accepted method evidence. A server restart or a detected authority change invalidates earlier client state. Missing or malformed enrichment reports prevent startup.
- Each observed entity has one direct class membership. The class hierarchy supports inheritance without cycles. Inferred relationships are computed from labelled graph facts with recorded premises. Citation traversal retains direction and applies bounded canonical path selection.
- Method descriptors describe indexing, textual mentions record a term in context, and verified usage requires reviewed evidence of a paper's own procedure. The public snapshot retains the keyword-backed descriptor and its locator. Method use remains unknown where approved evidence is withheld.
- The server accepts loopback hosts and omits request parameters and unknown paths from its access log. An unreadable local asset gets a generic recovery message. Analytics reuses counts for a single validated server snapshot and keeps its authority checks.

## Reproduce verification

The pipeline verifier runs in scratch space and compares reconstructed artifacts with the preserved publication. It also checks each witness against directed authoritative edges and their evidence.

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -B -m src.verify_integration --report outputs/public_integration_report.json
ruff check --no-cache .
```

With the server running, use Node.js 22 or later and a local Chromium browser. Set `PAPERGRAPH_CHROME` when the installed browser is outside the verifier's default location.

```powershell
node tests/verify_explorer_browser.mjs http://127.0.0.1:8765 .venv/qa/explorer
node tests/verify_explorer_browser.mjs http://127.0.0.1:8765 .venv/qa/library library
node tests/verify_explorer_browser.mjs http://127.0.0.1:8765 .venv/qa/interaction interactive
```

The [public integration report](../outputs/public_integration_report.json) records replay, proof, API, and withholding checks. The `.venv` directory used above keeps temporary browser captures outside the distributable files. See the [performance report](performance_report.md) for the historical benchmark method and the [demo checklist](demo_checklist.md) for an offline walkthrough.

## Scope

The figures describe the collected snapshot. External work records lack uncollected outgoing references. Missing method-use evidence leaves that usage unknown. Abstracts are either withheld for redistribution or originally unavailable in this snapshot. Browser evidence comes from Chromium with viewport emulation, which leaves physical-device and other-browser testing outside this verification. Publisher links need connectivity when opened. The bundled interface and registered evidence remain usable offline.
