import {KIND_STYLE, compact, entityName, h, icon, relationshipName} from "./components.js";
import {FAMILIES, edgeRoutes, forceLayout, openPosition, semanticLayout} from "./graph-layout.js";

const reducedMotion = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
export const css = token => getComputedStyle(document.documentElement).getPropertyValue("--" + token).trim();

const glyphs = new Map();
function glyph(kind) {
  const [tone, , , , name] = KIND_STYLE[kind];
  if (!name) return null;
  const color = css(tone);
  const key = name + color;
  if (!glyphs.has(key)) {
    const svg = icon(name);
    svg.setAttribute("stroke", color);
    svg.setAttribute("width", "24");
    svg.setAttribute("height", "24");
    svg.removeAttribute("class");
    glyphs.set(key, "data:image/svg+xml," + encodeURIComponent(new XMLSerializer().serializeToString(svg)));
  }
  return glyphs.get(key);
}

function stylesheet() {
  const accent = css("accent"), text = css("text"), canvas = css("canvas");
  return [
    {selector: "node", style: {
      shape: "ellipse", "background-opacity": 1, "border-width": 1.35, "corner-radius": 9,
      color: text, label: "data(caption)", "font-family": "Inter, Segoe UI, sans-serif", "font-size": 12,
      "font-weight": 600, "text-wrap": "wrap", "text-valign": "bottom", "text-halign": "center",
      "text-justification": "center", "line-height": 1.13, "text-margin-y": 6, "text-max-width": 137,
      "min-zoomed-font-size": 4, "text-background-color": canvas, "text-background-opacity": .75,
      "text-background-padding": 2, "text-background-shape": "round-rectangle", "overlay-opacity": 0,
    }},
    ...Object.entries(KIND_STYLE).map(([kind, [tone, shape, width, height]]) => ({
      selector: `node[kind="${kind}"]`, style: {
        shape, width, height, "background-color": css(tone + "-bg"), "border-color": css(tone),
        ...(kind === "Work" ? {"border-style": "dashed", "border-dash-pattern": [3, 2]} : {}),
      },
    })),
    {selector: "node[glyph]", style: {"background-image": "data(glyph)", "background-width": "54%",
      "background-height": "54%"}},
    {selector: "node.root", style: {width: 72, height: 72, "border-color": accent, "border-width": 2.65,
      "background-width": "49%", "background-height": "49%", "text-max-width": 177, "font-weight": 700}},
    {selector: "node.path-point", style: {"text-max-width": 153}},
    {selector: "node.label-top", style: {"text-valign": "top", "text-margin-y": -6}},
    {selector: "node.label-right", style: {"text-valign": "center", "text-halign": "right", "text-margin-x": 7, "text-margin-y": 0}},
    {selector: "node.label-left", style: {"text-valign": "center", "text-halign": "left", "text-margin-x": -7, "text-margin-y": 0}},
    {selector: 'node.dense-marker[kind="Work"]', style: {width: 24, height: 23}},
    {selector: 'node.dense-marker[kind="Keyword"]', style: {width: 24, height: 19}},
    {selector: "node.chosen, node.path-witness", style: {"border-color": accent, "border-width": 2.65, "z-index": 10}},
    {selector: "node.hovered", style: {"border-width": 2.4, "z-index": 12}},
    {selector: "edge", style: {
      width: 1.27, "curve-style": "unbundled-bezier", "control-point-distances": "data(bends)",
      "control-point-weights": "data(weights)", "line-color": css("edge"), "target-arrow-color": css("edge"),
      "target-arrow-shape": "triangle", "arrow-scale": .87, color: css("secondary"),
      "font-size": 9.9, "font-family": "Inter, Segoe UI, sans-serif", "font-weight": 600,
      "text-rotation": "autorotate", "text-background-shape": "round-rectangle", "text-background-color": canvas,
      "text-background-opacity": .97, "text-background-padding": 3, "min-zoomed-font-size": 4,
      "overlay-opacity": 0, "target-distance-from-node": 3, "source-distance-from-node": 1,
    }},
    {selector: "edge.edge-label", style: {label: "data(display)"}},
    {selector: 'edge[predicate="USES_METHOD"]', style: {
      width: 1.9, "line-color": css("method"), "target-arrow-color": css("method"),
    }},
    {selector: 'edge[predicate="MENTIONS_METHOD"]', style: {"line-style": "dashed", "line-dash-pattern": [6, 4]}},
    {selector: 'edge[predicate="DESCRIBES_METHOD"]', style: {"line-style": "dotted"}},
    {selector: "edge.dense-citation", style: {width: .9, "line-opacity": .49}},
    {selector: "edge.path-witness", style: {width: 2, "line-opacity": 1, "line-color": accent, "target-arrow-color": accent}},
    {selector: "edge.chosen, edge.path-current, edge.hovered", style: {width: 2.55, "line-opacity": 1, "line-color": accent,
      "target-arrow-color": accent, label: "data(display)", color: css("accent-ink"), "z-index": 12}},
    {selector: "node.faded", style: {opacity: .76}},
    {selector: "edge.faded", style: {opacity: .55}},
    {selector: "node.node-label-hidden, edge.edge-label-hidden", style: {label: ""}},
  ];
}

function overlaps(a, b) {
  return a.x < b.x + b.w && a.x + a.w > b.x && a.y < b.y + b.h && a.y + a.h > b.y;
}

function labelBox(position, body, width, height, place) {
  const {x, y} = position;
  if (place === "right") return {x: x + body.w / 2 + 5, y: y - height / 2, w: width, h: height};
  if (place === "left") return {x: x - body.w / 2 - 5 - width, y: y - height / 2, w: width, h: height};
  if (place === "top") return {x: x - width / 2, y: y - body.h / 2 - 4 - height, w: width, h: height};
  return {x: x - width / 2, y: y + body.h / 2 + 4, w: width, h: height};
}

function graphFrame(cy, zones) {
  const bb = cy.elements().boundingBox({includeLabels: true});
  const x1 = Math.min(bb.x1, ...zones.map(zone => zone.x));
  const y1 = Math.min(bb.y1, ...zones.map(zone => zone.y));
  const x2 = Math.max(bb.x2, ...zones.map(zone => zone.x + zone.w));
  const y2 = Math.max(bb.y2, ...zones.map(zone => zone.y + zone.h));
  return {x1, y1, x2, y2};
}

export class GraphSurface {
  constructor(container, handlers) {
    this.container = container;
    this.handlers = handlers;
    this.mode = "auto";
    this.positions = new Map();
    this.generation = 0;
    this.modeName = "focus";
    this.measureText = document.createElement("canvas").getContext("2d");
    this.backdrop = h("div", {class: "graph-groups", "aria-hidden": "true"});
    container.before(this.backdrop);
    this.zoneElements = new Map();
    this.cy = globalThis.cytoscape({container, elements: [], style: stylesheet(), layout: {name: "preset"},
      minZoom: .15, maxZoom: 3.25, selectionType: "single", boxSelectionEnabled: false});
    let lastTap, repeatedTap;
    this.cy.on("tap", "node, edge", event => {
      const element = event.target;
      repeatedTap = lastTap === element.id();
      lastTap = element.id();
      this.select(element.id());
      handlers.select(element.isNode() ? "node" : "edge", element.data());
    });
    this.cy.on("tap", event => {
      if (event.target !== this.cy) return;
      lastTap = null;
      if (!this.view?.sequences) this.select();
    });
    this.cy.on("dbltap", "node", event => {
      if (repeatedTap && lastTap === event.target.id()) handlers.expand(event.target.data());
      lastTap = null;
    });
    this.cy.on("mouseover", "node, edge", event => {
      const element = event.target;
      element.addClass("hovered");
      handlers.hover?.(element.data(), event.renderedPosition);
      this.updateLabels();
    });
    this.cy.on("mouseout", "node, edge", event => {
      event.target.removeClass("hovered"); handlers.hover?.(); this.updateLabels();
    });
    this.cy.on("viewport", () => {
      handlers.hover?.();
      this.paintGroups();
    });
    this.cy.on("zoom", () => {
      if (!this.fitting) this.updateLabels();
      handlers.zoom(this.cy.zoom());
    });
    this.cy.on("dragfree", "node", () => { this.refreshRoutes(); this.updateLabels(); });
    new ResizeObserver(() => { this.cy.resize(); this.paintGroups(); }).observe(container);
    container.addEventListener("keydown", event => {
      const moves = {ArrowLeft: [28, 0], ArrowRight: [-28, 0], ArrowUp: [0, 28], ArrowDown: [0, -28]};
      const move = moves[event.key];
      if (move) this.cy.panBy({x: move[0], y: move[1]});
      else if (event.key === "+" || event.key === "=") this.zoom(1.25);
      else if (event.key === "-") this.zoom(.8);
      else if (event.key.toLowerCase() === "f") this.fit();
      else return;
      event.preventDefault();
    });
  }

  get data() {
    return {nodes: this.cy.nodes().map(element => element.data()), edges: this.cy.edges().map(element => element.data())};
  }

  setView(view, root, layout, preserve = false) {
    const start = performance.now();
    this.generation++;
    this.activeLayout?.stop();
    const keep = preserve && this.root?.id === root?.id && this.cy.nodes().length > 0;
    if (keep) this.cy.nodes().forEach(node => this.positions.set(node.id(), node.position()));
    else this.positions.clear();
    this.view = view;
    this.root = root;
    this.plan = semanticLayout(view, root);
    const nodes = new Set(view.nodes.map(node => node.id)), edges = new Set(view.edges.map(edge => edge.id));
    this.cy.batch(() => {
      if (!keep) this.cy.elements().remove();
      else this.cy.elements().filter(element => !(element.isNode() ? nodes : edges).has(element.id())).remove();
      const taken = this.cy.nodes().map(node => node.position());
      const dense = view.nodes.length > 41;
      for (const node of view.nodes) if (this.cy.getElementById(node.id).empty()) {
        const candidate = this.plan.positions.get(node.id);
        const point = this.positions.get(node.id) || (keep ?
          openPosition(candidate, taken, dense ? 47 : 98, dense ? 40 : 57) : candidate);
        taken.push(point);
        this.cy.add({group: "nodes", position: point, data: {...node, display: compact(entityName(node), 68),
          caption: compact(entityName(node), 68), titled: Boolean(node.label), glyph: glyph(node.kind)},
          classes: node.id === root?.id ? "root" : view.sequences?.length ? "path-point" : ""});
      }
      for (const edge of view.edges) if (this.cy.getElementById(edge.id).empty()) {
        this.cy.add({group: "edges", data: {...edge, display: relationshipName(edge.predicate), bends: 12, weights: .49}});
      }
    });
    if (!keep && this.cy.nodes().length) this.layout(layout, false, start);
    else {
      this.refreshRoutes();
      this.updateLabels();
      this.refreshGroups();
      if (view.nodes.length) performance.measure("explorer-render", {start, end: performance.now(), detail: "reconcile"});
    }
  }

  refreshRoutes() {
    if (!this.view?.edges.length) return;
    const cy = this.cy, positions = new Map(cy.nodes().map(node => [node.id(), node.position()]));
    const membership = this.modeName === "focus" || this.modeName === "cose" ? this.plan.membership : new Map();
    const routes = edgeRoutes(this.view, positions, membership);
    const citationCount = this.view.edges.filter(edge => edge.predicate === "CITES").length;
    cy.batch(() => cy.edges().forEach(edge => {
      edge.data(routes.get(edge.id()));
      edge.toggleClass("dense-citation", citationCount > 14 && edge.data("predicate") === "CITES");
    }));
  }

  layout(mode, animate = true, start = performance.now()) {
    if (!this.cy.nodes().length) return;
    const generation = ++this.generation;
    this.activeLayout?.stop();
    this.modeName = mode;
    const custom = mode === "focus" || mode === "cose";
    let points = this.plan.positions;
    if (mode === "cose") {
      const startForce = performance.now();
      points = forceLayout(this.view, this.plan, this.root);
      performance.measure("explorer-force", {start: startForce, end: performance.now(), detail: points.size});
    }
    const animated = animate && !reducedMotion();
    const options = {name: custom ? "preset" : mode, padding: 30, fit: false, animate: animated,
      animationDuration: 235, animationEasing: "ease-out", spacingFactor: mode === "focus" ? 1 : 1.15};
    if (custom) options.positions = node => points.get(node.id());
    if (mode === "breadthfirst") Object.assign(options, {directed: true,
      roots: this.root ? this.cy.getElementById(this.root.id) : undefined});
    this.backdrop.hidden = true;
    const layout = this.cy.layout(options);
    this.activeLayout = layout;
    layout.one("layoutstop", () => {
      if (generation !== this.generation) return;
      this.refreshRoutes();
      this.refreshGroups();
      this.fit();
      performance.measure("explorer-render", {start, end: performance.now(),
        detail: animated ? "animated" : mode === "cose" ? "force" : "layout"});
    });
    layout.run();
  }

  refreshGroups() {
    this.zones = [];
    if (this.modeName === "focus") {
      const grouped = new Map();
      for (const [id, family] of this.plan.membership) {
        const group = grouped.get(family) || this.cy.collection();
        grouped.set(family, group.union(this.cy.getElementById(id)));
      }
      for (const [family, nodes] of grouped) {
        if (nodes.empty()) continue;
        const box = nodes.boundingBox({includeLabels: false, includeOverlays: false});
        const zone = {...FAMILIES[family], family, count: nodes.length,
          x: box.x1 - 39, y: box.y1 - 34, w: box.w + 78, h: box.h + 79};
        this.zones.push(zone);
      }
    }
    this.zoneElements = new Map(this.zones.map(zone => [zone.family,
      h("div", {class: "graph-zone", "data-group": zone.family},
        h("span", {}, zone.label), h("small", {}, zone.count))]));
    this.backdrop.replaceChildren(...this.zoneElements.values());
    this.backdrop.hidden = !this.zones.length;
    this.paintGroups();
  }

  paintGroups() {
    if (this.backdrop.hidden) return;
    const {x, y} = this.cy.pan(), zoom = this.cy.zoom();
    for (const zone of this.zones || []) {
      const element = this.zoneElements.get(zone.family);
      element.style.transform = `translate(${x + zone.x * zoom}px, ${y + zone.y * zoom}px)`;
      element.style.width = zone.w * zoom + "px";
      element.style.height = zone.h * zoom + "px";
      element.style.setProperty("--zone-color", css(zone.tone));
      element.classList.toggle("zone-tight", zone.w * zoom < 120);
    }
  }

  theme() {
    this.cy.style(stylesheet());
    this.cy.batch(() => this.cy.nodes().forEach(node => node.data("glyph", glyph(node.data("kind")))));
    this.updateLabels();
    this.paintGroups();
  }

  fit() {
    if (!this.cy.elements().length) return;
    this.fitting = true;
    this.cy.fit(graphFrame(this.cy, this.zones || []), 23);
    const maxFit = this.cy.width() > 1300 ? 1.62 : 1.38;
    if (this.cy.zoom() > maxFit) this.zoom(maxFit / this.cy.zoom());
    this.fitting = false;
    this.updateLabels();
  }

  zoom(factor) {
    this.cy.zoom({level: this.cy.zoom() * factor, renderedPosition: {x: this.cy.width() / 2, y: this.cy.height() / 2}});
  }

  updateLabels() {
    const cy = this.cy, auto = this.mode === "auto", hide = this.mode === "off", zoom = cy.zoom(), density = cy.nodes().length;
    const font = Math.max(11.5, Math.min(22, 10.5 / zoom));
    const items = cy.nodes().map(node => {
      const important = node.is(".root,.chosen,.path-witness,.hovered");
      const kind = node.data("kind");
      const score = important ? 0 : kind === "ResearchPaper" || kind === "ResearchMethod" ? 1 :
        kind === "Work" || kind === "Authorship" ? 5 : kind === "Keyword" ? 4 : kind === "Author" ? 2 : 3;
      return {node, important, kind, score, position: node.renderedPosition(),
        w: node.renderedOuterWidth() + 3, h: node.renderedOuterHeight() + 3};
    }).sort((a, b) => a.score - b.score);
    const occupied = items.map(item => ({x: item.position.x - item.w / 2, y: item.position.y - item.h / 2, w: item.w, h: item.h}));
    const pan = cy.pan();
    for (const zone of this.zones || []) {
      occupied.push({x: pan.x + zone.x * zoom + 5, y: pan.y + zone.y * zoom + 3,
        w: Math.min(zone.w * zoom - 9, zone.label.length * 5.4), h: 15});
    }
    cy.batch(() => {
      for (const item of items) {
        const {node, important, kind, position} = item;
        node.toggleClass("dense-marker", density > 42);
        const keep = important || kind !== "Authorship" && (kind !== "Work" || node.data("titled") || zoom > .92);
        const condensed = auto && !important && density > 42;
        const caption = condensed && kind === "Keyword" ? compact(node.data("display"), 20) :
          condensed && kind === "ResearchTopic" ? compact(node.data("display"), 37) : node.data("display");
        if (caption !== node.data("caption")) node.data("caption", caption);
        const fontSize = node.hasClass("root") ? Math.max(14, font * 1.18) : condensed && kind === "Keyword" ? font * .88 : font;
        const widthLimit = node.hasClass("root") ? 177 : node.hasClass("path-point") ? 153 : 137;
        this.measureText.font = `${node.hasClass("root") ? 700 : 600} ${fontSize}px Inter`;
        const words = caption.split(/\s+/u);
        const lines = [""];
        for (const word of words) {
          const last = lines.at(-1), joined = last ? last + " " + word : word;
          if (last && this.measureText.measureText(joined).width > widthLimit) lines.push(word);
          else lines[lines.length - 1] = joined;
        }
        const width = Math.max(...lines.map(line => this.measureText.measureText(line).width)) * zoom + 5;
        const height = lines.length * fontSize * zoom * 1.16 + 4;
        const choices = important ? ["bottom", "top", "right", "left"] : ["bottom", "right", "left", "top"];
        let place = choices.find(side => {
          const bounds = labelBox(position, item, width, height, side);
          return bounds.x >= 2 && bounds.y >= 2 && bounds.x + bounds.w <= cy.width() - 2 &&
            bounds.y + bounds.h <= cy.height() - 2 && !occupied.some(box => overlaps(box, bounds));
        });
        if (important || !auto) place ||= "bottom";
        const visible = !hide && (!auto || keep) && Boolean(place);
        if (visible) occupied.push(labelBox(position, item, width, height, place));
        node.style("font-size", fontSize);
        node.toggleClass("node-label-hidden", !visible);
        for (const side of ["top", "right", "left"]) node.toggleClass("label-" + side, visible && place === side);
      }
      cy.edges().forEach(edge => {
        edge.toggleClass("edge-label-hidden", hide);
        edge.toggleClass("edge-label", this.mode === "all");
      });
    });
  }

  select(id) {
    const cy = this.cy;
    cy.elements().removeClass("chosen faded");
    const picked = id ? cy.getElementById(id) : cy.collection();
    if (picked.nonempty() && !cy.elements(".path-witness").length) {
      const nearby = picked.isEdge() ? picked.union(picked.connectedNodes()) : picked.closedNeighborhood();
      cy.elements().difference(nearby).addClass("faded");
    }
    picked.addClass("chosen");
    this.updateLabels();
  }

  highlight(sequence = [], current) {
    const cy = this.cy;
    cy.elements().removeClass("path-witness path-current faded chosen");
    let members = cy.collection();
    for (const id of sequence) {
      const edge = cy.getElementById(id);
      members = members.union(edge).union(edge.connectedNodes());
    }
    if (members.nonempty()) {
      members.addClass("path-witness");
      cy.elements().difference(members).addClass("faded");
    }
    if (current) cy.getElementById(current).addClass("path-current");
    this.updateLabels();
  }
}
