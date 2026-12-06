import {KIND_STYLE, api, entityName, typeName} from "./components.js";
import {css} from "./graph.js";

const svgNS = "http://www.w3.org/2000/svg";
const encoder = new TextEncoder();

function svgElement(tag, attrs = {}, text) {
  const element = document.createElementNS(svgNS, tag);
  for (const [key, value] of Object.entries(attrs)) element.setAttribute(key, String(value));
  if (text != null) element.textContent = text;
  return element;
}

function legendFor(data) {
  const markers = [...new Set(data.nodes.map(node => node.kind))].map(kind => {
    const [token, shape] = KIND_STYLE[kind];
    return {kind, label: typeName(kind), shape, color: css(token), fill: css(token + "-bg"),
      dashed: kind === "Work"};
  });
  if (data.edges.length) markers.push({shape: "arrow", label: "Recorded direction", color: css("edge")});
  for (const [predicate, label, color, dash] of [
    ["USES_METHOD", "Verified method use", css("method"), null],
    ["MENTIONS_METHOD", "Textual mention", css("edge"), "5 4"],
    ["DESCRIBES_METHOD", "Descriptor mapping", css("edge"), "2 3"],
  ]) if (data.edges.some(edge => edge.predicate === predicate)) markers.push({shape: "arrow", label, color, dash});
  return markers;
}

function arrangeLegend(items, width) {
  const ctx = document.createElement("canvas").getContext("2d");
  ctx.font = "11px Inter, sans-serif";
  let x = 15, y = 37;
  const cells = items.map(item => {
    const measured = Math.ceil(ctx.measureText(item.label).width) + 35;
    if (x + measured > width - 12) { x = 15; y += 21; }
    const cell = {...item, x, y};
    x += measured;
    return cell;
  });
  return {height: y + 15, cells};
}

function nodeShape(renderer, shape, x, y, w, height, attrs, corner = 7) {
  if (shape === "ellipse") return svgElement("ellipse", {...attrs, cx: x, cy: y, rx: w / 2, ry: height / 2});
  if (shape === "round-rectangle") {
    return svgElement("rect", {...attrs, x: x - w / 2, y: y - height / 2, width: w, height,
      rx: Math.min(corner, w / 2, height / 2)});
  }
  const points = renderer.nodeShapes[shape]?.points;
  if (!points?.length) throw new Error("The SVG exporter encountered an unsupported node shape.");
  const polygon = [];
  for (let i = 0; i < points.length; i += 2) polygon.push(`${x + points[i] * w / 2},${y + points[i + 1] * height / 2}`);
  return svgElement("polygon", {...attrs, points: polygon.join(" ")});
}

function labelSVG(renderer, element) {
  // Reuse the pinned renderer's line wrapping, anchors, visibility and label rotation.
  const group = svgElement("g", {"data-label-for": element.id(), "pointer-events": "none"});
  let dx = 0, dy = 0, radians = 0, path = "";
  const transform = () => `translate(${dx} ${dy}) rotate(${radians * 180 / Math.PI})`;
  const context = {
    translate(x, y) { dx += Math.cos(radians) * x - Math.sin(radians) * y;
      dy += Math.sin(radians) * x + Math.cos(radians) * y; },
    rotate(angle) { radians += angle; },
    beginPath() { path = ""; },
    moveTo(x, y) { path += `M ${x} ${y} `; },
    lineTo(x, y) { path += `L ${x} ${y} `; },
    quadraticCurveTo(x, y, x2, y2) { path += `Q ${x} ${y} ${x2} ${y2} `; },
    closePath() { path += "Z"; },
    rect(x, y, w, h) { path += `M ${x} ${y} h ${w} v ${h} h ${-w} Z`; },
    fill() { group.append(svgElement("path", {d: path, fill: this.fillStyle, transform: transform()})); },
    stroke() { group.append(svgElement("path", {d: path, fill: "none", stroke: this.strokeStyle,
      "stroke-width": this.lineWidth, transform: transform()})); },
    fillText(text, x, y) {
      group.append(svgElement("text", {x, y, fill: this.fillStyle, style: "font: " + this.font,
        "text-anchor": {left: "start", center: "middle", right: "end"}[this.textAlign],
        "dominant-baseline": "text-after-edge", transform: transform()}, text));
    },
  };
  renderer.drawElementText(context, element);
  return group;
}

function edgePath(edge) {
  const from = edge.sourceEndpoint(), to = edge.targetEndpoint(), points = edge.controlPoints() || [];
  if (![from.x, from.y, to.x, to.y].every(Number.isFinite)) {
    throw new Error("One or more arrows overlap. Move the connected nodes apart before exporting.");
  }
  let d = `M ${from.x} ${from.y}`;
  if (!points.length) return d + ` L ${to.x} ${to.y}`;
  for (const [index, point] of points.entries()) {
    const next = points[index + 1];
    const end = next ? {x: (point.x + next.x) / 2, y: (point.y + next.y) / 2} : to;
    d += ` Q ${point.x} ${point.y} ${end.x} ${end.y}`;
  }
  return d;
}

function svgLegend(renderer, layout, x, y, width) {
  const legend = svgElement("g", {"aria-label": "Graph legend", "data-legend": "true", transform: `translate(${x} ${y})`});
  legend.append(svgElement("rect", {width, height: layout.height, fill: css("surface"), rx: 7, stroke: css("line")}),
    svgElement("text", {x: 15, y: 19, fill: css("text"), style: "font: 650 11px Inter, sans-serif"}, "PaperGraph · Legend"));
  for (const item of layout.cells) {
    const attrs = {stroke: item.color, fill: item.fill};
    if (item.shape === "arrow") {
      legend.append(svgElement("path", {d: `M ${item.x} ${item.y-3} h 13 m -3 -3 l 3 3 -3 3`,
        fill: "none", stroke: item.color, "stroke-dasharray": item.dash || "none"}));
    } else {
      if (item.dashed) attrs["stroke-dasharray"] = "3 2";
      legend.append(nodeShape(renderer, item.shape, item.x + 5, item.y - 3, 10, 10, attrs, 2));
    }
    legend.append(svgElement("text", {x: item.x + 18, y: item.y, fill: css("text"),
      style: "font: 11px Inter, sans-serif"}, item.label));
  }
  return legend;
}

export function makeSVG(graph, metadata, font = "") {
  const cy = graph.cy, bounds = cy.elements().boundingBox(), renderer = cy.renderer();
  const zones = graph.zones || [];
  const x = Math.min(bounds.x1, ...zones.map(zone => zone.x)) - 25;
  const y = Math.min(bounds.y1, ...zones.map(zone => zone.y)) - 23;
  const width = Math.max(410, Math.max(bounds.x2, ...zones.map(zone => zone.x + zone.w)) - x + 25);
  const contentHeight = Math.max(bounds.y2, ...zones.map(zone => zone.y + zone.h)) - y + 23;
  const legend = arrangeLegend(metadata.legend, width - 24);
  const height = contentHeight + legend.height + 12;
  const svg = svgElement("svg", {viewBox: `${x} ${y} ${width} ${height}`,
    width, height, role: "img", "aria-label": "PaperGraph knowledge graph"});
  svg.append(svgElement("title", {}, "PaperGraph knowledge graph"), svgElement("metadata", {}, JSON.stringify(metadata)));
  if (font) svg.append(svgElement("style", {},
    `@font-face{font-family:Inter;src:url(${font}) format("woff2");font-weight:100 900}`));
  svg.append(svgElement("rect", {x, y, width, height, fill: css("canvas")}));
  for (const zone of zones) {
    svg.append(svgElement("rect", {x: zone.x, y: zone.y, width: zone.w, height: zone.h, rx: 12,
      fill: css(zone.tone), "fill-opacity": .06, stroke: css(zone.tone), "stroke-opacity": .3, "data-group": zone.family}),
    svgElement("text", {x: zone.x + 9, y: zone.y + 15, fill: css("secondary"), style: "font: 650 11px Inter, sans-serif"}, zone.label));
  }
  const definitions = svgElement("defs");
  svg.append(definitions);
  const palette = new Map();
  for (const edge of cy.edges()) {
    const color = edge.style("target-arrow-color");
    if (!palette.has(color)) {
      const id = "arrow-" + palette.size;
      const marker = svgElement("marker", {id, markerWidth: 7, markerHeight: 7, refX: 6, refY: 3.5,
        orient: "auto", markerUnits: "userSpaceOnUse"});
      marker.append(svgElement("path", {d: "M 0 0 L 7 3.5 L 0 7 z", fill: color}));
      definitions.append(marker);
      palette.set(color, id);
    }
    const attributes = {d: edgePath(edge), fill: "none", stroke: edge.style("line-color"), "stroke-width": edge.numericStyle("width"),
      "marker-end": `url(#${palette.get(color)})`, opacity: edge.effectiveOpacity(), "data-predicate": edge.data("predicate"),
      "data-source": edge.data("source"), "data-target": edge.data("target"), "data-edge": edge.id()};
    const line = edge.style("line-style");
    if (line !== "solid") attributes["stroke-dasharray"] = line === "dotted" ? "2 3" : "5 4";
    svg.append(svgElement("path", attributes));
    svg.append(labelSVG(renderer, edge));
  }
  for (const node of cy.nodes()) {
    const info = node.data(), {x, y} = node.position();
    const shape = node.style("shape"), w = node.width(), height = node.height();
    const attrs = {fill: node.style("background-color"), stroke: node.style("border-color"), "data-node": node.id(),
      "stroke-width": node.numericStyle("border-width"), opacity: node.effectiveOpacity()};
    if (info.kind === "Work") attrs["stroke-dasharray"] = "5 3";
    const body = nodeShape(renderer, shape, x, y, w, height, attrs, node.numericStyle("corner-radius"));
    body.append(svgElement("title", {}, entityName(info)));
    svg.append(body);
    if (info.glyph) {
      const size = Math.min(w, height) * (node.hasClass("root") ? .49 : .54);
      svg.append(svgElement("image", {x: x - size / 2, y: y - size / 2, width: size, height: size,
        href: info.glyph, opacity: node.effectiveOpacity(), "data-glyph-for": node.id()}));
    }
    svg.append(labelSVG(renderer, node));
  }
  svg.append(svgLegend(renderer, legend, x + 12, y + contentHeight, width - 24));
  return new Blob([new XMLSerializer().serializeToString(svg)], {type: "image/svg+xml;charset=utf-8"});
}

async function svgFont() {
  const response = await fetch("/vendor/inter-4.1.woff2");
  if (!response.ok) throw new Error("The bundled export font is unavailable.");
  const data = await response.blob();
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(data);
  });
}

async function pngWithLegend(graph, data) {
  const bg = css("canvas"), scale = 3;
  const bitmap = await createImageBitmap(graph.cy.png({full: true, scale, bg, output: "blob"}));
  const width = Math.max(410, bitmap.width / scale), layout = arrangeLegend(data.legend, width - 24);
  const footer = svgLegend(graph.cy.renderer(), layout, 12, 4, width - 24);
  const svg = svgElement("svg", {width, height: layout.height + 16});
  svg.append(footer);
  const url = URL.createObjectURL(new Blob([new XMLSerializer().serializeToString(svg)], {type: "image/svg+xml"}));
  try {
    const image = new Image();
    image.src = url;
    await image.decode();
    const canvas = document.createElement("canvas");
    canvas.width = Math.ceil(width * scale);
    canvas.height = bitmap.height + (layout.height + 16) * scale;
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(bitmap, (canvas.width - bitmap.width) / 2, 0);
    ctx.drawImage(image, 0, bitmap.height, width * scale, (layout.height + 16) * scale);
    const result = await new Promise(resolve => canvas.toBlob(resolve, "image/png"));
    if (!result) throw new Error("The browser could not encode this PNG.");
    return withPNGProvenance(result, data);
  } finally {
    bitmap.close();
    URL.revokeObjectURL(url);
  }
}

function crc32(bytes) {
  let crc = 0xffffffff;
  for (const byte of bytes) {
    crc ^= byte;
    for (let index = 0; index < 8; index++) crc = (crc >>> 1) ^ (crc & 1 ? 0xedb88320 : 0);
  }
  return (crc ^ 0xffffffff) >>> 0;
}

async function withPNGProvenance(image, metadata) {
  // iTXt stores UTF-8 graph provenance before the terminating IEND chunk.
  const payload = encoder.encode("PaperGraph\0\0\0\0\0" + JSON.stringify(metadata));
  const chunk = new Uint8Array(12 + payload.length);
  const view = new DataView(chunk.buffer);
  view.setUint32(0, payload.length);
  chunk.set(encoder.encode("iTXt"), 4);
  chunk.set(payload, 8);
  view.setUint32(8 + payload.length, crc32(chunk.subarray(4, 8 + payload.length)));
  const bytes = new Uint8Array(await image.arrayBuffer());
  return new Blob([bytes.subarray(0, -12), chunk, bytes.subarray(-12)], {type: "image/png"});
}

export async function downloadGraph(graph, format, proof) {
  const data = graph.data;
  const keys = view => ({nodes: view.nodes.map(node => node.key), edges: view.edges.map(edge => edge.key)});
  const request = keys(data);
  const [metadata, font] = await Promise.all([api("export", request), format === "svg" ? svgFont() : ""]);
  if (JSON.stringify(keys(graph.data)) !== JSON.stringify(request)) {
    throw new Error("The visible graph changed during export. Export the current view again.");
  }
  delete metadata.elapsed_ms;
  if (proof) Object.assign(metadata, {query: proof});
  metadata.layout = {mode: graph.modeName, labels: graph.mode, groups: graph.zones,
    positions: graph.cy.nodes().map(node => ({id: node.id(), ...node.position()}))};
  metadata.legend = legendFor(data);
  let blob;
  if (format === "png") {
    blob = await pngWithLegend(graph, metadata);
  } else if (format === "svg") blob = makeSVG(graph, metadata, font);
  else blob = new Blob([JSON.stringify(metadata, null, 2) + "\n"], {type: "application/json;charset=utf-8"});
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = "papergraph." + format;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1500);
}
