// Computational layouts only. Group membership never creates graph elements.
export const FAMILIES = {
  people: {label: "Authorship and affiliations", tone: "author"},
  concepts: {label: "Topics and keywords", tone: "topic"},
  methods: {label: "Research methods", tone: "method"},
  sources: {label: "Sources", tone: "source"},
  citations: {label: "Citation network", tone: "work"},
  works: {label: "Research papers", tone: "paper"},
  schema: {label: "Record categories", tone: "class"},
};

export function adjacentNodes(view) {
  const adjacent = new Map(view.nodes.map(node => [node.id, new Set()]));
  for (const edge of view.edges) {
    adjacent.get(edge.source).add(edge.target);
    adjacent.get(edge.target).add(edge.source);
  }
  return adjacent;
}

export function openPosition(candidate, taken, minX = 104, minY = 64) {
  for (let offset = 0; offset < 6; offset++) {
    for (let side = 0; side < (offset ? 8 : 1); side++) {
      const angle = side * Math.PI / 4;
      const point = {x: candidate.x + Math.cos(angle) * offset * 49, y: candidate.y + Math.sin(angle) * offset * 49};
      if (taken.every(other => Math.abs(point.x - other.x) >= minX || Math.abs(point.y - other.y) >= minY)) return point;
    }
  }
  return {x: candidate.x, y: Math.max(candidate.y, ...taken.map(point => point.y)) + minY};
}

function familiesFor(view, anchor) {
  const cited = new Set(view.edges.filter(edge => edge.predicate === "CITES").flatMap(edge => [edge.source, edge.target]));
  const membership = new Map();
  for (const node of view.nodes) {
    if (node.id === anchor?.id) continue;
    const kind = node.kind;
    const family = {
      Author: "people", Authorship: "people", Institution: "people",
      ResearchTopic: "concepts", Subfield: "concepts", Field: "concepts", Domain: "concepts", Keyword: "concepts",
      ResearchMethod: "methods", PublicationSource: "sources", Work: "citations", KnowledgeClass: "schema",
    }[kind] || (cited.has(node.id) ? "citations" : "works");
    membership.set(node.id, family);
  }
  return membership;
}

function proofPositions(view, adjacent) {
  const path = view.sequences.reduce((longest, next) => next.edges.length > longest.edges.length ? next : longest);
  const edges = new Map(view.edges.map(edge => [edge.id, edge]));
  let endpoint = path.start;
  const ids = [endpoint];
  for (const key of path.edges) {
    const edge = edges.get(key);
    endpoint = edge.source === endpoint ? edge.target : edge.source;
    ids.push(endpoint);
  }
  const chain = [...new Set(ids)];
  const positions = new Map(chain.map((id, index) => [id, {
    x: (index - (chain.length - 1) / 2) * 177, y: index % 2 ? 18 : -17,
  }]));
  for (const node of view.nodes) {
    if (positions.has(node.id)) continue;
    const near = [...adjacent.get(node.id)].find(id => positions.has(id));
    const point = positions.get(near) || {x: 0, y: 0};
    positions.set(node.id, openPosition({x: point.x + 49, y: point.y - 108}, [...positions.values()]));
  }
  return positions;
}

function coordinates(ids, width, height, columns) {
  const rows = Math.ceil(ids.length / columns);
  return new Map(ids.map((id, index) => [id, {
    x: (index % columns - (Math.min(columns, ids.length - Math.floor(index / columns) * columns) - 1) / 2) * width,
    y: (Math.floor(index / columns) - (rows - 1) / 2) * height,
  }]));
}

function peopleCoordinates(ids, view, adjacent, anchor) {
  const credits = view.nodes.filter(node => node.kind === "Authorship" && ids.includes(node.id)).map(node => node.id);
  if (!credits.length || credits.length > 5) return coordinates(ids, 105, 78, Math.ceil(Math.sqrt(ids.length)));
  const allowed = new Set(ids), positions = new Map();
  const degrees = new Map(credits.map(id => [id, adjacent.get(id).size]));
  const height = credits.length > 3 ? 112 : Math.max(105, Math.max(...degrees.values()) * 33);
  const byKind = new Map(view.nodes.map(node => [node.id, node.kind]));
  credits.sort((a, b) => Number(adjacent.get(b).has(anchor?.id)) - Number(adjacent.get(a).has(anchor?.id)));
  credits.forEach((id, index) => {
    const y = (index - (credits.length - 1) / 2) * height;
    positions.set(id, {x: 45 + Math.abs(index - (credits.length - 1) / 2) * 12, y});
    const neighbors = [...adjacent.get(id)].filter(key => allowed.has(key) && byKind.get(key) !== "Authorship" && !positions.has(key));
    neighbors.forEach((key, offset) => {
      const lane = offset - (neighbors.length - 1) / 2;
      positions.set(key, openPosition({x: -91 - (offset % 2) * 42, y: y + lane * 60}, [...positions.values()], 95, 53));
    });
  });
  for (const id of ids) if (!positions.has(id)) {
    positions.set(id, openPosition({x: -91, y: 0}, [...positions.values()], 103, 57));
  }
  return positions;
}

function limits(points) {
  const all = [...points.values()];
  return {left: Math.min(...all.map(point => point.x)) - 57, right: Math.max(...all.map(point => point.x)) + 57,
    top: Math.min(...all.map(point => point.y)) - 38, bottom: Math.max(...all.map(point => point.y)) + 49};
}

function measured(family, points) {
  const box = limits(points);
  return {family, points, box, width: box.right - box.left, height: box.bottom - box.top};
}

export function semanticLayout(view, root) {
  const adjacent = adjacentNodes(view);
  const anchor = root || view.nodes.find(node => node.kind === "ResearchPaper") || view.nodes[0];
  if (!anchor) return {positions: new Map(), membership: new Map()};
  if (view.sequences?.some(path => path.edges.length)) {
    return {positions: proofPositions(view, adjacent), membership: new Map()};
  }
  const membership = familiesFor(view, anchor);
  const positions = new Map([[anchor.id, {x: 0, y: 0}]]);
  const boxes = [];
  const compact = view.nodes.length <= 29;
  for (const family of Object.keys(FAMILIES)) {
    const ids = [...membership.keys()].filter(id => membership.get(id) === family);
    if (!ids.length) continue;
    const aspect = family === "citations" ? 1.5 : 1.15;
    const columns = Math.min(family === "citations" ? 8 : 5, Math.max(1, Math.ceil(Math.sqrt(ids.length * aspect))));
    const width = compact ? 114 : family === "citations" ? 68 : 101;
    const points = family === "people" ? peopleCoordinates(ids, view, adjacent, anchor) :
      coordinates(ids, width, compact ? 82 : 64, columns);
    if (compact && family === "concepts" && ids.length === 3) {
      const point = points.get(ids[1]);
      point.y -= 38;
    }
    boxes.push(measured(family, points));
  }

  function place(box, left, top) {
    for (const [id, point] of box.points) {
      positions.set(id, {x: point.x + left - box.box.left, y: point.y + top - box.box.top});
    }
  }

  const heavyCitations = boxes.find(box => box.family === "citations" && box.points.size >= 8);
  const core = boxes.filter(box => ["sources", "works", "schema"].includes(box.family) && box.points.size <= 3);
  if (compact && !heavyCitations) {
    const people = boxes.find(box => box.family === "people");
    if (people) place(people, -129 - people.width, -people.height / 2 + 5);
    let upper = -141;
    for (const box of core) {
      place(box, -box.width / 2 + 6, upper - box.height);
      upper -= box.height + 17;
    }
    const concepts = boxes.find(box => box.family === "concepts");
    const right = boxes.filter(box => box !== people && !core.includes(box) && box !== concepts);
    let bottom = 69;
    if (concepts) {
      place(concepts, 116, -concepts.height + 29);
      bottom = 82;
    }
    for (const box of right) {
      place(box, 116, bottom);
      bottom += box.height + 19;
    }
  } else {
    const lead = heavyCitations || [...boxes].sort((a, b) => b.points.size - a.points.size)[0];
    if (!lead) return {positions, membership};
    place(lead, 112, -lead.height / 2);
    const panel = boxes.filter(box => box !== lead);
    const order = ["people", "methods", "concepts", "sources", "works", "schema", "citations"];
    const remaining = panel.sort((a, b) => order.indexOf(a.family) - order.indexOf(b.family));
    const panelWidth = Math.max(529, ...panel.map(box => box.width));
    const shelves = [];
    while (remaining.length) {
      const row = [remaining.shift()];
      let width = row[0].width;
      while (remaining.length && width + remaining[0].width + 12 <= panelWidth) {
        row.push(remaining.shift());
        width += row.at(-1).width + 12;
      }
      shelves.push({row, height: Math.max(...row.map(box => box.height)), width});
    }
    let top = -shelves.reduce((height, shelf) => height + shelf.height + 12, -12) / 2;
    for (const shelf of shelves) {
      let left = -89 - (panelWidth + shelf.width) / 2;
      for (const box of shelf.row) {
        place(box, left, top + (shelf.height - box.height) / 2);
        left += box.width + 12;
      }
      top += shelf.height + 12;
    }
  }
  return {positions, membership};
}

export function forceLayout(view, seed, root) {
  const ids = view.nodes.map(node => node.id);
  const indices = new Map(ids.map((id, index) => [id, index]));
  const base = ids.map(id => seed.positions.get(id));
  const points = base.map(point => ({...point}));
  const nearby = adjacentNodes(view);
  const sizes = ids.map(id => nearby.get(id).size);
  const fixed = indices.get(root?.id);
  const springs = view.edges.filter(edge => edge.source !== edge.target).map(edge => ({
    a: indices.get(edge.source), b: indices.get(edge.target),
    cross: seed.membership.get(edge.source) !== seed.membership.get(edge.target),
  }));
  for (let iteration = 0; iteration < (ids.length > 48 ? 56 : 76); iteration++) {
    const vector = points.map((point, index) => ({x: (base[index].x - point.x) * .047, y: (base[index].y - point.y) * .047}));
    for (let a = 0; a < points.length; a++) for (let b = a + 1; b < points.length; b++) {
      const dx = points[b].x - points[a].x || .01, dy = points[b].y - points[a].y || .01;
      const distance = Math.hypot(dx, dy);
      if (ids.length > 48 && distance > 220) continue;
      const repulsion = Math.min(18, 820 / Math.max(32, distance) ** 1.36 +
        (distance < 52 ? (52 - distance) * .32 : 0));
      const x = dx / distance * repulsion, y = dy / distance * repulsion;
      vector[a].x -= x; vector[a].y -= y; vector[b].x += x; vector[b].y += y;
    }
    for (const {a, b, cross} of springs) {
      const dx = points[b].x - points[a].x, dy = points[b].y - points[a].y;
      const distance = Math.hypot(dx, dy) || 1;
      const original = Math.hypot(base[b].x - base[a].x, base[b].y - base[a].y);
      const desired = cross ? Math.max(132, original * .83) : Math.max(75, Math.min(original, 145));
      const attraction = (distance - desired) * (cross ? .034 : .064) /
        Math.sqrt(Math.max(1, sizes[a], sizes[b]));
      const x = dx / distance * attraction, y = dy / distance * attraction;
      vector[a].x += x; vector[a].y += y; vector[b].x -= x; vector[b].y -= y;
    }
    const cap = Math.max(1.5, 12 - iteration * .17);
    for (const [index, point] of points.entries()) {
      if (index === fixed) continue;
      const {x, y} = vector[index], scale = Math.min(1, cap / (Math.hypot(x, y) || 1));
      point.x += x * scale; point.y += y * scale;
    }
  }
  return new Map(ids.map((id, index) => [id, points[index]]));
}

export function edgeRoutes(view, positions, membership) {
  const groups = new Map();
  for (const edge of view.edges) {
    const key = JSON.stringify([edge.source, edge.target].sort());
    const group = groups.get(key) || [];
    group.push(edge);
    groups.set(key, group);
  }
  const citations = [...membership.values()].filter(family => family === "citations").length;
  const result = new Map();
  for (const group of groups.values()) group.forEach((edge, index) => {
    const start = positions.get(edge.source), end = positions.get(edge.target);
    const direction = edge.source <= edge.target ? 1 : -1;
    let bends = edge.source === edge.target ? 42 + index * 16 :
      direction * (group.length > 1 ? (index - (group.length - 1) / 2) * 30 : 12);
    let weights = .49;
    const isCorridor = group.length === 1 && citations >= 12 && edge.predicate === "CITES" &&
      edge.source !== edge.target && start && end && Math.abs(end.x - start.x) > 180;
    if (isCorridor) {
      const entry = membership.get(edge.target) === "citations" ? end : start;
      const hub = entry === end ? start : end;
      const point = {x: hub.x + (entry.x - hub.x) * .28, y: hub.y + (entry.y - hub.y) * .09};
      const dx = end.x - start.x, dy = end.y - start.y, length = Math.hypot(dx, dy);
      weights = Math.max(.16, Math.min(.83, ((point.x - start.x) * dx + (point.y - start.y) * dy) / length ** 2));
      bends = Math.max(-105, Math.min(105, (-(point.x - start.x) * dy + (point.y - start.y) * dx) / length));
    }
    result.set(edge.id, {bends, weights});
  });
  return result;
}
