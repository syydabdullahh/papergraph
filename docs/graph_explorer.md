# Step 49.2 · PaperGraph Explorer

Start the read-only Explorer from the project root. Open the loopback URL printed by the server.

```powershell
.\.venv\Scripts\python.exe -B -m src.run_explorer
```

The default Explorer URL is `http://127.0.0.1:8765/graph`. The root address opens the PaperGraph Home page. Use `--port` if that port is occupied and `--reviews` to supply the current approved ledger. The server validates the published enrichment through Step 47 before serving data. If the authority or graph files change while it runs, the API requires a restart and revalidation. See the [application architecture](application_architecture.md) for shared navigation and future page interfaces.

## Workspace

- Use the search field or `/` to find an entity by name, short OpenAlex ID, full canonical ID or method accession. Use the arrow keys and Enter to select a suggestion. Search shows available context and includes identifiers when they help distinguish ambiguous names. The inspector keeps the full identifier and metadata under Advanced details.
- Use the Explore panel to set depth, direction, node types and predicates. Select a node or arrow to inspect its metadata and source evidence. Expand a node from the inspector or double-click it on the canvas.
- Pan, drag, zoom and fit. Choose Semantic groups, Force-directed, Hierarchy or Circular. Rearrange graph reapplies the selected layout. Label visibility cycles through Auto, All and Off. Fullscreen uses the entire browser viewport when native fullscreen is unavailable. Reset restores the starting paper and traversal controls.
- Use Queries to run any Step 48 scenario. Select an individual result, choose a path and advance its steps. The inspector timeline distinguishes the traveled direction from the asserted edge. Query edits, replacements and failures invalidate the previous result and its export state.
- Open Links in the inspector to browse relationship groups by predicate and direction. Each group reports the full count and can page through every recorded neighbor. Evidence records include available source versions, locators and review information. DOI links and copy controls sit in Overview.
- Export the current view as a 3× PNG, SVG or JSON. PNG embeds UTF-8 provenance in an `iTXt` chunk. SVG embeds it in `metadata`. JSON records the visible identities, directed predicate keys, layout positions, legend and full provenance. Image exports add a visible legend and follow the current label setting. Semantic group backgrounds appear in the interactive view and SVG. The PNG records the rendered nodes and links and embeds group data in its metadata.

The default neighborhood starts at the collected paper *Machine learning models and bankruptcy prediction*. The root traversal is bounded to three hops. Up to 12 visible expansion anchors add one hop each within a shared budget of 90 visible nodes, 160 visible relationships, and 3,500 edge examinations. The server recomputes the root and expansions together when filters change and counts each encountered omitted relationship once. The footer describes that scoped exploration. Filters operate on intermediate nodes as well as endpoints, so hiding authorships also hides affiliation paths through them. The canvas preserves surviving node positions and the viewport when filtering or expanding the same root. Query paths are admitted whole or marked omitted.

Authorship-specific affiliations keep their intermediate keys. Incoming traversal retains asserted arrow direction. Work stubs have a distinct dashed border and may lack a title. Descriptors, mentions and accepted usage retain their separate predicates. Inferences appear as rule conclusions associated with highlighted asserted paths. The public snapshot contains four approved method definitions, one keyword-backed descriptor, zero verified method-use assertions, and zero textual-mention assertions. Missing evidence leaves method use unknown.

## Graph layouts

Semantic groups place authorship and recorded affiliation together and reserve separate areas for research concepts, methods, sources and citations. In dense views, citation targets have their own region and arrows from the focused paper approach it along a shared corridor. The regions only affect drawing. Each arrow keeps its original direction, identity and provenance. Reasoning views place the selected witness along the center of the canvas in traversal order.

The force-directed view starts at the semantic positions. It balances repulsion, attraction between recorded neighbors and a gentle pull toward the starting positions. The solver uses a fixed iteration budget and the same input yields the same layout. User-initiated layout changes animate unless reduced motion is enabled. Auto labels prioritize papers, selected entities, methods and the visible proof, then fit other labels into available space. Hover over a node or arrow for its full label. Use the legend to distinguish recorded direction, reviewed mentions, descriptor mappings and verified method use.

## Technology and page boundaries

The loopback server uses Python's standard library. `graph_explorer.py` adapts the already validated NetworkX graph and QueryEngine; it does not persist inferred or presentation edges. Browser ES modules separate rendering, reusable components, evidence inspection and export. This keeps a component-based structure with no frontend build step or runtime CDN. The stylesheet supplies light and dark palettes, Inter typography, restrained accent color, and shared controls.

The locally bundled renderer is Cytoscape.js 3.33.1 and the typeface is Inter 4.1. Their MIT and OFL notices are in `web/explorer/vendor`. [Cytoscape.js release](https://github.com/cytoscape/cytoscape.js/releases/tag/v3.33.1) · [Inter release](https://github.com/rsms/inter/releases/tag/v4.1)

| Page | Intended responsibility |
| --- | --- |
| Home | Snapshot overview, entity search and Explorer entry point |
| Graph Explorer | Bounded visual exploration and selected proofs |
| Query Studio | Dedicated query composition and result comparison |
| Research Analytics | Aggregate views derived from the snapshot |
| Evidence Inspector | Cross-paper provenance review using the shared inspector components |

The Explorer's contextual query and evidence panels relate to the visible canvas. Query Studio and Evidence Inspector also have dedicated workspaces, and the contextual Inspector links to the full paper profile.

## Verification

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
node tests/verify_explorer_browser.mjs http://127.0.0.1:8765
```

Use Node.js 22 or later for the browser verifier, with a local Chromium installation. If Chrome is in another location, set `PAPERGRAPH_CHROME` to its executable. The verifier launches a temporary headless profile, operates the running page through Chromium DevTools, and writes screenshots, sample exports and measurements to `outputs/step51`. The Python suite checks authoritative edges, expansion statistics, connection pagination, query evidence, exports and stale authority. Browser checks cover both themes across four desktop sizes and tablet and mobile viewports. See [system integration](system_integration.md) for startup and replay details.

The loopback service is intended for local exploration. It uses a single validated snapshot, and search, traversal and exports stay bounded to that snapshot. SVG uses the displayed Cytoscape shapes, edge curves and label placement, and embeds the bundled font. Third-party SVG viewers can still substitute fonts if they ignore embedded fonts.
