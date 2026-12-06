import {api, entityName, h, keyText, number, symbol, typeName} from "./components.js";

export function entitySearch(field, popup, status, options, pick, authorityError, kinds, suggestions) {
  let nonce = 0, timer, active = -1, result = null;

  function choose(node) {
    field.value = "";
    close();
    pick(node);
  }

  function close() {
    nonce++;
    clearTimeout(timer);
    popup.hidden = true;
    field.setAttribute("aria-expanded", "false");
    field.removeAttribute("aria-activedescendant");
    active = -1;
    result = null;
  }

  function highlight(index) {
    const hits = [...options.querySelectorAll(".search-hit")];
    if (!hits.length) return;
    active = (index + hits.length) % hits.length;
    hits.forEach((hit, i) => hit.setAttribute("aria-selected", String(active === i)));
    const selected = hits[active];
    field.setAttribute("aria-activedescendant", selected.id);
    selected.scrollIntoView({block: "nearest"});
  }

  function describe() {
    if (!result.total) return "No entities match this search.";
    if (result.ambiguous) return "Multiple entities have this name. Choose the intended result.";
    const shown = result.matches.length < result.total ? `Showing ${result.matches.length} of ` : "";
    return `${shown}${number.format(result.total)} ${result.total === 1 ? "match" : "matches"}`;
  }

  function changed() {
    const term = field.value.trim();
    close();
    if (!term) return;
    const request = nonce;
    popup.hidden = false;
    field.setAttribute("aria-expanded", "true");
    status.textContent = "Searching the snapshot…";
    options.replaceChildren();
    timer = setTimeout(async () => {
      try {
        const response = await api((suggestions ? "library/suggestions" : "search") + "?q=" + encodeURIComponent(term));
        if (request !== nonce) return;
        if (suggestions) {
          result = {matches: response.suggestions, total: response.suggestions.length};
        } else if (kinds) {
          const matches = response.matches.filter(node => kinds.includes(node.kind));
          result = {matches, total: matches.length, ambiguous: response.ambiguous && matches.length > 1,
            exact_id: response.exact_id && matches[0]?.key === response.matches[0]?.key};
        } else result = response;
        status.textContent = suggestions ? (result.total ? "Search suggestions" : "No suggested terms.") : describe();
        options.replaceChildren(...result.matches.map((node, i) => {
          const button = {class: "search-hit", type: "button", role: "option", tabindex: "-1", id: options.id + "-hit-" + i,
            "aria-selected": "false", click: () => choose(node)};
          if (suggestions) return h("button", button, h("strong", {}, node.label), h("small", {}, node.kind));
          const id = typeof node.key === "string" ? node.key.replace(/^https:\/\/openalex\.org\//u, "") : keyText(node.key);
          const details = node.preview || (result.ambiguous ? id : "");
          return h("button", {...button, title: keyText(node.key)},
          h("span", {class: "search-glyph"}, symbol(node.kind)), h("span", {class: "search-text"},
            h("strong", {}, entityName(node)), h("small", {}, details)),
          h("span", {class: "search-kind"}, typeName(node.kind),
            result.ambiguous && id !== details && h("small", {}, id)));
        }));
      } catch (error) {
        if (request !== nonce) return;
        status.textContent = error.message;
        if (error.status === 409) authorityError(error);
      }
    }, 140);
  }

  field.addEventListener("input", changed);
  field.addEventListener("focus", () => { if (field.value.trim() && popup.hidden) changed(); });
  field.addEventListener("keydown", event => {
    if ((kinds || suggestions) && event.key === "Tab") { close(); return; }
    if (event.key === "Escape") { event.preventDefault(); close(); return; }
    if (!["ArrowDown", "ArrowUp", "Enter"].includes(event.key) || popup.hidden) return;
    if (suggestions && event.key === "Enter" && active < 0) { close(); return; }
    event.preventDefault();
    if (event.key === "ArrowDown") highlight(active + 1);
    if (event.key === "ArrowUp") highlight(active === -1 ? -1 : active - 1);
    if (event.key === "Enter" && result) {
      if (active >= 0) choose(result.matches[active]);
      else if (result.exact_id || result.total === 1) choose(result.matches[0]);
      else if (result.total) status.textContent = result.ambiguous ?
        "Multiple entities have this name. Choose with the arrow keys or pointer." :
        "Choose an entity with the arrow keys or pointer.";
    }
  });
  popup.parentElement.addEventListener("focusout", event => {
    if ((kinds || suggestions) && event.relatedTarget?.matches("button[type=submit]")) return;
    if (!popup.parentElement.contains(event.relatedTarget)) close();
  });
  const outside = event => { if (!event.target.closest(".search-shell")) close(); };
  document.addEventListener("click", outside);
  return () => {
    close();
    document.removeEventListener("click", outside);
  };
}
