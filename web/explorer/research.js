import {entityName, h, icon} from "./components.js";
import {entityLink} from "./links.js";
import {snapshotStatus, startShell} from "./shell.js";

export const main = document.getElementById("main-content");
export {number} from "./components.js";

export function pageHead(title, description, actions) {
  return h("header", {class: "research-heading"}, h("div", {}, h("h1", {}, title), description && h("p", {class: "muted"}, description)), actions);
}

export function entityAnchor(entity) {
  return h("a", {href: entityLink(entity)}, entityName(entity));
}

export function showError(error) {
  if (error.status === 409) snapshotStatus("Snapshot unavailable", false);
  main.removeAttribute("aria-busy");
  main.replaceChildren(pageHead("Research view unavailable"), h("p", {class: "research-error", role: "alert"}, error.message),
    h("a", {class: "section-link", href: "/graph"}, "Open Graph Explorer", icon("arrow-right")));
}

export async function startResearch(render, onSelect = node => location.assign(entityLink(node))) {
  let invalid = false;
  try {
    const snapshot = await startShell({onSelect, onAuthorityError: error => { invalid = true; showError(error); }});
    const content = await render(snapshot);
    if (invalid) return;
    main.replaceChildren(...content);
    main.removeAttribute("aria-busy");
  } catch (error) {
    showError(error);
  }
}
