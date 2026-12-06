# PaperGraph Research Library

From the project root in PowerShell, start the local app and open `http://127.0.0.1:8765/library`.

```powershell
.\.venv\Scripts\python.exe -B -m src.run_explorer
```

If port 8765 is occupied, use `--port 8785` and open `http://127.0.0.1:8785/library`. The app runs against the existing local data and requires no new OpenAlex collection.

## Discover papers

Open **Research Library** from navigation or **Browse Research Papers** from Home. The initial view includes the whole collection and ranks it by citation count. Home also links to the three topics with the highest number of assigned papers in the local snapshot.

- Search by title, topic, keyword, author, institution, publication year, DOI, or method. Publication sources are also searchable. Words can match different metadata fields. Search accepts partial text and ignores case and accent differences. Use the arrow keys to choose a suggested term and Enter to apply it. Enter also submits a typed search when no suggestion is selected.
- Combine topic, author, institution, publication source, method with verified use, abstract availability, and publication year filters. The year limits are inclusive. **Clear filters** resets those selections and keeps the search and sort order.
- Sort by citations, publication year, or title. Ties use the normalized title and canonical paper ID. Papers with a missing numeric sort value follow papers with a recorded value.
- Use **Previous** and **Next** to browse ten results at a time. The URL records the applied search, filters, sort, and page. Browser Back restores that view after opening a paper profile.

Each result shows the original title, available author names, year, snapshot citation count, a recorded publication source, assigned topics, and abstract status. This public release withholds 84 abstracts for redistribution reasons. Sixteen abstracts were unavailable in the source snapshot. **View Paper Details** opens the existing profile. **Explore Knowledge Graph** opens the existing Explorer at the same work. **Open Original Paper** uses the recorded DOI or a recorded publication landing page. It requires internet access and may lead to a publisher access screen.

The library lists collected articles. An external citation stub remains available through applicable graph and citation views. Verified method use, reviewed textual mentions, and descriptor mappings appear separately when supported by the approved graph. The method filter uses verified usage edges. A search can discover an article through a textual mention or descriptor mapping while the preview shows exactly what the evidence supports.

## Data flow

`ResearchDiscovery` supplies publication-specific author credit, sources, topics, abstract status, and approved method edges from the same validated snapshot as the profile. `ResearchLibrary` caches a read-only index per running server instance. The index contains collected article metadata and canonical filter identifiers. Updates to the authority files trigger the existing stale-snapshot checks before results are served.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/library/options` | Available filters, their distinct paper counts, and publication years |
| `GET /api/library/suggestions?q=…` | Up to eight matching metadata terms with their categories |
| `POST /api/library` | Search, combined filters, sort, and pagination using `q`, `filters`, `sort`, and `page` |

The browser uses HTML form controls and local assets. Scholarly metadata and abstract availability statuses are available offline. Full publication text and publisher access depend on the external source.

## Verification

Run the existing suite and the library-specific browser audit against a running instance. Set `PAPERGRAPH_CHROME` when using a different installed Chromium executable.

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
ruff check --no-cache .
node tests/verify_explorer_browser.mjs http://127.0.0.1:8785 outputs/step52_2
node tests/verify_explorer_browser.mjs http://127.0.0.1:8785 outputs/step52_2 library
```

The library browser audit traverses the full result list, checks each rendered preview and destination, and exercises the homepage entry points, search, suggestions, every filter and sort option, history, and the paper actions. It verifies external link dispatch with external name resolution disabled. See the [public integration report](../outputs/public_integration_report.json) for the corresponding API checks.
