import {api, entityName, h, icon, number, relationshipName} from "./components.js";
import {GraphSurface} from "./graph.js";
import {entityLink, evidenceLink, graphLink, linkTo} from "./links.js";
import {snapshotStatus, startShell} from "./shell.js";

const $ = id => document.getElementById(id);
let preview;
let invalid = false;

function unavailable() {
  invalid = true;
  snapshotStatus("Snapshot unavailable", false);
  $("home-snapshot-facts").hidden = true;
  $("home-questions").hidden = true;
  $("home-topics").hidden = true;
  $("home-snapshot-note").textContent = "The local collection could not be validated.";
  $("preview-graph").hidden = true;
  preview?.setView({nodes: [], edges: []}, null, "focus");
  $("preview-caption").textContent = "";
  $("preview-selection").textContent = "";
  $("preview-status").hidden = false;
  $("preview-status").textContent = "Graph preview unavailable.";
  $("preview-fit").disabled = true;
  $("preview-details").hidden = true;
}

async function showLibraryTopics() {
  try {
    const data = await api("analytics");
    if (invalid || !data.topics.length) return;
    $("home-topics").querySelector("ul").replaceChildren(...data.topics.slice(0, 3).map(topic =>
      h("li", {}, h("a", {href: "/library?" + new URLSearchParams({topic: topic.key})}, entityName(topic)))));
    $("home-topics").hidden = false;
  } catch (error) {
    if (error.status === 409) unavailable();
  }
}

function previewSelection(type, record) {
  const details = $("preview-details");
  $("preview-selection").textContent = type === "edge" ? relationshipName(record.predicate) : entityName(record);
  details.href = type === "edge" ? evidenceLink(record.key) : entityLink(record);
  details.textContent = type === "edge" ? "Inspect evidence" : record.kind === "ResearchPaper" ? "Read paper profile" : "Open entity";
  details.hidden = false;
}

async function showPreview(scope) {
  const view = await api("neighborhood", scope);
  await document.fonts.ready;
  if (invalid) return;
  const root = view.nodes[0];
  if (!root) return;
  preview = new GraphSurface($("preview-graph"), {select: previewSelection, expand: node => location.assign(graphLink(node)), zoom() {}});
  preview.setView(view, root, "focus");
  $("preview-caption").textContent = `${view.nodes.length} entities · ${view.edges.length} recorded relationships`;
  $("preview-status").hidden = true;
  $("preview-fit").disabled = false;
  $("preview-fit").addEventListener("click", () => preview.fit());
  previewSelection("node", root);
}

async function start() {
  try {
    const state = await startShell({
      onSelect: node => location.assign(graphLink(node)), onTheme: () => preview?.theme(), onAuthorityError: unavailable,
    });
    if (invalid) return;
    const {graph_totals, predicates} = state;
    const counts = [["Research papers", graph_totals.collected], ["Direct citation links", predicates.find(item => item.name === "CITES").count],
      ["Papers with verified method use", graph_totals.method_usage]];
    $("home-snapshot-facts").replaceChildren(...counts.map(([label, value]) =>
      h("div", {}, h("dt", {}, label), h("dd", {}, number.format(value)))));
    $("home-snapshot-facts").hidden = false;
    $("home-snapshot-note").textContent = "A bounded research collection. External works are included as references. Method coverage reflects reviewed evidence.";
    const questions = [["Q6", "Where does a citation lead?", "Follow a recorded citation chain."],
      ["Q3", "Which institutions contribute to this topic?", "Trace credit and recorded affiliations through papers."],
      ["Q10", "Which papers used a particular method?", "Filter by verified use and see who authored each paper."]];
    $("home-questions").replaceChildren(...questions.map(([id, title, detail]) => h("a", {href: linkTo("/queries", {scenario: id})},
      icon("route"), h("span", {}, h("strong", {}, title), h("small", {}, detail)), icon("arrow-right"))));
    $("home-questions").hidden = false;
    await showPreview(state.default);
    void showLibraryTopics();
  } catch {
    unavailable();
  }
}

start();
