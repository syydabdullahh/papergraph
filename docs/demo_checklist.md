# Offline classroom demo checklist

## Before the demo

- From the project root, run `.\.venv\Scripts\python.exe -B -m src.run_explorer` in PowerShell. Wait for the loopback address, then open `http://127.0.0.1:8765/` in Chromium.
- Open Home and confirm that it displays 100 collected articles. Check theme switching and open Research Analytics to see 8,576 external work records and 9,567 direct citation links.
- Keep the local server terminal and public integration report available. The bundled UI and evidence work offline.

## Walkthrough

1. Search for `Machine learning models and bankruptcy prediction`. Open its paper profile and inspect an affiliation attached to a specific authorship.
2. Open the graph from the profile. Expand an authorship and check that its links and provenance remain directed.
3. Open the logistic regression descriptor in the Evidence Inspector and show the keyword locator. Explain that five text-backed relationships were withheld and verified use remains unknown.
4. In Query Studio run Q6, Explore Citation Paths, using its example. Select a result and open the proof to show the ordered premises, provenance and traversal scope. An external work can be a valid endpoint even when the collection has no records of its outgoing citations.
5. Run the Q11 example to show a valid empty verified-use query. Run Q13 to compare evidence levels and inspect the available descriptor path.
6. Export the visible graph as JSON and download the selected query results. Use browser Back to return to the earlier view and confirm the chosen theme remains active.

Stop the server with Ctrl+C after the demonstration.
