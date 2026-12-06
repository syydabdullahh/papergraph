import {api, decorate, icon, number} from "./components.js";
import {entitySearch} from "./search.js";

export function snapshotStatus(text, available) {
  document.getElementById("snapshot-state").textContent = text;
  const badge = document.getElementById("snapshot-tag");
  badge.dataset.available = String(available);
  if (!available) badge.removeAttribute("title");
}

function bindTheme(onTheme) {
  const root = document.documentElement;
  const button = document.getElementById("theme");
  const themeColor = document.querySelector('meta[name="theme-color"]');
  const key = root.dataset.themeKey;
  function apply(theme) {
    const dark = theme === "dark";
    const changed = root.dataset.theme !== theme;
    root.dataset.theme = theme;
    button.replaceChildren(icon(dark ? "sun" : "moon"));
    button.title = `Switch to ${dark ? "light" : "dark"} theme`;
    button.setAttribute("aria-label", button.title);
    themeColor.content = dark ? "#111113" : "#FAFAF9";
    if (changed) onTheme?.();
  }
  function restore() {
    try { apply(localStorage.getItem(key) === "dark" ? "dark" : "light"); }
    catch { apply(root.dataset.theme); }
  }
  button.addEventListener("click", () => {
    const next = root.dataset.theme === "dark" ? "light" : "dark";
    apply(next);
    try { localStorage.setItem(key, next); }
    catch { /* The current page still uses the selected theme. */ }
  });
  window.addEventListener("storage", event => { if (event.key === key || event.key === null) restore(); });
  restore();
}

function bindNavigation() {
  const toggle = document.getElementById("nav-toggle");
  const nav = document.getElementById("primary-nav");
  const setOpen = open => toggle.setAttribute("aria-expanded", String(open));
  const open = () => toggle.getAttribute("aria-expanded") === "true";
  toggle.addEventListener("click", () => setOpen(!open()));
  toggle.parentElement.addEventListener("keydown", event => {
    if (open() && event.key === "Escape") {
      event.preventDefault();
      setOpen(false);
      toggle.focus();
    }
  });
  toggle.parentElement.addEventListener("focusout", event => {
    if (!toggle.parentElement.contains(event.relatedTarget)) setOpen(false);
  });
  document.addEventListener("click", event => {
    if (!toggle.parentElement.contains(event.target)) setOpen(false);
  });
  nav.addEventListener("click", event => { if (event.target.closest("a")) setOpen(false); });
}

export function startShell({onSelect, onTheme, onAuthorityError}) {
  decorate();
  bindTheme(onTheme);
  bindNavigation();
  const search = document.getElementById("entity-search");
  const compact = matchMedia("(max-width: 540px), (min-width: 1261px) and (max-width: 1500px)");
  const searchHint = () => { search.placeholder = compact.matches ? "Find entities…" : "Search papers, authors, methods…"; };
  compact.addEventListener("change", searchHint);
  searchHint();
  entitySearch(search, document.getElementById("search-results"), document.getElementById("search-status"),
    document.getElementById("search-options"), onSelect, onAuthorityError);
  document.addEventListener("keydown", event => {
    if (event.key === "/" && !event.ctrlKey && !event.metaKey && !event.altKey &&
        !event.target.closest("input, select, textarea, [contenteditable]")) {
      event.preventDefault();
      search.focus();
    }
  });
  // A browser-restored document may predate a server restart or an authority change.
  window.addEventListener("pageshow", event => { if (event.persisted) location.reload(); });
  return api("bootstrap").then(snapshot => {
    snapshotStatus("Validated snapshot", true);
    const {nodes, edges} = snapshot.graph_totals;
    document.getElementById("snapshot-tag").title = `${number.format(nodes)} nodes · ${number.format(edges)} relationships`;
    return snapshot;
  }).catch(error => {
    snapshotStatus("Snapshot unavailable", false);
    throw error;
  });
}
