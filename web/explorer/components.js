const outlines = {
  brand: ["M5 17V7l7-4 7 4v10l-7 4-7-4Z", "m5 7 7 4 7-4M12 11v10m0-10 7 6m-7-6-7 6"],
  graph: ["M7 7l10 10M7 17l10-10", "M7 7h10v10H7z", "M5 5h4v4H5zM15 5h4v4h-4zM5 15h4v4H5zM15 15h4v4h-4z"],
  search: ["M21 21l-4.5-4.5", "M19 11a8 8 0 1 1-16 0 8 8 0 0 1 16 0Z"],
  moon: ["M20.9 13.3A9 9 0 1 1 10.7 3.1a7 7 0 0 0 10.2 10.2Z"],
  sun: ["M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M19 5l-1.5 1.5m-11 11L5 19", "M17 12a5 5 0 1 1-10 0 5 5 0 0 1 10 0Z"],
  sliders: ["M4 7h6m4 0h6M4 17h10m4 0h2M10 4v6m4 4v6"],
  menu: ["M4 6h16M4 12h16M4 18h16"],
  route: ["M7 6h10a3 3 0 0 1 0 6H7a3 3 0 0 0 0 6h10", "M7 6a2 2 0 1 1-4 0 2 2 0 0 1 4 0Zm14 12a2 2 0 1 1-4 0 2 2 0 0 1 4 0Z"],
  "panel-left": ["M4 4h16v16H4zM9 4v16"],
  "panel-right": ["M4 4h16v16H4zM15 4v16"],
  "chevron-right": ["m9 6 6 6-6 6"],
  "chevron-left": ["m15 6-6 6 6 6"],
  focus: ["M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5", "M14.5 12a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0Z"],
  layout: ["M4 4h7v6H4zM13 4h7v10h-7zM4 12h7v8H4zM13 16h7v4h-7z"],
  label: ["M5 5h8l7 7-8 8-7-7V5Zm4 4h.01"],
  fullscreen: ["M8 4H4v4m12-4h4v4M4 16v4h4m12-4v4h-4"],
  download: ["M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4"],
  image: ["M4 4h16v16H4zM4 17l5-5 3 3 3-4 5 6M8 8h.01"],
  code: ["m7 7-5 5 5 5m10-10 5 5-5 5M14 4l-4 16"],
  braces: ["M9 4H7a2 2 0 0 0-2 2v3l-2 3 2 3v3a2 2 0 0 0 2 2h2m6-16h2a2 2 0 0 1 2 2v3l2 3-2 3v3a2 2 0 0 1-2 2h-2"],
  minus: ["M5 12h14"],
  plus: ["M5 12h14m-7-7v14"],
  fit: ["M8 4H4v4m12-4h4v4M4 16v4h4m12-4v4h-4M8 8h8v8H8z"],
  reset: ["M5 10a7 7 0 1 1 .4 5M5 4v6h6"],
  inspect: ["M5 4h14v16H5zM9 8h6m-6 4h6m-6 4h4"],
  play: ["m8 5 11 7-11 7V5Z"],
  copy: ["M8 8h12v12H8zM16 5V4H4v12h1"],
  external: ["M13 4h7v7m0-7-9 9M10 5H5v14h14v-5"],
  check: ["m5 12 4 4L19 6"],
  "arrow-right": ["M4 12h16m-6-6 6 6-6 6"],
  "arrow-left": ["M20 12H4m6-6-6 6 6 6"],
  "arrow-diagonal": ["M7 17 17 7M7 7h10v10"],
  paper: ["M6 3h8l4 4v14H6zM14 3v5h4M9 12h6m-6 4h6"],
  person: ["M15.5 8a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0ZM5 20v-2a7 7 0 0 1 14 0v2"],
  institution: ["m3 9 9-5 9 5H3Zm2 10h14M7 11v6m5-6v6m5-6v6"],
  topic: ["M4 7l8-4 8 4-8 4-8-4Zm0 5 8 4 8-4M4 17l8 4 8-4"],
  method: ["M9 3h6m-5 0v7l-5 8a2 2 0 0 0 2 3h10a2 2 0 0 0 2-3l-5-8V3M8 14h8"],
  book: ["M4 5h6l2 2 2-2h6v13h-6l-2 2-2-2H4zM12 7v13"],
};
const SVG_NS = "http://www.w3.org/2000/svg";

export function icon(name) {
  const svg = document.createElementNS(SVG_NS, "svg");
  for (const [key, value] of Object.entries({viewBox: "0 0 24 24", class: "icon", fill: "none",
    stroke: "currentColor", "stroke-width": "1.65", "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true"})) {
    svg.setAttribute(key, value);
  }
  for (const data of outlines[name] || []) {
    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", data);
    svg.append(path);
  }
  return svg;
}

export function h(tag, attrs = {}, ...children) {
  const element = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (typeof value === "function") element.addEventListener(key, value);
    else if (value != null && value !== false) element.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat(Infinity)) {
    if (child instanceof Node || typeof child === "string" || Number.isFinite(child)) element.append(child);
  }
  return element;
}

export function replaceContent(element, ...children) {
  element.replaceChildren(...children.flat(Infinity).filter(child =>
    child instanceof Node || typeof child === "string" || Number.isFinite(child)));
}

export function decorate(container = document) {
  for (const element of container.querySelectorAll("[data-icon]")) element.prepend(icon(element.dataset.icon));
}

const plural = {
  ResearchPaper: "Research papers", Work: "External works", Author: "Authors", Authorship: "Authorship records",
  Institution: "Institutions", ResearchTopic: "Topics", Subfield: "Subfields", Field: "Fields",
  Domain: "Domains", Keyword: "Keywords", PublicationSource: "Publication sources", ResearchMethod: "Research methods",
  KnowledgeClass: "Record categories",
};
const labels = {ResearchPaper: "Research Paper", Work: "External work", Authorship: "Authorship record",
  ResearchTopic: "Research topic", PublicationSource: "Publication source", ResearchMethod: "Research method",
  KnowledgeClass: "Record category"};
export const KIND_STYLE = {
  ResearchPaper: ["paper", "ellipse", 48, 48, "paper"],
  Work: ["work", "octagon", 31, 29, "external"],
  Author: ["author", "ellipse", 36, 36, "person"],
  Authorship: ["authorship", "diamond", 20, 20],
  Institution: ["institution", "round-rectangle", 39, 37, "institution"],
  ResearchTopic: ["topic", "ellipse", 35, 35, "topic"],
  Subfield: ["taxonomy", "ellipse", 28, 28, "topic"],
  Field: ["taxonomy", "diamond", 32, 32, "topic"],
  Domain: ["taxonomy", "hexagon", 34, 33, "topic"],
  Keyword: ["keyword", "round-rectangle", 28, 24, "label"],
  PublicationSource: ["source", "round-rectangle", 37, 34, "book"],
  ResearchMethod: ["method", "hexagon", 41, 39, "method"],
  KnowledgeClass: ["class", "round-rectangle", 32, 30, "layout"],
};

const relationships = {
  HAS_AUTHORSHIP: "Has Authorship Record", HAS_AUTHOR: "Records Author", HAS_AFFILIATION: "Recorded Affiliation",
  HAS_TOPIC: "Covers Topic", HAS_KEYWORD: "Has Keyword", HAS_SOURCE: "Publication Source", CITES: "Cites",
  PART_OF: "Part of", IS_A: "Subclass of", INSTANCE_OF: "Instance of", USES_METHOD: "Uses Research Method",
  MENTIONS_METHOD: "Mentions Research Method", DESCRIBES_METHOD: "Describes Research Method",
};
const limits = {
  depth_limit: "Traversal depth reached", edge_limit: "Relationship limit reached", node_limit: "Node limit reached",
  result_limit: "Result limit reached", scan_limit: "Scan limit reached",
};
export const relationshipName = predicate => relationships[predicate] || "Recorded relationship";
export const limitName = reason => limits[reason] || "Display limit reached";
export const typeName = (kind, many = false) => (many ? plural[kind] : labels[kind]) || kind || "Type unavailable";
export const pretty = value => typeof value === "string" ?
  value.replaceAll("_", " ").toLowerCase().replace(/^./u, char => char.toUpperCase()) : "Not recorded";
export const keyText = value => Array.isArray(value) ? JSON.stringify(value) :
  typeof value === "string" || Number.isFinite(value) ? String(value) : "";
export const number = new Intl.NumberFormat("en-US");
export const countLabel = (value, noun, pluralNoun = noun + "s") => Number.isFinite(value) ?
  `${number.format(value)} ${value === 1 ? noun : pluralNoun}` : "Count unavailable";
export function entityName(entity) {
  if (typeof entity?.label === "string" && entity.label.trim()) return entity.label;
  if (entity?.kind === "Work" || entity?.collection_role === "external_stub") {
    const id = (entity.key ?? entity.id)?.match?.(/^https:\/\/openalex\.org\/(W\d+)$/u)?.[1];
    return id ? `External work ${id}` : "External work";
  }
  return "Name unavailable";
}
export const compact = (value, size = 46) => {
  const chars = [...value];
  return chars.length > size ? chars.slice(0, size - 1).join("").trimEnd() + "…" : value;
};
export function symbol(kind) {
  const [token] = KIND_STYLE[kind] || KIND_STYLE.KnowledgeClass;
  return h("span", {class: "symbol", "data-kind": kind, "aria-hidden": true,
    style: `--symbol:var(--${token});--symbol-bg:var(--${token}-bg)`});
}

export function metadataText(value) {
  if (value == null || value === "") return "Not recorded";
  if (typeof value === "number") return Number.isFinite(value) ? number.format(value) : "Unavailable";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "string") return value;
  if (Array.isArray(value) && value.every(item => typeof item === "string")) return value.join(" · ") || "Not recorded";
  return "See advanced details";
}

export function metricList(values) {
  return h("dl", {class: "info-grid"}, values.flatMap(([label, value]) => [
    h("dt", {}, label), h("dd", {}, value instanceof Node ? value : metadataText(value)),
  ]));
}

export function webLink(value, caption) {
  try {
    const url = new URL(value);
    if (url.protocol === "https:" || url.protocol === "http:") {
      return h("a", {href: url.href, title: url.href, target: "_blank", rel: "noopener noreferrer"}, caption, icon("arrow-diagonal"));
    }
  } catch {
    // Snapshot paths are shown as provenance text below.
  }
  return null;
}

export function evidenceCards(records) {
  const cards = Object.entries(records).map(([reference, item]) => {
    const external = item.source?.external;
    const locator = external?.locator ?? item.locator ?? item.pointer;
    const scope = item.scope && ["Scope", item.scope];
    const label = {USES_METHOD: "Verified method usage", MENTIONS_METHOD: "Reviewed textual mention",
      DESCRIBES_METHOD: "Reviewed descriptor mapping"}[item.predicate]
      || (reference.startsWith("openalex:") ? "OpenAlex snapshot record" : "Supporting record");
    const summary = [external?.document_version && ["Source version", external.document_version],
      external?.access_date && ["Accessed", external.access_date], item.reviewer && ["Reviewer", item.reviewer],
      item.vocabulary_release && ["Vocabulary", item.vocabulary_release],
      item.review_date && ["Review date", item.review_date], scope,
      locator && ["Source location", typeof locator === "object" ?
        Object.values(locator).filter(value => typeof value === "string" && value.trim()).join(" · ") : locator]].filter(Boolean);
    return h("details", {class: "evidence-card", "data-evidence": reference},
      h("summary", {}, icon("chevron-right"), h("span", {}, h("strong", {}, label))), metricList(summary),
      item.passage_or_paraphrase && h("blockquote", {}, item.passage_or_paraphrase),
      webLink(item.source?.external?.url || item.reference, "Open source"),
      h("details", {class: "advanced-details"}, h("summary", {}, "Advanced source details"),
        h("code", {}, reference), h("pre", {}, JSON.stringify(item, null, 2))));
  });
  return h("div", {class: "evidence-list"}, cards.length ? cards : h("p", {class: "muted"}, "Evidence is unavailable."));
}

export function nodeList(items, pick, caption) {
  return h("div", {class: "connection-list"}, items.map(item => h("button", {
    class: "connection", type: "button", title: entityName(item), click: () => pick(item),
  }, symbol(item.kind), h("span", {}, entityName(item)), h("small", {}, caption || typeName(item.kind)))));
}

const instanceHeader = "X-PaperGraph-Instance";
let serverInstance;

export async function api(path, params) {
  const headers = new Headers();
  if (serverInstance) headers.set(instanceHeader, serverInstance);
  if (params != null) headers.set("Content-Type", "application/json");
  let response, value;
  try {
    response = await fetch("/api/" + path, params == null ? {headers} : {
      method: "POST", headers, body: JSON.stringify(params),
    });
  } catch (error) {
    throw new Error("PaperGraph is unreachable. Check that the local server is running.", {cause: error});
  }
  try {
    value = await response.json();
  } catch (error) {
    throw new Error("PaperGraph returned an unreadable response. Reload the page and try again.", {cause: error});
  }
  const servedBy = response.headers.get(instanceHeader);
  if (response.ok && serverInstance && servedBy && servedBy !== serverInstance) {
    throw Object.assign(new Error("PaperGraph was restarted. Reload this page to use the current snapshot."), {status: 409});
  }
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new Error("PaperGraph returned an unreadable response. Reload the page and try again.");
  }
  if (!response.ok) {
    const error = new Error(typeof value.error === "string" ? value.error : "The request could not be completed.");
    error.candidates = Array.isArray(value.candidates) ? value.candidates : [];
    error.parameter = typeof value.parameter === "string" ? value.parameter : null;
    error.status = response.status;
    throw error;
  }
  if (!serverInstance && servedBy) serverInstance = servedBy;
  return value;
}
export function abstractNotice(status) {
  return status === "withheld" ? "Abstract withheld for redistribution." : "Abstract unavailable in the source snapshot.";
}
