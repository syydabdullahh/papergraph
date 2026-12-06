# PaperGraph application architecture

PaperGraph connects research workspaces over one local, read-only snapshot. Syed Abdullah Bin Masood is the developer and project owner. Full paper profiles are linked from search and the Explorer.

## Run locally

```powershell
.\.venv\Scripts\python.exe -B -m src.run_explorer
```

The default address is `http://127.0.0.1:8765/`. Use `--port` to choose another loopback port. At startup the server validates the published enriched graph, vocabulary, review ledger, and evidence registries. It checks that the authority is current before and after read requests.

## Application routes

| Route | Workspace | What to do |
| --- | --- | --- |
| `/` | Home | Search entities and collected papers, select real nodes or edges in the live graph preview, or open a research question in Query Studio. |
| `/library` | Research Library | Browse and filter the 100 collected papers and review abstract availability. |
| `/graph` | Graph Explorer | Filter and expand a bounded subgraph, inspect evidence, follow proofs, and export the view. |
| `/queries` | Query Studio | Choose a validated question and parameters. Inspect ordered proof steps and export the complete result set or the visible graph. |
| `/analytics` | Research Analytics | Inspect annual publication counts, topic distribution, author and institution participation, citation destinations, graph distributions, and reviewed method coverage. |
| `/evidence` | Evidence Inspector | Inspect the approved keyword mapping, examine OpenAlex snapshot records, and replay authoritative query proofs. |
| `/paper` | Paper profile | Read full metadata, publication-specific credit, abstract availability, reviewed method categories, local citation links, and graph-supported related papers. |

The route registry in `src/run_explorer.py` supplies the shared `index.html` shell, page fragment, local stylesheet, and entry point. Graph Explorer and Query Studio reuse the same workspace, query controller, graph renderer, and contextual inspector. The full Evidence Inspector reuses the same evidence cards and proof timeline. `shell.js` and `shell.css` provide navigation, bundled Inter, theme, shared search, and keyboard controls. `ui.css` contains shared controls and visual components. Use `/` to focus global search and Tab to reach the skip link. The compact navigation menu closes on Escape.

Graph links use canonical identifiers and preserve the selected entity, filters, expansion scope, and layout within the browser history entry. Query Studio links preserve the scenario, parameters, and result index. The server reruns the query when a link is opened. History restores the route against current authority. Theme persists separately on the local origin. Layout animation respects reduced-motion preferences.

## Provenance and scope

`src/research_discovery.py` builds read models from the validated graph. The public raw snapshot contains no reconstructable abstracts. Profiles and library results distinguish text withheld for redistribution from text unavailable in the source snapshot. Related-paper results explicitly rank shared assigned topics. Unavailable fields remain marked as unavailable. External work labels use their OpenAlex identifiers when the snapshot has no title.

Analytics counts participation once per entity per collected paper. Papers may have multiple topics, authors, institutions, and references. Citation destinations count directed relationships to collected and external works. The citation count on a paper is the separate OpenAlex snapshot value. Method usage, textual mentions, and descriptor mappings are three distinct relationship categories. Missing reviewed evidence leaves method use unknown.

Query Studio delegates to the 13 existing scenarios. It retains search bounds, ordered witness paths, and proof provenance. The Evidence Inspector replays query links via the same validated query endpoint and distinguishes recorded steps from inferred conclusions. It can also display evidence for any valid entity or directed relationship selected in the Explorer or on a paper profile.

## Verification

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
ruff check --no-cache .
node tests/verify_explorer_browser.mjs http://127.0.0.1:8765
```

The browser verifier uses Node.js 22 or newer and local Chrome or Chromium. `PAPERGRAPH_CHROME` can point to an alternate executable. Pass an output directory when running the verifier to keep screenshots and sample exports outside the distributable files. See [system integration](system_integration.md) for the isolated pipeline replay and application checks.

The application serves a fixed collection. Chart ranks reflect that collection, including its coverage limits. Full citation data for external works requires information beyond this snapshot. Displayed results retain the query and graph limits documented for the Explorer.
