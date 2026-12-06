export function linkTo(path, values) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(values)) {
    if (value != null) params.set(key, JSON.stringify(value));
  }
  return `${path}?${params}`;
}

export function linkValue(key) {
  const value = new URLSearchParams(location.search).get(key);
  if (value === null) return null;
  try {
    return JSON.parse(value);
  } catch (error) {
    throw new Error("This link contains an invalid selection. Open the item from PaperGraph and try again.", {cause: error});
  }
}

export const graphLink = node => linkTo("/graph", {focus: node.key});
export const entityLink = node => node.kind === "ResearchPaper" ? linkTo("/paper", {node: node.key}) : graphLink(node);
export const evidenceLink = edge => linkTo("/evidence", {edge});
