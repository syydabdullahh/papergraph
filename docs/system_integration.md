# PaperGraph system integration

PaperGraph serves the validated local OpenAlex snapshot on loopback. The application reads the published graph, evidence and review ledger. The offline preprocessing and build commands produce those inputs separately.

## Start and stop the application

From the project root, run the existing Python virtual environment.

```powershell
.\.venv\Scripts\python.exe -B -m src.run_explorer
```

Open `http://127.0.0.1:8765/`. Use `--port 8777` to select a different port. Use Ctrl+C in the server terminal to stop PaperGraph. Startup validates the graph and its report, the datasets, the vocabulary, the external evidence registry, and the review ledger before listening. If startup reports a missing or invalid file, restore that file from the approved snapshot and restart the server. An interrupted or outdated graph publication requires a matching graph and report.

## How the stages connect

| Stage | Integration contract |
| --- | --- |
| Preprocessing | Reads `data/raw_papers.json` and publishes the cleaned article records and validation report. Work IDs and author-specific affiliations survive preprocessing. |
| Graph construction | Validates the cleaned snapshot, builds its observed facts and provenance, and round-trips the baseline graph. The build report binds the graph to its SHA-256 checksum. |
| Method evidence | Validates the current vocabulary release, review ledger, and evidence sources. The separate enriched graph keeps verified use, textual mentions, and descriptor mappings distinct. |
| Reasoning and queries | Verifies the nine inference rules and runs the 13 query scenarios with ordered recorded steps, proof provenance, and bounded search. |
| Explorer and paper profiles | Use the same canonical entity and relationship keys. A collected paper’s profile and graph view resolve to the same work. Abstract availability comes from the public raw snapshot, which marks withheld texts separately from originally unavailable texts. |
| Home, Query Studio, Analytics, and Evidence Inspector | Use the same read-only endpoints. Analytics counts describe the local graph. Query results open their selected witness in the Evidence Inspector and can return to the same result. |
| Exports | Graph exports resolve the visible keys through the current server. Query Studio rechecks the current server and authority before exporting a cached result. |

The browser binds its requests to the server instance that supplied the snapshot. If the server has restarted or its files have changed, the API returns HTTP 409 and the affected view asks the user to reload or restart. Ambiguous labels also return HTTP 409 with candidate identities. Invalid request bodies and malformed keys return HTTP 400. Missing entities return HTTP 404. When a response cannot be read, the affected page ends its loading state and explains how to recover.

## Reproduce the checks

Run the offline checks from the project root. The pipeline verifier rebuilds in a disposable directory. Save the public verification results using the report path below. It uses the existing local inputs, compares the rebuilt datasets, graph and query artifacts against the protected publication, and starts a loopback server over the rebuilt graph. It also verifies that startup rejects incomplete publications and that an authority change blocks live requests.

```powershell
.\.venv\Scripts\python.exe -B -m src.verify_integration --report outputs/public_integration_report.json
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
ruff check --no-cache .
```

With PaperGraph running, run the browser verifier using Node.js 22 or later and local Chrome or Chromium. `PAPERGRAPH_CHROME` can point to the browser executable. The verifier defaults to `outputs/step51/`. An optional second command argument sets a different artifact directory.

```powershell
node tests/verify_explorer_browser.mjs http://127.0.0.1:8765
```

The browser checks cover the search-to-profile-to-graph journey, directed affiliation evidence, all query scenarios, exports, history, theme persistence, and responsive layouts. The suite also injects unreadable and stale responses to exercise UI recovery. The Python integration tests exercise the actual HTTP boundary and server-instance change.

The application serves the fixed collection and its reviewed evidence. External works can lack titles and other metadata. Citation searches and graph views remain bounded, and unavailable evidence leaves method usage unknown.
