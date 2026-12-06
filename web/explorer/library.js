import {abstractNotice, api, countLabel, entityName, h, icon, number, webLink} from "./components.js";
import {entityLink, graphLink} from "./links.js";
import {main, pageHead, startResearch} from "./research.js";
import {entitySearch} from "./search.js";

const sorts = [
  ["most-cited", "Most cited"], ["least-cited", "Least cited"], ["newest", "Newest first"],
  ["oldest", "Oldest first"], ["title-asc", "Title A–Z"], ["title-desc", "Title Z–A"],
];
const facets = [
  ["topic", "Research topic"], ["author", "Author"], ["institution", "Institution"],
  ["source", "Publication source"], ["method", "Method with verified use"],
];
const filterNames = [...facets.map(([name]) => name), "year_from", "year_to", "abstract"];
const defaultSort = sorts[0][0];

function readLocation() {
  const query = new URLSearchParams(location.search);
  const filters = {};
  for (const name of filterNames) {
    if (query.get(name)) filters[name] = name.startsWith("year_") ? Number(query.get(name)) : query.get(name);
  }
  const sort = query.get("sort");
  const page = Number(query.get("page"));
  return {
    q: (query.get("q") || "").slice(0, 240), filters,
    sort: sorts.some(([key]) => key === sort) ? sort : defaultSort,
    page: Number.isSafeInteger(page) && page > 0 ? page : 1,
  };
}

function libraryUrl(state) {
  const query = new URLSearchParams();
  if (state.q) query.set("q", state.q);
  for (const name of filterNames) if (state.filters[name]) query.set(name, state.filters[name]);
  if (state.sort !== defaultSort) query.set("sort", state.sort);
  if (state.page > 1) query.set("page", state.page);
  return query.size ? "/library?" + query : "/library";
}

function paperPreview(paper) {
  const title = entityName(paper);
  const names = paper.authors.map(author => author.label || "Author name unavailable");
  const source = paper.publication_source ?? "Publication source unavailable";
  const year = paper.publication_year ?? "Publication year unavailable";
  const citations = paper.citation_count == null ? "Citation count unavailable" : countLabel(paper.citation_count, "citation");
  const topics = paper.topics.map(entityName);
  const original = webLink(paper.original_url, "Open Original Paper");
  const methods = [
    ["Verified method use", paper.verified_methods], ["Textual mentions", paper.method_mentions],
    ["Method descriptors", paper.method_descriptors],
  ].filter(([, entries]) => entries.length);
  return h("li", {class: "library-result", "data-paper-id": paper.key}, h("article", {},
    h("h2", {}, title),
    h("p", {class: "library-authors"}, names.length ? names.join(", ") : "Authors unavailable"),
    h("p", {class: "library-metadata muted"}, source, " · ", year, " · ", citations),
    h("p", {class: "library-abstract", "data-available": String(Boolean(paper.abstract_preview))},
      paper.abstract_preview || abstractNotice(paper.abstract_status)),
    h("dl", {class: "library-classification"},
      h("dt", {}, "Topics"), h("dd", {}, topics.length ? topics.join(" · ") : "Topics unavailable"),
      methods.map(([label, entries]) => [h("dt", {}, label), h("dd", {}, [...new Set(entries.map(entityName))].join(" · "))])),
    h("div", {class: "research-actions library-actions"},
      h("a", {href: entityLink(paper), class: "research-button", "data-action": "details",
        "aria-label": "View Paper Details for " + title}, "View Paper Details"),
      h("a", {href: graphLink(paper), class: "section-link", "data-action": "graph",
        "aria-label": "Explore Knowledge Graph for " + title}, "Explore Knowledge Graph"),
      original ? h("span", {class: "library-original", "data-action": "original"}, original,
        h("small", {class: "muted"}, "Internet required")) : h("span", {class: "muted"}, "Original paper link unavailable"))));
}

startResearch(async () => {
  const options = await api("library/options");
  let state = readLocation(), request = 0;
  const input = h("input", {id: "library-search", type: "search", maxlength: 240, autocomplete: "off",
    role: "combobox", "aria-autocomplete": "list", "aria-controls": "library-suggestion-list", "aria-expanded": "false",
    placeholder: "Title, author, topic, keyword, DOI…"});
  const suggestionStatus = h("p", {class: "search-status", role: "status"});
  const suggestionList = h("div", {id: "library-suggestion-list", role: "listbox", "aria-label": "Suggested search terms"});
  const popup = h("div", {class: "search-results surface", hidden: true}, suggestionStatus, suggestionList);
  const searchForm = h("form", {class: "library-search-form", role: "search", "aria-label": "Search collected papers"},
    h("label", {class: "sr-only", for: input.id}, "Search collected papers"),
    h("div", {class: "search-shell library-search"},
      h("div", {class: "search-box"}, icon("search"), input), popup),
    h("button", {class: "research-button primary", type: "submit"}, "Search"));
  const clear = h("button", {class: "section-link library-clear", id: "library-clear", type: "button"}, "Clear filters");
  const filterCount = h("span", {class: "muted"});
  const status = h("p", {id: "library-status", class: "library-status", role: "status"});
  const errorText = h("p", {id: "library-error", class: "research-error", role: "alert", hidden: true});
  const results = h("ol", {class: "library-results", id: "library-results", "aria-label": "Matching papers", "aria-busy": "true"});
  const empty = h("p", {id: "library-empty", class: "research-empty", hidden: true}, "No matching papers. Try another search or clear filters.");
  const pageIndicator = h("span", {id: "library-page", class: "muted"});
  const previous = h("button", {id: "library-prev", class: "research-button", type: "button", disabled: true}, icon("chevron-left"), "Previous");
  const next = h("button", {id: "library-next", class: "research-button", type: "button", disabled: true}, "Next", icon("chevron-right"));
  const pagination = h("nav", {class: "library-pagination", "aria-label": "Result pages", hidden: true}, previous, pageIndicator, next);

  function select(id, values) {
    return h("select", {id}, values.map(([value, label]) => h("option", {value}, label)));
  }

  function field(label, control) {
    return h("div", {class: "library-field"}, h("label", {for: control.id}, label), control);
  }

  const controls = Object.fromEntries(facets.map(([key]) => [key, select("library-" + key,
    [["", "Any"], ...options.facets[key].map(row => [row.value, row.label + " (" + number.format(row.count) + ")"])])]));
  for (const [key, placeholder] of [["year_from", "Any start"], ["year_to", "Any end"]]) {
    controls[key] = select("library-" + key, [["", placeholder], ...options.years.map(year => [year, year])]);
  }
  controls.abstract = select("library-abstract", [
    ["", "Any"], ["available", "Available"], ["withheld", "Withheld"], ["unavailable", "Unavailable"],
  ]);
  const order = select("library-sort", sorts);
  const compact = matchMedia("(max-width: 760px)");
  const filterPanel = h("details", {class: "library-filters", open: !compact.matches},
    h("summary", {}, icon("sliders"), "Filters", filterCount),
    h("div", {class: "library-filter-fields"},
      clear, facets.map(([key, label]) => field(label, controls[key])),
      h("div", {class: "library-year"}, field("Year from", controls.year_from), field("Year to", controls.year_to)),
      field("Abstract availability", controls.abstract)));
  function compactControls() {
    filterPanel.open = !compact.matches;
    input.placeholder = compact.matches ? "Title, author, topic…" : "Title, author, topic, keyword, DOI…";
  }
  compactControls();
  compact.addEventListener("change", compactControls);

  function sync() {
    input.value = state.q;
    order.value = state.sort;
    for (const [name, control] of Object.entries(controls)) control.value = state.filters[name] ?? "";
    const active = Object.keys(state.filters).length;
    clear.disabled = !active;
    filterCount.textContent = active ? number.format(active) + " active" : "";
  }

  function fail(error) {
    errorText.textContent = error.message;
    errorText.hidden = false;
    results.replaceChildren();
    results.setAttribute("aria-busy", "false");
    empty.hidden = true;
    pagination.hidden = true;
    status.textContent = countLabel(options.available, "collected paper");
  }

  async function load() {
    const current = ++request;
    results.setAttribute("aria-busy", "true");
    errorText.hidden = true;
    previous.disabled = next.disabled = true;
    try {
      const page = await api("library", state);
      if (current !== request) return;
      if (page.page !== state.page) {
        state = {...state, page: page.page};
        history.replaceState(null, "", libraryUrl(state));
      }
      results.replaceChildren(...page.papers.map(paperPreview));
      status.textContent = number.format(page.matching) + " of " + countLabel(page.available, "collected paper") +
        (page.matching === 1 ? " matches" : " match");
      empty.hidden = Boolean(page.matching);
      pagination.hidden = page.pages < 2;
      pageIndicator.textContent = "Page " + number.format(page.page) + " of " + number.format(page.pages);
      previous.disabled = page.page <= 1;
      next.disabled = page.page >= page.pages;
    } catch (error) {
      if (current === request) fail(error);
    } finally {
      if (current === request) results.setAttribute("aria-busy", "false");
    }
  }

  function update(nextState) {
    const url = libraryUrl(nextState);
    if (url !== location.pathname + location.search) history.pushState(null, "", url);
    state = nextState;
    sync();
    void load();
  }

  function submit(q) {
    update({...state, q: q.trim().slice(0, 240), page: 1});
  }

  function changePage(offset) {
    update({...state, page: state.page + offset});
    status.focus();
    status.scrollIntoView({block: "start"});
  }

  searchForm.addEventListener("submit", event => {
    event.preventDefault();
    submit(input.value);
  });
  entitySearch(input, popup, suggestionStatus, suggestionList, item => {
    input.focus();
    submit(item.label);
  }, fail, null, true);
  input.addEventListener("keydown", event => {
    if (event.key === "Enter" && !event.defaultPrevented && !event.isComposing) {
      event.preventDefault();
      submit(input.value);
    }
  });
  for (const [name, control] of Object.entries(controls)) {
    control.addEventListener("change", () => {
      const filters = {...state.filters};
      if (!control.value) delete filters[name];
      else filters[name] = name.startsWith("year_") ? Number(control.value) : control.value;
      update({...state, q: input.value.trim(), filters, page: 1});
    });
  }
  clear.addEventListener("click", () => {
    update({...state, q: input.value.trim(), filters: {}, page: 1});
    controls.topic.focus();
  });
  order.addEventListener("change", () => update({...state, q: input.value.trim(), sort: order.value, page: 1}));
  previous.addEventListener("click", () => changePage(-1));
  next.addEventListener("click", () => changePage(1));
  window.addEventListener("popstate", () => {
    state = readLocation();
    sync();
    void load();
  });
  status.tabIndex = -1;
  status.textContent = "Loading " + countLabel(options.available, "collected paper") + "…";
  sync();
  void load();
  return [
    pageHead("Research Library", "Browse collected OpenAlex articles and their recorded metadata. Abstract excerpts are shown where available."),
    searchForm,
    h("div", {class: "library-layout"}, filterPanel,
      h("section", {class: "library-workspace", "aria-label": "Search results"},
        h("div", {class: "library-toolbar"}, status, field("Sort by", order)),
        errorText, empty, results, pagination)),
  ];
});
