import {api, countLabel, entityName, h, icon, keyText, limitName, number, pretty,
  relationshipName, replaceContent, symbol, typeName} from "./components.js";
import {downloadGraph} from "./exports.js";
import {GraphSurface} from "./graph.js";
import {Inspector} from "./inspector.js";
import {graphLink, linkTo, linkValue} from "./links.js";
import {entitySearch} from "./search.js";
import {snapshotStatus, startShell} from "./shell.js";

const $ = id => document.getElementById(id);
const count = value => number.format(value);
const studio = document.body.classList.contains("page-studio");
const state = {view: null, root: null, query: null, kinds: new Set(), predicates: new Set(),
  depth: 2, direction: "out", expansions: [], viewRequest: 0, inspection: 0};
let graph, inspector, configuration, toastTimer;

const queryNames = {
  Q1: ["Explore a research field", "Follow topic ancestry to find papers indexed under a field or domain."],
  Q2: ["Papers by affiliation", "Match an author to the institution recorded on the same authorship."],
  Q3: ["Institutions by topic", "Find institutions represented in papers directly assigned to a topic."],
  Q4: ["Coauthors by source", "Find researchers credited on the same paper with the selected publication source."],
  Q5: ["Common external references", "Find other collected papers that cite the same external works."],
  Q6: ["Explore citation paths", "Follow citations in their recorded direction and inspect the shortest path the search can verify."],
  Q7: ["Source and topic coverage", "Explore papers and their classified topics in a publication source."],
  Q8: ["Explore work categories", "Inspect Work class membership and distinguish collected articles from external works."],
  Q9: ["Papers with shared keywords", "Find collected papers connected by the same identified keywords."],
  Q10: ["Verified method use", "Find papers with accepted usage evidence and their credited authors."],
  Q11: ["Methods by topic and institution", "Find institutions on papers with verified method use under a topic."],
  Q12: ["Methods by author affiliation", "Combine a verified method relationship with publication-specific affiliation."],
  Q13: ["Compare method evidence", "See descriptor, mention and usage evidence separately for the selected topic."],
};
const queryCategories = {
  "Topics and sources": ["Q1", "Q3", "Q7", "Q9"], "Authorship and affiliation": ["Q2", "Q4"],
  "Citations and work records": ["Q5", "Q6", "Q8"], "Method evidence": ["Q10", "Q11", "Q12", "Q13"],
};

const filterGroups = {
  kinds: [
    ["Publications", ["ResearchPaper", "Work", "PublicationSource"]],
    ["People and affiliations", ["Author", "Authorship", "Institution"]],
    ["Research concepts", ["ResearchTopic", "Subfield", "Field", "Domain", "Keyword", "ResearchMethod"]],
    ["Schema", ["KnowledgeClass"]],
  ],
  predicates: [
    ["Publication links", ["CITES", "HAS_SOURCE", "HAS_KEYWORD", "HAS_TOPIC"]],
    ["Contributions", ["HAS_AUTHORSHIP", "HAS_AUTHOR", "HAS_AFFILIATION"]],
    ["Method evidence", ["DESCRIBES_METHOD", "MENTIONS_METHOD", "USES_METHOD"]],
    ["Classification", ["IS_A", "INSTANCE_OF", "PART_OF"]],
  ],
};

function toast(message) {
  $("toast").textContent = message;
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $("toast").hidden = true; }, 3400);
}

function message(text, error = false) {
  $("graph-message").hidden = !text;
  $("graph-message").dataset.error = String(error);
  $("graph-message").textContent = text || "";
}

function showError(error) {
  if (error.status === 409 && !error.candidates?.length) {
    snapshotStatus("Authority changed", false);
    $("workspace").dataset.stale = "true";
    state.viewRequest++;
    state.inspection++;
    state.queryPending = false;
    state.query = null;
    $("query-results").replaceChildren();
    $("query-form").querySelector("button[type=submit]").disabled = false;
    $("proof-controls").hidden = true;
    if (graph) renderView({nodes: [], edges: [], scope: {}}, null);
    inspector?.showQuery(null);
    state.view = null;
    $("view-name").textContent = studio ? "Query Studio" : "Knowledge Graph";
    delete $("view-name").dataset.query;
    $("visible-counts").textContent = "Snapshot unavailable";
    $("scope-status").textContent = "";
    $("coverage").textContent = "";
  }
  message(error.message, true);
}

function describeScope(scope = {}) {
  const omitted = scope.omitted || {};
  const reasons = [];
  if (omitted.filtered) reasons.push(`${count(omitted.filtered)} filtered`);
  if (omitted.depth_boundary) reasons.push(`${count(omitted.depth_boundary)} beyond the selected depth`);
  if (omitted.whole_paths) reasons.push(`${countLabel(omitted.whole_paths, "whole path")} omitted`);
  if (scope.expansions?.length) reasons.push(`${countLabel(scope.expansions.length, "entity", "entities")} expanded`);
  const limits = ["node_limit", "edge_limit", "scan_limit"].filter(key => omitted[key]).map(limitName);
  if (limits.length) reasons.push(limits.join(", "));
  if (scope.truncated) reasons.unshift("Display Limit Reached");
  return reasons.join(" · ");
}

function scopeStatus() {
  const view = state.view;
  if (!view) return;
  $("visible-counts").replaceChildren(h("strong", {}, countLabel(view.nodes.length, "node")), " · ",
    h("strong", {}, countLabel(view.edges.length, "relationship")));
  const search = state.query?.search;
  const note = search?.truncated ? "Search limit reached · " + search.stop_reasons.map(limitName).join(", ") : "";
  const output = [note, describeScope(view.scope)].filter(Boolean).join(" · ");
  $("scope-status").textContent = output ? "· " + output : "";
  $("scope-status").title = output;
  $("view-name").title = view.elapsed_ms == null ? "" : `Extracted in ${view.elapsed_ms} ms`;
}

function renderLegend(view) {
  const kinds = [...new Set(view.nodes.map(node => node.kind))];
  const important = ["ResearchPaper", "Author", "Institution", "ResearchTopic", "ResearchMethod", "Work"];
  const sorted = [...important.filter(kind => kinds.includes(kind)), ...kinds.filter(kind => !important.includes(kind))];
  const item = kind => h("span", {class: "legend-item"}, symbol(kind), typeName(kind));
  $("legend").replaceChildren(...sorted.slice(0, 4).map(item), h("details", {class: "legend-key"},
    h("summary", {}, "Legend"), h("div", {class: "surface legend-body"}, sorted.map(item),
      h("span", {class: "legend-item"}, h("i", {class: "line-key"}), "Recorded direction"),
      h("span", {class: "legend-item"}, h("i", {class: "line-key verified"}), "Verified method use"),
      h("span", {class: "legend-item"}, h("i", {class: "line-key mention"}), "Textual mention"),
      h("span", {class: "legend-item"}, h("i", {class: "line-key descriptor"}), "Descriptor mapping"))));
  $("legend").hidden = !kinds.length;
}

function renderView(view, root, preserve = false) {
  state.view = view;
  graph.setView(view, root, $("layout").value, preserve);
  $("view-focus").textContent = root ? entityName(root) : state.query ? queryNames[state.query.query_id][0] : "";
  scopeStatus();
  renderLegend(view);
  $("export-menu").querySelector("summary").setAttribute("aria-disabled", String(!view.nodes.length));
  message(view.nodes.length ? "" : "No matches for these query parameters.");
}

function setPanel(panel, visible) {
  const changed = $("workspace").classList.contains(panel + "-hidden") === visible;
  $("workspace").classList.toggle(panel + "-hidden", !visible);
  $(panel === "filters" ? "show-filters" : "show-inspector").hidden = visible;
  $(panel === "filters" ? "navigation" : "inspector").inert = !visible;
  if (changed) requestAnimationFrame(() => graph?.fit());
}

function selectTab(tab) {
  const queries = tab === "queries";
  if (!studio) {
    $("queries-tab").setAttribute("aria-pressed", String(queries));
    $("explore-tab").setAttribute("aria-pressed", String(!queries));
  }
  $("queries").hidden = !queries;
  $("explore").hidden = queries;
}

async function inspect(type, record) {
  const nonce = ++state.inspection;
  setPanel("inspector", true);
  try {
    const detail = await api("inspect", {[type]: record.key});
    if (nonce !== state.inspection) return;
    inspector.show(detail);
    rememberGraphScope();
  } catch (error) {
    if (nonce === state.inspection) showError(error);
  }
}

async function pick(node) {
  if (graph.cy.getElementById(node.id).nonempty()) {
    graph.select(node.id);
    return inspect("node", node);
  }
  if (node.kind !== "ResearchPaper") {
    state.direction = "both";
    state.predicates = new Set(configuration.predicates.map(predicate => predicate.name));
    syncControls();
  }
  setPanel("inspector", true);
  selectTab("explore");
  return neighborhood(node.key, true);
}

const neighborhoodParams = (seed, expansions = state.expansions) => ({
  seed, expansions, depth: state.depth, direction: state.direction, kinds: [...state.kinds], predicates: [...state.predicates],
});

function rememberGraphScope() {
  if (studio || state.query || !state.root) return;
  const record = inspector.record;
  history.replaceState({...history.state, graphScope: {
    ...neighborhoodParams(state.root.key), layout: $("layout").value,
    selection: record ? {type: record.type === "entity" ? "node" : "edge", key: record.key, id: record.id} : null,
  }}, "");
}

async function neighborhood(seed = state.root?.key ?? configuration.default.seed, inspectRoot = false) {
  const nonce = ++state.viewRequest;
  const preserve = !state.query && keyText(seed) === keyText(state.root?.key);
  state.query = null;
  $("proof-controls").hidden = true;
  state.queryPending = false;
  $("query-form").querySelector("button[type=submit]").disabled = false;
  state.inspection++;
  if (!preserve) {
    inspector.showQuery(null);
    if (keyText(seed) !== keyText(state.root?.key)) state.expansions = [];
  }
  message("Finding connected entities…");
  try {
    const view = await api("neighborhood", neighborhoodParams(seed));
    if (nonce !== state.viewRequest) return;
    state.root = view.nodes[0];
    $("view-name").textContent = "Knowledge Graph";
    renderView(view, state.root, preserve);
    const selection = inspector.record && graph.cy.getElementById(inspector.record.id).nonempty();
    if (!selection) inspector.showQuery(null);
    if (inspectRoot && !selection && !$("workspace").classList.contains("inspector-hidden")) {
      await inspect("node", state.root);
    }
    rememberGraphScope();
  } catch (error) {
    if (nonce === state.viewRequest) { console.error(error); showError(error); }
  }
}

async function expand(node) {
  if (!state.view || state.query) return pickForNeighborhood(node);
  if (state.expansions.some(anchor => keyText(anchor) === keyText(node.key))) {
    toast("This anchor is already expanded.");
    return;
  }
  if (state.expansions.length >= configuration.limits.expansions) {
    toast("Expansion limit reached. Reset or focus a new entity.");
    return;
  }
  const nonce = ++state.viewRequest;
  const anchors = [...state.expansions, node.key];
  message("Expanding the selected entity…");
  try {
    const next = await api("neighborhood", neighborhoodParams(state.root.key, anchors));
    if (nonce !== state.viewRequest) return;
    const previous = new Set(state.view.edges.map(edge => edge.id));
    if (!next.edges.some(edge => !previous.has(edge.id))) toast("No additional relationships within the current scope.");
    state.expansions = anchors;
    renderView(next, state.root, true);
    graph.select(node.id);
    rememberGraphScope();
  } catch (error) {
    if (nonce === state.viewRequest) showError(error);
  }
}

function pickForNeighborhood(node) {
  selectTab("explore");
  if (node.kind !== "ResearchPaper") {
    state.direction = "both";
    state.predicates = new Set(configuration.predicates.map(item => item.name));
    syncControls();
  }
  return neighborhood(node.key, true);
}

function syncControls() {
  for (const [field, entries] of [["kinds", configuration.kinds], ["predicates", configuration.predicates]]) {
    const selected = state[field];
    const parent = $(field);
    const change = () => {
      syncControls();
      neighborhood(undefined, true);
    };
    const all = h("button", {class: "text-button", type: "button", click: () => {
      state[field] = new Set(entries.map(item => item.name)); change();
    }}, "All");
    const reset = h("button", {class: "text-button", type: "button", click: () => {
      state[field] = new Set(field === "predicates" ? configuration.default.predicates : []); change();
    }}, field === "predicates" ? "Restore preset" : "Clear");
    const openGroups = new Set([...parent.querySelectorAll("details[open]")].map(group => group.dataset.group));
    const initial = !parent.children.length;
    const itemByName = new Map(entries.map(item => [item.name, item]));
    const row = item => {
      const title = field === "kinds" ? typeName(item.name, true) : relationshipName(item.name);
      const checkbox = h("input", {type: "checkbox", checked: selected.has(item.name), "aria-label": title,
        change: event => {
          if (event.target.checked) selected.add(item.name); else selected.delete(item.name);
          $(field === "kinds" ? "kind-count" : "predicate-count").textContent = `${selected.size}/${entries.length}`;
          neighborhood(undefined, true);
        }});
      return h("label", {class: "filter-item", title}, checkbox, field === "kinds" && symbol(item.name),
        h("span", {}, title), h("small", {}, count(item.count)));
    };
    parent.replaceChildren(h("div", {class: "filter-actions"}, all, reset),
      ...filterGroups[field].map(([name, keys], index) =>
        h("details", {class: "filter-group", "data-group": name, open: initial ? index === 0 : openGroups.has(name)},
          h("summary", {}, icon("chevron-right"), name), keys.map(key => row(itemByName.get(key))))));
    $(field === "kinds" ? "kind-count" : "predicate-count").textContent = `${selected.size}/${entries.length}`;
  }
  $("direction").value = state.direction;
  for (const button of $("depth").querySelectorAll("button")) {
    button.setAttribute("aria-pressed", String(Number(button.dataset.depth) === state.depth));
  }
}

function resetControls() {
  selectTab("explore");
  setPanel("filters", true);
  setPanel("inspector", true);
  state.depth = configuration.default.depth;
  state.direction = configuration.default.direction;
  state.expansions = [];
  state.root = null;
  state.kinds = new Set(configuration.kinds.map(entry => entry.name));
  state.predicates = new Set(configuration.default.predicates);
  $("layout").value = "focus";
  graph.mode = "auto";
  $("labels").setAttribute("aria-pressed", "false");
  $("labels").title = "Labels · Auto";
  syncControls();
}

function reset() {
  if (studio) {
    editQuery();
    resetControls();
    return openStudio();
  }
  const url = new URL(location.href);
  if (url.searchParams.has("focus")) {
    url.searchParams.delete("focus");
    history.replaceState(history.state, "", url);
  }
  resetControls();
  return neighborhood(configuration.default.seed, true);
}

let removeQuerySuggestions = [];

function populateQuery(values = null) {
  for (const remove of removeQuerySuggestions) remove();
  removeQuerySuggestions = [];
  const id = $("query-choice").value, spec = configuration.queries.find(item => item.id === id);
  $("query-description").textContent = queryNames[id][1];
  const fields = $("query-fields");
  fields.replaceChildren();
  for (const [field, kinds] of [...Object.entries(spec.required), ...Object.entries(spec.optional)]) {
    const value = (values ?? spec.example)[field];
    const example = !values || keyText(value) === keyText(spec.example[field]) ? spec.example_entities?.[field] : null;
    const exampleLabel = example ? entityName(example) : "";
    const input = h("input", {class: "field-input", id: "query-" + field, name: field,
      value: exampleLabel || keyText(value), placeholder: kinds.map(kind => typeName(kind)).join(" or ") + " name",
      required: field in spec.required, autocomplete: "off"});
    if (exampleLabel) {
      input.dataset.example = JSON.stringify(value);
      input.dataset.exampleLabel = exampleLabel;
    }
    fields.append(h("label", {class: "control-label", for: input.id}, pretty(field)), input);
    if (studio) removeQuerySuggestions.push(suggestEntities(input, kinds));
  }
  if (spec.options.includes("depth")) {
    fields.append(h("label", {class: "control-label", for: "query-depth"}, "Citation depth"),
      h("input", {class: "field-input", id: "query-depth", name: "depth", type: "number",
        min: 1, max: 5, value: (values ?? spec.example).depth || 2, required: true}));
  }
  if (spec.options.includes("primary_only")) {
    fields.append(h("label", {class: "control-label", for: "query-primary"}, "Primary sources only"),
      h("input", {id: "query-primary", name: "primary_only", type: "checkbox", checked: (values ?? spec.example).primary_only}));
  }
  if (spec.options.includes("collection_role")) {
    const select = h("select", {id: "query-role", name: "collection_role"},
      [["", "Any Work"], ["collected_article", "Collected articles"], ["external_stub", "External works"]]
        .map(([value, text]) => h("option", {value, selected: value === (values ?? spec.example).collection_role}, text)));
    fields.append(h("label", {class: "control-label", for: "query-role"}, "Collection role"), select);
  }
}

function suggestEntities(input, kinds) {
  const options = h("div", {id: input.id + "-suggestions", role: "listbox", "aria-label": "Matching entities"});
  const status = h("div", {class: "search-status", role: "status"});
  const popup = h("div", {class: "search-results query-suggestions surface", hidden: true}, status, options);
  const shell = h("div", {class: "search-shell query-search-shell"});
  input.setAttribute("role", "combobox");
  input.setAttribute("aria-autocomplete", "list");
  input.setAttribute("aria-expanded", "false");
  input.setAttribute("aria-controls", options.id);
  input.replaceWith(shell);
  shell.append(input, popup);
  return entitySearch(input, popup, status, options, node => {
    input.focus();
    input.value = keyText(node.key);
    delete input.dataset.example;
    delete input.dataset.exampleLabel;
    editQuery();
  }, showError, kinds);
}

function collectQuery() {
  const parameters = {};
  for (const element of $("query-fields").querySelectorAll("input, select")) {
    if (element.type === "checkbox") parameters[element.name] = element.checked;
    else if (element.value.trim()) {
      const value = element.value.trim();
      if (element.dataset.exampleLabel === value) parameters[element.name] = JSON.parse(element.dataset.example);
      else if (value.startsWith("[")) {
        try { parameters[element.name] = JSON.parse(value); }
        catch {
          element.setAttribute("aria-invalid", "true");
          element.setAttribute("aria-describedby", "query-error");
          element.focus();
          throw new Error(`Enter a valid structured identifier for ${pretty(element.name).toLowerCase()}.`);
        }
      } else parameters[element.name] = element.type === "number" ? Number(value) : value;
    }
  }
  return parameters;
}

function clearQueryView(text) {
  state.query = null;
  $("proof-controls").hidden = true;
  state.inspection++;
  inspector.showQuery(null);
  $("query-results").replaceChildren();
  $("query-error").hidden = true;
  $("view-name").textContent = studio ? "Query Studio" : "Query workspace";
  delete $("view-name").dataset.query;
  renderView({nodes: [], edges: [], scope: {}}, null);
  $("visible-counts").textContent = "No active query result";
  message(text);
}

function editQuery() {
  if (studio) history.replaceState(null, "", linkTo("/queries", {scenario: $("query-choice").value}));
  if (state.query || state.queryPending) {
    state.viewRequest++;
    state.queryPending = false;
    $("query-form").querySelector("button[type=submit]").disabled = false;
    clearQueryView("Run the query to view current results.");
  }
  $("query-error").hidden = true;
  for (const field of $("query-fields").querySelectorAll("[aria-invalid]")) {
    field.removeAttribute("aria-invalid");
    field.removeAttribute("aria-describedby");
  }
}

function queryFailure(error) {
  $("query-error").textContent = error.message;
  $("query-error").hidden = false;
  if (error.status === 409 && !error.candidates?.length) showError(error);
  else message("This query could not be completed.", true);
  const ambiguous = studio && $("query-fields").querySelector('input[aria-invalid="true"]');
  $("query-results").replaceChildren(...(error.candidates || []).map(candidate =>
    h("button", {class: "result-row", type: "button", click: () => {
      if (ambiguous) {
        ambiguous.value = keyText(candidate.id);
        ambiguous.dispatchEvent(new Event("input", {bubbles: true}));
        ambiguous.focus();
        $("query-results").replaceChildren();
      } else copyIdentifier(keyText(candidate.id));
    }},
      entityName(candidate), h("small", {}, typeName(candidate.kind), " · ", keyText(candidate.id), ambiguous ? "" : " · copy ID"))));
}

async function runQuery(queryId, parameters, index = 0) {
  const nonce = ++state.viewRequest;
  const previousScroll = $("query-results").scrollTop;
  const submit = $("query-form").querySelector("button[type=submit]");
  clearQueryView("Checking query results and proofs…");
  state.queryPending = true;
  submit.disabled = true;
  try {
    const request = {query_id: queryId, parameters, match_index: index};
    const result = await api("query", request);
    if (nonce !== state.viewRequest) return;
    state.query = result;
    if (studio) history.replaceState(null, "", linkTo("/queries", {scenario: queryId, run: request}));
    $("view-name").textContent = "Query Results";
    $("view-name").dataset.query = queryId;
    renderQueryResults(result, parameters, previousScroll);
    renderView(result.view || {nodes: [], edges: [], scope: {}}, null);
    setPanel("inspector", true);
    inspector.showQuery(result);
    if (result.witness) {
      $("proof-controls").replaceChildren(h("a", {class: "section-link", href: linkTo("/evidence", {proof: request})},
        "Inspect full proof", icon("arrow-right")));
      $("proof-controls").hidden = false;
    }
  } catch (error) {
    if (nonce !== state.viewRequest) return;
    if (studio && error.candidates?.length) {
      const term = error.message.match(/['"]([^'"]+)['"]/u)?.[1];
      const field = [...$("query-fields").querySelectorAll("input")].find(input => input.value.trim() === term);
      field?.setAttribute("aria-invalid", "true");
    }
    queryFailure(error);
  } finally {
    if (nonce === state.viewRequest) {
      state.queryPending = false;
      submit.disabled = false;
    }
  }
}

function renderQueryResults(result, parameters, scrollTop) {
  const panel = $("query-results");
  const catalogue = new Map(result.entities.map(entity => [keyText(entity.id), entity]));
  const heading = h("h3", {}, countLabel(result.result_count, "result"));
  const scope = result.search.truncated ? "Search limit reached · " + result.search.stop_reasons.map(limitName).join(", ") : null;
  const limits = h("details", {class: "query-limits"}, h("summary", {}, icon("chevron-right"), "Scope and limitations"),
    h("ul", {}, result.limitations.map(item => h("li", {}, item))));
  const download = async event => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      await api("bootstrap");
      if (state.query !== result) return;
      const href = URL.createObjectURL(new Blob([JSON.stringify(result, null, 2)], {type: "application/json"}));
      const anchor = h("a", {href, download: `papergraph-${result.query_id.toLowerCase()}-results.json`});
      anchor.click();
      setTimeout(() => URL.revokeObjectURL(href), 1500);
    } catch (error) {
      showError(error);
    } finally {
      button.disabled = false;
    }
  };
  replaceContent(panel, h("div", {class: "result-heading"}, heading, scope && h("small", {}, scope)), limits,
    studio && h("button", {type: "button", class: "secondary-button query-download", click: download}, icon("download"), "Export results"),
    result.result_count === 0 ? h("p", {class: "muted"}, "No matches in this snapshot for those parameters.") : null,
    ...result.matches.map((match, index) => {
      const key = match.entities.paper ?? match.entities.work ?? match.entities.target ?? Object.values(match.entities)[0];
      const preferences = ["coauthor", "other_paper", "author", "institution", "external_reference", "topic"];
      const detail = preferences.find(role => match.entities[role] && keyText(match.entities[role]) !== keyText(key));
      const upper = catalogue.get(keyText(key));
      const lower = detail ? catalogue.get(keyText(match.entities[detail])) : null;
      return h("button", {class: "result-row", type: "button", title: keyText(key), "aria-pressed": String(index === result.selected),
        click: () => runQuery(result.query_id, parameters, index)}, entityName(upper),
      h("small", {}, upper?.kind === "Work" && !upper.label ? `Title unavailable · Result ${index + 1}` :
        lower ? entityName(lower) : match.usage_status ? pretty(match.usage_status) :
        match.membership ? pretty(match.membership) : typeName(upper?.kind || "Work")));
    }));
  panel.scrollTop = result.selected > 0 ? scrollTop : 0;
}

async function copyIdentifier(id, label = "Identifier") {
  try {
    await navigator.clipboard.writeText(id);
    toast(label + " copied.");
  } catch {
    toast("Clipboard access is unavailable. Select the identifier to copy it.");
  }
}

function graphHover(node, point) {
  const popup = $("graph-tooltip");
  if (!node || !point || !Number.isFinite(point.x)) { popup.hidden = true; return; }
  const canvas = $("canvas-shell");
  const graphRect = $("graph").getBoundingClientRect(), bounds = canvas.getBoundingClientRect();
  popup.replaceChildren(h("strong", {}, node.predicate ? relationshipName(node.predicate) : entityName(node)),
    h("small", {}, node.predicate ? countLabel(node.evidence_count, "evidence record") :
      node.kind === "Authorship" ? "Publication-specific authorship" : typeName(node.kind)));
  popup.hidden = false;
  popup.style.left = Math.max(9, Math.min(bounds.width - popup.offsetWidth - 10, graphRect.left - bounds.left + point.x + 14)) + "px";
  popup.style.top = Math.max(9, Math.min(bounds.height - popup.offsetHeight - 10, graphRect.top - bounds.top + point.y + 17)) + "px";
}

function exportProof() {
  const query = state.query;
  if (!query?.witness) return null;
  const witness = query.witness;
  const references = witness.paths.flatMap(path => path.steps.flatMap(fact => fact.evidence));
  for (const inference of witness.inferences) {
    for (const proof of [...inference.proofs, ...inference.alternative_proofs]) {
      references.push(...proof.premises.flatMap(fact => fact.evidence));
    }
  }
  const provenance = Object.fromEntries([...new Set(references)].sort().map(ref => [ref, query.provenance[ref]]));
  return {id: query.query_id, parameters: query.parameters, match: witness, scope: query.search, provenance};
}

function syncFullscreen() {
  const expanded = document.fullscreenElement === $("canvas-shell") || $("canvas-shell").classList.contains("immersive");
  $("fullscreen").setAttribute("aria-pressed", String(expanded));
  requestAnimationFrame(() => { graph.cy.resize(); graph.fit(); });
}

async function toggleFullscreen() {
  const canvas = $("canvas-shell");
  if (document.fullscreenElement) {
    await document.exitFullscreen();
  } else if (canvas.classList.contains("immersive")) {
    canvas.classList.remove("immersive");
  } else {
    // Keep exploration available when browser policy blocks native fullscreen.
    try {
      await Promise.race([canvas.requestFullscreen(), new Promise(resolve => setTimeout(resolve, 750))]);
    } catch {
      // The viewport mode below uses the same controls.
    }
    canvas.classList.toggle("immersive", !document.fullscreenElement);
  }
  syncFullscreen();
}

function bind() {
  document.addEventListener("keydown", event => {
    if (!event.defaultPrevented && event.key === "Escape" && $("canvas-shell").classList.contains("immersive")) toggleFullscreen();
  });
  $("layout").addEventListener("change", event => { graph.layout(event.target.value); rememberGraphScope(); });
  $("relayout").addEventListener("click", () => graph.layout($("layout").value));
  $("labels").addEventListener("click", () => {
    graph.mode = {auto: "all", all: "off", off: "auto"}[graph.mode];
    $("labels").title = "Labels · " + pretty(graph.mode);
    $("labels").setAttribute("aria-pressed", String(graph.mode === "all"));
    graph.updateLabels();
    toast($("labels").title);
  });
  $("fullscreen").addEventListener("click", toggleFullscreen);
  document.addEventListener("fullscreenchange", () => {
    if (document.fullscreenElement) $("canvas-shell").classList.remove("immersive");
    syncFullscreen();
  });
  $("zoom-out").addEventListener("click", () => graph.zoom(.8));
  $("zoom-in").addEventListener("click", () => graph.zoom(1.25));
  $("fit").addEventListener("click", () => graph.fit());
  $("reset").addEventListener("click", reset);
  $("explore-tab").addEventListener("click", () => {
    selectTab("explore");
    if (state.query || state.queryPending || !state.view?.nodes.length) neighborhood(undefined, true);
  });
  if (!studio) $("queries-tab").addEventListener("click", () => selectTab("queries"));
  $("depth").addEventListener("click", event => {
    const depth = Number(event.target.dataset.depth);
    if (!depth || depth === state.depth) return;
    state.depth = depth; syncControls(); neighborhood(undefined, true);
  });
  $("direction").addEventListener("change", event => { state.direction = event.target.value; neighborhood(undefined, true); });
  for (const panel of ["filters", "inspector"]) {
    $("show-" + panel).addEventListener("click", () => {
      setPanel(panel, true);
      if (panel === "inspector" && !inspector.record && !state.query && state.root) inspect("node", state.root);
    });
    $("collapse-" + panel).addEventListener("click", () => setPanel(panel, false));
  }
  $("query-choice").addEventListener("change", () => { editQuery(); populateQuery(); });
  $("query-fields").addEventListener("input", event => {
    delete event.target.dataset.example;
    delete event.target.dataset.exampleLabel;
    editQuery();
  });
  $("query-form").addEventListener("invalid", event => {
    editQuery();
    event.target.setAttribute("aria-invalid", "true");
    event.target.setAttribute("aria-describedby", "query-error");
    queryFailure(new Error(event.target.validationMessage));
  }, true);
  $("query-form").addEventListener("submit", event => {
    event.preventDefault();
    try { runQuery($("query-choice").value, collectQuery()); }
    catch (error) {
      state.viewRequest++;
      clearQueryView("");
      queryFailure(error);
    }
  });
  $("export-menu").addEventListener("click", async event => {
    const format = event.target.closest("[data-export]")?.dataset.export;
    if (!format) return;
    $("export-menu").open = false;
    if (!state.view?.nodes.length) { toast("There is no visible graph to export."); return; }
    try {
      await downloadGraph(graph, format, exportProof());
      toast(`${format.toUpperCase()} export prepared.`);
    } catch (error) {
      showError(error);
    }
  });
  $("export-menu").querySelector("summary").addEventListener("click", event => {
    if (!state.view?.nodes.length) event.preventDefault();
  });
}

async function openInitialView(selection) {
  resetControls();
  if (selection) return pickForNeighborhood(selection);
  const focus = new URLSearchParams(location.search).get("focus");
  const saved = history.state?.graphScope;
  if (saved && (!focus || focus === JSON.stringify(saved.seed))) {
    state.root = {key: saved.seed};
    state.expansions = saved.expansions;
    state.depth = saved.depth;
    state.direction = saved.direction;
    state.kinds = new Set(saved.kinds);
    state.predicates = new Set(saved.predicates);
    $("layout").value = saved.layout;
    syncControls();
    await neighborhood(saved.seed, true);
    if (saved.selection && graph.cy.getElementById(saved.selection.id).nonempty() &&
        saved.selection.id !== state.root?.id) {
      graph.select(saved.selection.id);
      await inspect(saved.selection.type, saved.selection);
    }
    return;
  }
  if (!focus) return neighborhood(configuration.default.seed, true);
  let record;
  try {
    record = await api("inspect", {node: JSON.parse(focus)});
  } catch (error) {
    if (error.status === 409) throw error;
    await reset();
    toast("The linked entity is unavailable. The default graph is shown.");
    return;
  }
  if (!state.viewRequest) return pickForNeighborhood(record);
}

function openStudio() {
  selectTab("queries");
  const choice = $("query-choice");
  let scenario, run;
  try { scenario = linkValue("scenario"); run = linkValue("run"); }
  catch { clearQueryView("The linked query could not be read. Choose a research question to continue."); }
  choice.value = configuration.queries.some(query => query.id === scenario) ? scenario : "Q1";
  const replay = run?.query_id === choice.value && run.parameters && typeof run.parameters === "object";
  populateQuery(replay ? run.parameters : null);
  if (replay) return runQuery(run.query_id, run.parameters, run.match_index ?? 0);
  clearQueryView("Choose a research question and run it to see its graph and reasoning path.");
}

async function start() {
  let initialSelection;
  try {
    configuration = await startShell({
      onSelect: node => { if (studio) location.assign(graphLink(node)); else if (graph) pick(node); else initialSelection = node; },
      onTheme: () => graph?.theme(),
      onAuthorityError: showError,
    });
    await document.fonts.ready;
    graph = new GraphSurface($("graph"), {select: inspect, expand, hover: graphHover,
      zoom: zoom => { $("zoom-level").value = Math.round(zoom * 100) + "%"; }});
    inspector = new Inspector($("inspect-content"), {select: pick, expand, copy: copyIdentifier,
      highlight: (ids, current) => graph.highlight(ids, current)});
    const {method_usage, collected} = configuration.graph_totals;
    $("coverage").textContent = `${method_usage} of ${countLabel(collected, "article")} with verified method use`;
    const option = id => h("option", {value: id}, `${id} · ${queryNames[id][0]}`);
    $("query-choice").replaceChildren(...(studio ? Object.entries(queryCategories).map(([label, ids]) => h("optgroup", {label}, ids.map(option))) :
      configuration.queries.map(item => option(item.id))));
    populateQuery();
    bind();
    if (studio) {
      $("queries-tab").replaceWith(h("span", {class: "tab studio-panel-label"}, "Query Studio"));
      await openStudio();
    } else await openInitialView(initialSelection);
  } catch (error) {
    snapshotStatus("Explorer unavailable", false);
    console.error(error);
    showError(error);
  }
}

start();
