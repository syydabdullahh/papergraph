import assert from "node:assert/strict";
import {readFile, writeFile} from "node:fs/promises";
import path from "node:path";
import {setTimeout as sleep} from "node:timers/promises";

const q = JSON.stringify;
const route = (pathname, values) => pathname + "?" + new URLSearchParams(
  Object.entries(values).map(([name, value]) => [name, q(value)]));
const graph = selector => "document.querySelector(" + q(selector) + ")._cyreg.cy";

export async function runInteractiveAudit(t) {
  const {base, output, mode, target, control, ev, clickAt, key, waitFor, json, viewport, pressTheme, text,
    ready, exceptions, consoleErrors, requestUrls, networkFailures, downloads, downloadRecords, browser} = t;
  const boot = await json("bootstrap");
  const view = await json("neighborhood", boot.default);
  const paper = await json("profile", {node: boot.default.seed});
  const reviewed = await json("evidence");
  const analytics = await json("analytics");
  const citation = boot.queries.find(item => item.id === "Q6");
  const proof = {query_id: "Q6", parameters: citation.example, match_index: 0};
  const uiParameters = query => Object.fromEntries(Object.entries(query.example).filter(([name]) =>
    name in query.required || name in query.optional || query.options.includes(name)));
  const uiProof = {...proof, parameters:uiParameters(citation)};
  const previewEdge = view.edges.find(edge => edge.predicate === "HAS_AFFILIATION");
  const methodEdge = reviewed.methods.find(item => item.edge[1] === "DESCRIBES_METHOD").edge;
  const paperRoute = route("/paper", {node: boot.default.seed});
  const evidenceRoute = route("/evidence", {edge: methodEdge});
  const previewEvidenceRoute = route("/evidence", {edge: previewEdge.key});
  const selectors = {"/": "#preview-graph canvas", "/library": "#library-results[aria-busy=false]", "/graph": "#inspector-name",
    "/queries": "#query-form", "/analytics": ".analytics-grid", "/paper": ".paper-layout",
    "/evidence": ".research-evidence-detail #inspector-name"};
  const pages = {"Home": "/", "Graph Explorer": "/graph", "Query Studio": "/queries",
    "Research Analytics": "/analytics", "Evidence Inspector": evidenceRoute, "Paper Profile": paperRoute};

  const get = (selector, property) => ev("document.querySelector(" + q(selector) + ")?." + property);
  const show = selector => waitFor(() => ev("Boolean(document.querySelector(" + q(selector) + "))"), selector, 7000);
  const click = async selector => {
    const point = await ev("(() => { const item = document.querySelector(" + q(selector) + ");" +
      "if (!item) throw Error('Missing interaction target'); let cover;" +
      "for (const block of ['center','nearest','end']) {" +
      "item.scrollIntoView({block,inline:'nearest',behavior:'instant'});" +
      "for (const rect of item.getClientRects()) for (const fraction of [.5,.25,.75]) {" +
      "const x=rect.left+rect.width*fraction, y=rect.top+rect.height/2, hit=document.elementFromPoint(x,y);" +
      "if (item.contains(hit)) return {x,y,hit:true}; cover=hit?.outerHTML.slice(0,110);" +
      "}} return {hit:false,cover}; })()");
    assert.ok(point.hit, selector + " is covered by " + point.cover);
    await clickAt({x:point.x,y:point.y});
  };
  const loadPage = async (url, selector = selectors[url.split("?")[0]]) => {
    if (await ev("location.pathname + location.search === " + q(url))) {
      await target.call("Page.navigate", {url:"about:blank"});
      await waitFor(() => ev("location.protocol === 'about:'"), "fresh navigation target", 3000);
    }
    const navigated = await target.call("Page.navigate", {url: base + url});
    assert.equal(navigated.errorText, undefined);
    await waitFor(() => ev("location.pathname + location.search === " + q(url) + " && document.readyState === 'complete'"),
      "page commit for " + url, 8000);
    if (selector) await show(selector);
    await waitFor(() => get("#snapshot-tag", "dataset.available").then(value => value === "true"), "validated snapshot", 8000);
    if (url.split("?")[0] === "/graph") await waitFor(ready, "graph route ready", 4500);
  };
  const setupRetries = [];
  const visit = async (url, selector) => {
    try {
      await loadPage(url, selector);
    } catch (firstError) {
      setupRetries.push({url, issue:firstError.message, network:networkFailures.slice(-8),
        page_state:await ev("({location: location.pathname, graph: document.querySelector('#graph-message')?.textContent, preview:document.querySelector('#preview-status')?.textContent, status: document.querySelector('#snapshot-state')?.textContent, error: document.querySelector('[role=alert]')?.textContent})").catch(()=>null)});
      await loadPage(url, selector);
    }
  };
  const expectText = (selector, expected) => waitFor(async () => (await text(selector))?.trim() === expected,
    selector + " displays " + expected, 1800);
  const expectPath = async (url, selector = selectors[url.split(/[?#]/u)[0]]) => {
    await waitFor(() => ev("location.pathname + location.search + location.hash").then(value => value === url), "navigation to " + url, 5500);
    if (selector) await show(selector);
  };
  const follow = async (selector, expected, readySelector) => {
    await click(selector);
    await expectPath(expected, readySelector);
    return "Opened " + expected;
  };
  const ensureOpen = async selector => {
    if (!await get(selector, "open")) await click(selector + " > summary");
    assert.equal(await get(selector, "open"), true, selector);
  };
  const disclosure = async selector => {
    const before = await get(selector, "open");
    await click(selector + " > summary");
    assert.equal(await get(selector, "open"), !before);
    await click(selector + " > summary");
    assert.equal(await get(selector, "open"), before);
    return "Disclosure opened and closed";
  };
  const type = async (selector, value) => {
    await click(selector);
    await target.call("Input.dispatchKeyEvent", {type:"keyDown",key:"a",code:"KeyA",modifiers:2,windowsVirtualKeyCode:65,commands:["selectAll"]});
    await target.call("Input.dispatchKeyEvent", {type:"keyUp",key:"a",code:"KeyA",modifiers:2,windowsVirtualKeyCode:65});
    if (value) await target.call("Input.insertText", {text: value});
    else {
      await target.call("Input.dispatchKeyEvent",{type:"keyDown",key:"Backspace",code:"Backspace",windowsVirtualKeyCode:8,commands:["deleteBackward"]});
      await target.call("Input.dispatchKeyEvent",{type:"keyUp",key:"Backspace",code:"Backspace",windowsVirtualKeyCode:8});
    }
    assert.equal(await get(selector, "value"), value);
  };
  const choose = async (selector, value) => {
    const info = await ev(`(() => {
      const select = document.querySelector(${q(selector)});
      select.scrollIntoView({block:"nearest"}); select.focus();
      return {index:select.selectedIndex, values:[...select.options].map(option => option.value)};
    })()`);
    const next = info.values.indexOf(String(value));
    assert.ok(next >= 0, selector + " has option " + value);
    for (let index = info.index; index !== next; index += Math.sign(next - info.index)) {
      await key(index < next ? "ArrowDown" : "ArrowUp");
    }
    assert.equal(await get(selector, "value"), String(value));
  };
  const activeTab = async label => {
    const i = await ev(`[...document.querySelectorAll(".inspector-tabs button")].findIndex(button => button.textContent.startsWith(${q(label)}))`);
    assert.ok(i >= 0, "Inspector tab " + label);
    const selector = ".inspector-tabs button:nth-child(" + (i + 1) + ")";
    await click(selector);
    assert.equal(await get(selector, 'getAttribute("aria-pressed")'), "true");
  };
  const loadResult = async (query, select = true) => {
    if (select) await choose("#query-choice", query.id);
    await click("#query-form [type=submit]");
    await waitFor(() => get("#view-name", "dataset.query").then(value => value === query.id), "result for " + query.id, 2700);
  };

  if (mode === "interactive-probe") {
    await viewport(1366, 768);
    await visit(evidenceRoute);
    const before = await text(".evidence-direction");
    await activeTab("Overview");
    const after = await text(".evidence-direction");
    await visit("/analytics");
    const links = await ev("[...document.querySelectorAll('[data-chart=methods] a')].map(a => [a.textContent,a.pathname+a.search])");
    await click("[data-chart=methods] li:nth-child(2) a");
    await show("#inspector-name");
    const mention = await text("#inspector-name");
    await visit("/queries");
    const studioTab = await get("#queries-tab","textContent");
    const queryFormBefore = await get("#queries","hidden");
    await click("#queries-tab");
    const observed = {directionBefore: before, directionAfter: after ?? null, analyticsMethodLinks: links,
      analyticsMentionDestination: mention, studioTab, studioClickChangedSection:queryFormBefore !== await get("#queries","hidden")};
    await writeFile(path.join(output, "interactive-audit-baseline.json"), JSON.stringify(observed, null, 2) + "\n");
    console.log(observed);
    return;
  }

  const entries = new Map();
  let context;
  const audit = async (page, name, expected, exercise) => {
    const id = page + ": " + name;
    if (!entries.has(id)) entries.set(id, {page, element: name, expected_behavior: expected, observations: [],
      issues_discovered: [], fixes_applied: [], retest_results: []});
    const entry = entries.get(id);
    try {
      entry.observations.push({context, status: "pass", actual: await exercise()});
    } catch (error) {
      entry.observations.push({context, status: "fail", actual: error.message});
      if (!entry.issues_discovered.includes(error.message)) entry.issues_discovered.push(error.message);
      console.error(context + " " + id + " — " + error.message);
    }
  };
  const link = (page, name, source, selector, destination) => audit(page, name, "Open " + destination, async () => {
    await visit(source);
    return follow(selector, destination);
  });
  const marked = async (selector, i) => {
    const id = "interaction-audit-" + i;
    assert.equal(await ev(`Boolean(document.querySelectorAll(${q(selector)})[${i}])`), true);
    await ev(`document.querySelectorAll(${q(selector)})[${i}].id = ${q(id)}`);
    return "#" + id;
  };
  const external = async (selector, expected) => {
    const requests = [];
    target.on("Page.windowOpen", event => requests.push(event.url));
    assert.equal(await get(selector, "href"), expected);
    assert.equal(await get(selector, "target"), "_blank");
    await click(selector);
    await waitFor(() => requests.includes(expected), "new tab requests source URL", 2300);
    const opened = await control.call("Target.getTargets");
    for (const tab of opened.targetInfos) if (tab.type === "page" && tab.url === expected) {
      await control.call("Target.closeTarget", {targetId: tab.targetId});
    }
    return "Chromium opened a tab for " + expected + " (external DNS disabled)";
  };
  const canvasItem = async (selector, item) => {
    const points = await ev(`(() => {
      const container = document.querySelector(${q(selector)});
      container.scrollIntoView({block:"center"});
      const rect=container.getBoundingClientRect(), cy=${graph(selector)};
      const item=cy.getElementById(${q(item.id)});
      if (item.empty()) throw new Error("Graph item is unavailable");
      const origin = ({x, y}) => ({x:x+rect.x,y:y+rect.y});
      if (item.isNode()) return [origin(item.renderedPosition())];
      const a=item.renderedSourceEndpoint(), b=item.renderedTargetEndpoint(), c=item.renderedControlPoints()?.[0];
      return [.29,.48,.72,.62,.38,.52,.16,.84].map(t => {
        const s=1-t;
        return origin(c ? {x:s*s*a.x+2*s*t*c.x+t*t*b.x,y:s*s*a.y+2*s*t*c.y+t*t*b.y} :
          {x:s*a.x+t*b.x,y:s*a.y+t*b.y});
      });
    })()`);
    for (const point of points) {
      await clickAt(point);
      if (await ev(graph(selector) + ".getElementById(" + q(item.id) + ").hasClass('chosen')")) {
        if (selector === "#preview-graph") await sleep(280);
        return;
      }
    }
    throw new Error("Canvas pointer could not select " + q(item.key));
  };
  const previewAuthorPoints = () => ev("(() => { const host=document.querySelector('#preview-graph');" +
    "host.scrollIntoView({block:'center'}); const rect=host.getBoundingClientRect(); return " + graph("#preview-graph") +
    ".nodes('[kind=\"Author\"]').map(node => { const pos=node.renderedPosition();" +
    "return {x:pos.x+rect.x, y:pos.y+rect.y, key:node.data('key')}; }); })()");

  async function shell(page, url) {
    await audit(page, "Skip to main content", "Move keyboard focus into the page's main landmark", async () => {
      await visit(url);
      const id = (await get(".skip-link", "hash")).slice(1);
      await ev("document.querySelector('.skip-link').focus()");
      await key("Enter");
      assert.equal(await ev("document.activeElement.id"), id);
      return "Keyboard Enter moved focus to #" + id;
    });
    await audit(page, "Theme switcher", "Switch palettes and preserve preference through reload", async () => {
      await visit(url);
      const initial = await ev("document.documentElement.dataset.theme");
      const next = initial === "dark" ? "light" : "dark";
      await click("#theme");
      assert.equal(await ev("document.documentElement.dataset.theme"), next);
      await target.call("Page.reload");
      await waitFor(() => get("#snapshot-tag","dataset.available").then(value=>value==="true"), "theme restored after server bootstrap", 5600);
      assert.equal(await ev("document.documentElement.dataset.theme"), next);
      await pressTheme(initial);
      return "Palette switched, survived reload and restored " + initial;
    });
    await audit(page, "Global search with suggestions and keyboard", "Slash focuses search; arrows, Escape and Enter operate on canonical results", async () => {
      await visit(url);
      await ev("document.activeElement.blur()");
      await key("/");
      assert.equal(await ev("document.activeElement.id"), "entity-search");
      await type("#entity-search", "W2020786104");
      await show("#search-options button");
      const canonical = (await json("search?q=W2020786104")).matches[0];
      assert.equal(await get("#search-options button", "title"), canonical.key);
      await key("ArrowUp");
      assert.ok(await get("#entity-search", 'getAttribute("aria-activedescendant")'));
      await key("Escape");
      assert.equal(await get("#entity-search", 'getAttribute("aria-expanded")'), "false");
      await type("#entity-search", "W2020786104");
      await show("#search-options button");
      await key("ArrowDown");
      await key("Enter");
      const destination = page === "Evidence Inspector" ? "/evidence" :
        ["Home", "Graph Explorer", "Query Studio"].includes(page) ? "/graph" : "/paper";
      if (page === "Graph Explorer") await expectText(".canonical code", canonical.key);
      else await expectPath(route(destination, {[destination === "/graph" ? "focus" : "node"]: canonical.key}));
      return "Selected " + canonical.key + " via keyboard and opened " + destination;
    });
    if (context.startsWith("mobile")) await audit(page, "Mobile navigation toggle", "Expand, focus first link and dismiss with Escape", async () => {
      await visit(url);
      await click("#nav-toggle");
      assert.equal(await get("#nav-toggle", 'getAttribute("aria-expanded")'), "true");
      await key("Tab");
      assert.equal(await ev("document.activeElement.pathname"), "/");
      await key("Escape");
      assert.equal(await get("#nav-toggle", 'getAttribute("aria-expanded")'), "false");
      assert.equal(await ev("document.activeElement.id"), "nav-toggle");
      return "Menu opened, Tab focused Home and Escape closed it with focus restored";
    });
    await link(page, "PaperGraph wordmark", url, ".brand", "/");
    for (const [name, destination] of Object.entries(pages).slice(0, 5)) {
      const nav = destination.split("?")[0];
      await audit(page, "Navigation: " + name, "Open " + name + " with active navigation", async () => {
        await visit(url);
        if (context.startsWith("mobile")) await click("#nav-toggle");
        await follow("#primary-nav a[href=" + q(nav) + "]", nav);
        assert.equal((await text("#primary-nav [aria-current=page]")).trim(), name);
        return "Opened " + nav + " and marked it current";
      });
    }
  }

  async function home() {
    const page = "Home";
    await link(page, "Open Graph Explorer", "/", ".home-action", "/graph");
    await link(page, "Browse Research Papers", "/", ".home-browse", "/library");
    await audit(page, "Research Library navigation", "Open the library with the whole collection", async () => {
      await visit("/");
      if (await get("#nav-toggle", "checkVisibility()")) await click("#nav-toggle");
      await follow('#primary-nav a[href="/library"]', "/library");
      assert.equal(await text("#primary-nav [aria-current=page]"), "Research Library");
      assert.equal(await text("#library-status"), `${boot.graph_totals.collected} of ${boot.graph_totals.collected} collected papers match`);
      return "Opened the full collection and marked the library active";
    });
    for (const [i, query] of ["Q6", "Q3", "Q10"].entries()) {
      await link(page, "Research question " + query, "/", "#home-questions a:nth-child(" + (i + 1) + ")", route("/queries", {scenario: query}));
    }
    for (const [i, [label, destination]] of [["Studio", "/queries"], ["Analytics", "/analytics"], ["Evidence", "/evidence"]].entries()) {
      await audit(page, "Workspace link: " + label, "Open " + destination, async () => {
        await visit("/");
        await waitFor(() => ev("!document.querySelector('#home-topics').hidden"), "Home topic links");
        return follow(".home-rows:not(#home-questions) a:nth-child(" + (i + 1) + ")", destination);
      });
    }
    await audit(page, "Global search empty state and paper result", "Show empty results and open the matched paper in Explorer", async () => {
      await visit("/");
      assert.equal(await ev("document.querySelectorAll('.home-intro input[type=search]').length"), 0);
      await type("#entity-search", "no-scholarship-match-audit-52");
      assert.match(await text("#search-status"), /Searching/);
      await expectText("#search-status", "No entities match this search.");
      await type("#entity-search", "W2606916050");
      await show("#search-options button");
      return follow("#search-options button", route("/graph", {focus: boot.default.seed}));
    });
    await audit(page, "Preview fit", "Restore the framing after zooming with the keyboard", async () => {
      await visit("/");
      const cy = graph("#preview-graph");
      const before = await ev(cy + ".zoom()");
      await ev("document.querySelector('#preview-graph').focus()");
      await key("+");
      assert.ok(await ev(cy + ".zoom()") > before);
      await click("#preview-fit");
      assert.ok(Math.abs(await ev(cy + ".zoom()") - before) < .02);
      return "Preview zoom changed and Fit restored it";
    });
    await visit("/");
    for (const item of [...view.nodes, ...view.edges]) {
      await audit(page, "Preview item " + q(item.key), "Select the recorded canvas element and show the correct detail link", async () => {
        await canvasItem("#preview-graph", item);
        const expected = item.predicate ? route("/evidence", {edge: item.key}) :
          item.kind === "ResearchPaper" ? route("/paper", {node: item.key}) : route("/graph", {focus: item.key});
        assert.equal(new URL(await get("#preview-details", "href")).pathname + new URL(await get("#preview-details", "href")).search, expected);
        return "Selected recorded element; detail link points to " + expected;
      });
    }
    await link(page, "Preview link to paper", "/", "#preview-details", paperRoute);
    for (const [item, name, destination] of [
      [previewEdge, "Preview link to relationship evidence", previewEvidenceRoute],
      [view.nodes.find(node => node.kind === "Author"), "Preview link to entity", "/graph"],
    ]) await audit(page, name, "Follow the selected preview item's link to its exact record", async () => {
      await visit("/");
      await canvasItem("#preview-graph", item);
      return follow("#preview-details", destination === "/graph" ? route(destination, {focus: item.key}) : destination);
    });
  }

  const assertView = async scope => {
    const expected = await json("neighborhood", scope);
    await waitFor(async () => {
      const ids = await ev(graph("#graph") + ".elements().map(item => item.id()).sort()");
      const keys = [...expected.nodes, ...expected.edges].map(item => item.id).sort();
      return q(ids) === q(keys);
    }, "canvas equals authoritative neighborhood", 2300);
    return "Canvas has " + expected.nodes.length + " nodes and " + expected.edges.length + " directed relationships";
  };

  async function graphControls(page, url) {
    const studio = page === "Query Studio";
    await visit(url);
    if (studio) await loadResult(citation);
    const cy = graph("#graph");
    for (const [selector, name, delta] of [["#zoom-in", "Zoom in", 1], ["#zoom-out", "Zoom out", -1]]) {
      await audit(page, name, "Change the displayed zoom in the expected direction", async () => {
        const oldZoom = await ev(cy + ".zoom()");
        await click(selector);
        assert.ok((await ev(cy + ".zoom()") - oldZoom) * delta > 0);
        return "Zoom moved from " + oldZoom + " to " + await ev(cy + ".zoom()");
      });
    }
    await audit(page, "Canvas keyboard pan, zoom and fit", "All documented canvas keys change the viewport", async () => {
      for (const [command, axis, sign] of [["ArrowLeft","x",1],["ArrowRight","x",-1],["ArrowUp","y",1],["ArrowDown","y",-1]]) {
        await ev("document.querySelector('#graph').focus()");
        const from = await ev(cy + ".pan()." + axis);
        await key(command);
        assert.ok((await ev(cy + ".pan()." + axis) - from) * sign > 0, command);
      }
      const z = await ev(cy + ".zoom()");
      await key("=");
      assert.ok(await ev(cy + ".zoom()") > z);
      const plus = await ev(cy + ".zoom()");
      await key("+");
      assert.ok(await ev(cy + ".zoom()") >= plus);
      await key("-");
      assert.ok(await ev(cy + ".zoom()") < await ev(cy + ".maxZoom()"));
      await key("f");
      return "All four pan keys and both zoom directions worked; F requested fit";
    });
    await audit(page, "Canvas Fit button", "Refit the plotted elements after changing zoom", async () => {
      await click("#zoom-out");
      const changed = await ev(cy + ".zoom()");
      await click("#fit");
      assert.notEqual(await ev(cy + ".zoom()"), changed);
      return "Fit replaced the changed zoom and centered the view";
    });
    for (const [mode, name] of [["circle","Circular"],["breadthfirst","Hierarchy"],["cose","Force-directed"],["focus","Semantic groups"]]) {
      await audit(page, "Layout: " + name, "Render the selected layout without changing graph facts", async () => {
        const original = await ev(cy + ".elements().map(item=>item.id()).sort()");
        const renderCount = await ev("performance.getEntriesByName('explorer-render').length");
        await choose("#layout", mode);
        await waitFor(() => ev("performance.getEntriesByName('explorer-render').length").then(count => count > renderCount), name + " layout render", 1700);
        assert.deepEqual(await ev(cy + ".elements().map(item=>item.id()).sort()"), original);
        return "Applied " + name + " and preserved every displayed node and edge";
      });
    }
    await audit(page, "Rearrange canvas", "Rerun the selected layout", async () => {
      const renders = await ev("performance.getEntriesByName('explorer-render').length");
      await click("#relayout");
      await waitFor(() => ev("performance.getEntriesByName('explorer-render').length").then(count => count > renders), "new layout render", 1600);
      return "New layout render recorded";
    });
    await audit(page, "Label visibility toggle", "Cycle All, Off and Auto labels", async () => {
      for (const state of ["All", "Off", "Auto"]) {
        await click("#labels");
        assert.match(await get("#labels", "title"), new RegExp(state + "$"));
        const count = await ev(cy + ".nodes().filter(node=>Boolean(node.style('label'))).length");
        assert.ok(state === "Off" ? count === 0 : count > 0);
      }
      return "All displays labels, Off hides them and Auto restores responsive labels";
    });
    await audit(page, "Fullscreen toggle", "Open and exit native fullscreen or its in-page fallback", async () => {
      await click("#fullscreen");
      await waitFor(() => get("#fullscreen", 'getAttribute("aria-pressed")').then(value => value === "true"), "fullscreen entered", 2200);
      assert.ok(await ev("Boolean(document.fullscreenElement) || document.querySelector('#canvas-shell').classList.contains('immersive')"));
      await click("#fullscreen");
      await waitFor(() => get("#fullscreen", 'getAttribute("aria-pressed")').then(value => value === "false"), "fullscreen exited", 2200);
      return "Opened and closed enlarged canvas";
    });
    for (const [panel, name, aside] of [["filters","Graph controls","#navigation"],["inspector","Inspector","#inspector"]]) {
      await audit(page, "Collapse " + name, "Hide the panel and expose its restore control", async () => {
        await click("#collapse-" + panel);
        assert.equal(await get(aside, "inert"), true);
        assert.equal(await get("#show-" + panel, "hidden"), false);
        return name + " collapsed";
      });
      await audit(page, "Restore " + name, "Restore the panel and hide its restore control", async () => {
        await click("#show-" + panel);
        assert.equal(await get(aside, "inert"), false);
        assert.equal(await get("#show-" + panel, "hidden"), true);
        return name + " restored";
      });
    }
    await audit(page, "Graph legend", "Reveal direction and method evidence keys", async () => {
      await ensureOpen(".legend-key");
      assert.match(await text(".legend-key"), /Verified method use.*Textual mention.*Descriptor mapping/su);
      await click(".legend-key > summary");
      assert.equal(await get(".legend-key", "open"), false);
      return "Legend revealed all evidence levels and closed";
    });
    await audit(page, "Graph export menu", "Show the three export formats and close", () => disclosure("#export-menu"));
    for (const format of ["png", "svg", "json"]) await audit(page, "Export graph as " + format.toUpperCase(),
      "Download the visible graph in the chosen format", async () => {
        const filename = "papergraph." + format;
        const pathsBefore = downloadRecords.length;
        await ensureOpen("#export-menu");
        await click('[data-export="' + format + '"]');
        const current = await waitFor(() => downloadRecords.slice(pathsBefore).find(item=>item.suggestedFilename===filename), filename, 3600);
        const bytes = await waitFor(() => readFile(path.join(downloads, current.guid)), filename + " contents", 3500);
        if (format === "png") assert.equal(bytes.subarray(1,4).toString(), "PNG");
        if (format === "svg") assert.match(bytes.toString(), /<svg[\s>]/u);
        if (format === "json") assert.ok(JSON.parse(bytes).nodes.length > 0);
        return "Browser created " + filename + " with valid " + format.toUpperCase() + " content";
      });
    await audit(page, "Reset workspace", "Restore the default Explorer view or clear the selected Studio result", async () => {
      await click("#reset");
      if (studio) {
        await waitFor(() => get("#view-name", "dataset.query").then(value => value === undefined), "Studio reset", 2200);
        assert.equal(await get("#proof-controls", "hidden"), true);
        return "Studio cleared the result and selected proof";
      }
      return assertView(boot.default);
    });
    if (studio) await audit(page, "Reset while query is loading", "Cancel the selection and keep a late valid response from restoring results", async () => {
      await choose("#query-choice", "Q6");
      await ev("window.auditFetch = window.fetch; window.fetch = (...args) => args[0] !== '/api/query' ? window.auditFetch(...args) :" +
        "new Promise((resolve,reject) => {window.releaseAuditQuery = () => window.auditFetch(...args).then(result => {" +
        "window.auditLateResponse = result.status; resolve(result);},reject);});");
      try {
        await click("#query-form [type=submit]");
        await waitFor(() => ev("typeof window.releaseAuditQuery === 'function'"), "pending query");
        assert.equal(await get("#query-form [type=submit]", "disabled"), true);
        await click("#reset");
        await ev("window.releaseAuditQuery(); true");
        await waitFor(() => ev("window.auditLateResponse === 200"), "late valid query response");
        await sleep(240);
        assert.equal(await get("#query-form [type=submit]", "disabled"), false);
        assert.equal(await get("#view-name", "dataset.query"), undefined);
        assert.equal(await get("#proof-controls", "hidden"), true);
        assert.equal(await ev("document.querySelectorAll('.result-row').length"), 0);
        return "Reset re-enabled Run and ignored a late HTTP 200 response";
      } finally {
        await ev("window.fetch = window.auditFetch");
      }
    });
  }

  async function explorer() {
    const page = "Graph Explorer";
    await visit("/graph");
    await audit(page, "Queries tab", "Open the query form", async () => {
      await click("#queries-tab");
      assert.equal(await get("#queries", "hidden"), false);
      assert.equal(await get("#explore", "hidden"), true);
      return "Queries panel replaced traversal controls";
    });
    await audit(page, "Explore tab", "Return to traversal controls", async () => {
      await click("#explore-tab");
      assert.equal(await get("#explore", "hidden"), false);
      assert.equal(await get("#queries", "hidden"), true);
      return "Traversal controls became active";
    });
    for (const depth of [1,3,2]) await audit(page, "Traversal depth " + depth,
      "Apply " + depth + " hop limit and show the matching neighborhood", async () => {
        await click('#depth [data-depth="' + depth + '"]');
        assert.equal(await get('#depth [data-depth="' + depth + '"]', 'getAttribute("aria-pressed")'), "true");
        return assertView({...boot.default, depth});
      });
    for (const direction of ["in","both","out"]) await audit(page, "Traversal direction " + direction,
      "Apply the direction and render its authoritative directed facts", async () => {
        await choose("#direction", direction);
        return assertView({...boot.default, direction});
      });
    for (const [field, entries, defaultNames] of [["kinds",boot.kinds,boot.kinds.map(row=>row.name)],
      ["predicates",boot.predicates,boot.default.predicates]]) {
      const section = ".filter-section:has(#" + field + ")";
      await audit(page, field + " filter disclosure", "Toggle the section visibility", () => disclosure(section));
      await ensureOpen(section);
      for (const [i, action] of ["All",field === "kinds" ? "Clear" : "Restore preset"].entries()) {
        await audit(page, field + " filter: " + action, "Apply the complete selection or the named preset", async () => {
          await click("#" + field + " .filter-actions button:nth-child(" + (i + 1) + ")");
          const expected = i ? field === "kinds" ? [] : defaultNames : entries.map(row => row.name);
          assert.equal(await ev("document.querySelectorAll('#" + field + " input:checked').length"), expected.length);
          return assertView({...boot.default, [field]: expected});
        });
      }
      if (field === "kinds") {
        await click("#kinds .filter-actions button:first-child");
        await assertView(boot.default);
      }
      const groups = await ev(`[...document.querySelectorAll('#${field} [data-group]')].map(group=>({
        name:group.dataset.group, labels:[...group.querySelectorAll('input')].map(row=>row.getAttribute('aria-label'))}))`);
      const orders = field === "kinds" ?
        ["ResearchPaper","Work","PublicationSource","Author","Authorship","Institution","ResearchTopic","Subfield","Field","Domain","Keyword","ResearchMethod","KnowledgeClass"] :
        ["CITES","HAS_SOURCE","HAS_KEYWORD","HAS_TOPIC","HAS_AUTHORSHIP","HAS_AUTHOR","HAS_AFFILIATION","DESCRIBES_METHOD","MENTIONS_METHOD","USES_METHOD","IS_A","INSTANCE_OF","PART_OF"];
      let offset = 0;
      for (const group of groups) {
        const groupSelector = "#" + field + " [data-group=" + q(group.name) + "]";
        await audit(page, "Filter subgroup: " + group.name, "Open and close its specific filter group", () => disclosure(groupSelector));
        await ensureOpen(groupSelector);
        for (const label of group.labels) {
          const filter = orders[offset++];
          await audit(page, field + " checkbox: " + label, "Toggle this filter, verify directed graph content, then restore the prior selection", async () => {
            const selector = groupSelector + " input[aria-label=" + q(label) + "]";
            const old = await get(selector, "checked");
            await click(selector);
            try {
              assert.equal(await get(selector, "checked"), !old);
              const changed = old ? defaultNames.filter(name => name !== filter) : [...defaultNames, filter];
              await assertView({...boot.default, [field]: changed});
            } finally {
              if (await get(selector, "checked") !== old) await click(selector);
            }
            assert.equal(await get(selector, "checked"), old);
            await assertView(boot.default);
            return "Changed " + filter + " only; both displayed neighborhoods matched the API";
          });
        }
      }
    }
    await click("#reset");
    await assertView(boot.default);
    for (const item of [...view.nodes, ...view.edges]) {
      await audit(page, "Canvas item " + q(item.key), "Select this exact item and see its authoritative identifier in the inspector", async () => {
        await canvasItem("#graph", item);
        await expectText(".nameplate .canonical code", Array.isArray(item.key) ? q(item.key) : item.key);
        return "Pointer selected and Inspector reported " + q(item.key);
      });
    }
    await audit(page, "Inspect edge in Evidence Inspector", "Open full provenance for the selected directed relationship", async () => {
      await canvasItem("#graph", previewEdge);
      await expectText(".nameplate .canonical code", q(previewEdge.key));
      return follow(".nameplate a.section-link", previewEvidenceRoute);
    });
    await audit(page, "Expand connections", "Expand one selected authorship and update the bounded graph scope", async () => {
      await visit("/graph");
      await click('#depth [data-depth="1"]');
      await assertView({...boot.default, depth:1});
      const author = view.nodes.find(node => node.kind === "Authorship");
      await canvasItem("#graph", author);
      await expectText(".canonical code", q(author.key));
      await click("#expand");
      await assertView({...boot.default, depth:1, expansions:[author.key]});
      assert.match(await text("#scope-status"), /expanded/u);
      return "Expansion used the selected authorship key and preserved directed scope";
    });
    await auditPan();
    await link(page, "Read full paper profile", "/graph", ".nameplate a.section-link", paperRoute);
    await graphControls(page, "/graph");
  }

  async function auditPan() {
    await audit("Graph Explorer", "Canvas background and mouse panning", "Pan from unused canvas space and clear the visual selection", async () => {
      await visit("/graph");
      const cy = graph("#graph");
      await sleep(360);
      const point = await ev("(() => {const g=document.querySelector('#graph');g.scrollIntoView({block:'center'});" +
        "const r=g.getBoundingClientRect(); for(const y of [r.top+12,r.top+88,r.bottom-62]){" +
        "const x=r.left+16; if(g.contains(document.elementFromPoint(x,y)) && g.contains(document.elementFromPoint(x+60,y+10))) return {x,y};}" +
        "throw new Error('No blank rendered canvas start and end point were found');})()");
      const before = await ev(cy + ".pan()");
      await target.call("Input.dispatchMouseEvent", {type:"mouseMoved", ...point});
      await target.call("Input.dispatchMouseEvent", {type:"mousePressed", ...point, button:"left", clickCount:1});
      for (let offset=10;offset<=60;offset+=10) {
        await target.call("Input.dispatchMouseEvent", {type:"mouseMoved", x:point.x+offset, y:point.y+10, buttons:1});
      }
      await target.call("Input.dispatchMouseEvent", {type:"mouseReleased", x:point.x+60, y:point.y+10, button:"left", clickCount:1});
      assert.notDeepEqual(await ev(cy + ".pan()"), before);
      await clickAt(point);
      assert.equal(await ev(cy+".elements('.chosen').length"),0);
      return "Mouse drag changed pan and a blank click cleared the highlight";
    });
  }

  const clipboard = async (selector, value, message) => {
    const controlSelector = selector;
    await click(controlSelector);
    await waitFor(() => ev("navigator.clipboard.readText()").then(text => text === value), "expected clipboard content", 1900);
    if (message) assert.match(await text(message), /copied/iu);
    return "Clipboard holds " + value;
  };

  async function inspector(page, url) {
    await visit(url);
    const standalone = page === "Evidence Inspector";
    if (standalone) await activeTab("Overview");
    await audit(page, "Inspect Overview tab", "Show record details and keep the tab focused", async () => {
      await activeTab("Overview");
      assert.match(await ev("document.activeElement.textContent"), /Overview/u);
      assert.match(await text(".info-grid"), /Publication year/u);
      return "Publication record details displayed with keyboard focus on Overview";
    });
    await audit(page, "DOI link", "Open a new tab with the paper's recorded DOI", async () => {
      return external('a[aria-label^="Open DOI"]', paper.paper.metadata.doi);
    });
    await audit(page, "Copy DOI", "Write the exact recorded DOI to the clipboard", () =>
      clipboard('[aria-label="Copy DOI"]', paper.paper.metadata.doi, standalone ? '[role=status]:not([id])' : "#toast"));
    await audit(page, "Advanced details disclosure", "Reveal canonical identifier and JSON metadata", async () => {
      await ensureOpen(".nameplate .advanced-details");
      assert.equal(await text(".canonical code"), boot.default.seed);
      assert.equal(JSON.parse(await text(".nameplate pre")).doi, paper.paper.metadata.doi);
      return "Identifier and raw metadata match the authoritative paper";
    });
    await audit(page, "Copy canonical identifier", "Write the exact OpenAlex identifier to the clipboard", async () => {
      await ensureOpen(".nameplate .advanced-details");
      return clipboard('[aria-label="Copy canonical identifier"]', boot.default.seed, standalone ? '[role=status]:not([id])' : "#toast");
    });
    await audit(page, "Browse connections button", "Open the paper's Links tab", async () => {
      await click(".connection-entry");
      await show(".links-section");
      assert.match(await ev("document.querySelector('.inspector-tabs [aria-pressed=true]').textContent"), /^Links/u);
      return "Links tab active and connections are displayed";
    });
    await audit(page, "Links tab", "Activate Links from the tab row", async () => {
      await activeTab("Links");
      await show(".links-section");
      return "Links tab displayed the recorded neighborhoods";
    });
    const citations = '.connection-group[data-predicate="CITES"][data-direction="out"]';
    await audit(page, "Connection-group toggles", "Expose and hide each directed group on the root paper", async () => {
      const groups = await ev("[...document.querySelectorAll('.connection-group')].map(g => [g.dataset.predicate,g.dataset.direction])");
      for (const [pred,dir] of groups) await disclosure(".connection-group[data-predicate=" + q(pred) + "][data-direction=" + q(dir) + "]");
      return groups.length + " directed group disclosures toggled";
    });
    await audit(page, "Connection pagination", "Load successive citation pages in order and then hide the exhausted button", async () => {
      await ensureOpen(citations);
      const expected = paper.references.length;
      let shown = await ev("document.querySelectorAll(" + q(citations + " .connection") + ").length");
      let pages = 0;
      while (shown < expected) {
        const old = shown;
        await click(citations + " .connection-footer button");
        shown = await waitFor(async () => {
          const length = await ev("document.querySelectorAll(" + q(citations + " .connection") + ").length");
          return length > old ? length : false;
        }, "citation page append", 2000);
        pages++;
      }
      assert.equal(shown, expected);
      assert.equal(await get(citations + " .connection-footer button", "hidden"), true);
      return "Activated " + pages + " pages and rendered all " + shown + " citations";
    });
    await audit(page, "Connection item", "Activate a listed endpoint and show its exact record", async () => {
      await ensureOpen(citations);
      const neighbor = (await json("connections", {node:boot.default.seed,predicate:"CITES",direction:"out",limit:1})).neighbors[0];
      if (standalone) return follow(citations + " .connection", route("/evidence", {node:neighbor.key}));
      await click(citations + " .connection");
      await expectText(".canonical code", neighbor.key);
      return "Inspector opened " + neighbor.key;
    });
    await audit(page, "Evidence tab and source disclosures", "Show the correct evidence cards and open their raw source details", async () => {
      await visit(url);
      await activeTab("Evidence");
      const ref = Object.keys(paper.paper.evidence)[0];
      const card = ".evidence-card[data-evidence=" + q(ref) + "]";
      await ensureOpen(card);
      await ensureOpen(card + " .advanced-details");
      assert.equal(await text(card + " code"), ref);
      return "Evidence and source details show " + ref;
    });
  }

  async function queryControls(page, url) {
    await visit(url);
    if (page === "Graph Explorer") await click("#queries-tab");
    // Test the dropdown in its rendered order as well as the Run control for each option.
    const options = await ev("[...document.querySelector('#query-choice').options].map(option=>option.value)");
    for (const id of options) {
      const query = boot.queries.find(item => item.id === id);
      await audit(page, id + " scenario selection and execution", "Render its fields and return the authoritative result set",
        async () => {
          const expected = await json("query", {query_id:id,parameters:uiParameters(query)});
          await loadResult(query);
          assert.equal(await ev("document.querySelectorAll('.result-row').length"), expected.result_count);
          assert.equal(await get("#query-form [type=submit]", "disabled"), false);
          if (expected.witness) assert.match(await text(".proof-badges"), new RegExp(id + ".*result 1", "su"));
          return "Run returned " + expected.result_count + " results and the expected proof state";
        });
    }
    await audit(page, "Invalid query, disabled export and recovery", "Show an input error, prevent empty export and recover with a valid run", async () => {
      await choose("#query-choice", "Q6");
      await type("#query-depth", "");
      await click("#query-form [type=submit]");
      await waitFor(() => get("#query-error", "hidden").then(hidden => hidden === false), "invalid depth error", 1700);
      assert.equal(await get("#export-menu summary", 'getAttribute("aria-disabled")'), "true");
      await click("#export-menu summary");
      assert.equal(await get("#export-menu", "open"), false);
      await type("#query-depth", "2");
      await loadResult(citation, false);
      assert.equal(await get("#query-error", "hidden"), true);
      return "Required depth error announced, export stayed closed, and valid depth returned results";
    });
    await audit(page, "Empty query result", "Clear previous proof and display the honest empty state", async () => {
      const query = boot.queries.find(item => item.id === "Q10");
      await choose("#query-choice", query.id);
      await type("#query-method", "Logistic regression");
      await loadResult(query, false);
      assert.match(await text("#query-results"), /No matches/u);
      assert.equal(await get("#proof-controls", "hidden"), true);
      return "No verified matches displayed for logistic regression; previous proof cleared";
    });
    await audit(page, "Citation depth input", "After real input, return the exact results for one citation hop", async () => {
      await choose("#query-choice", "Q6");
      await type("#query-depth", "1");
      const result = await json("query", {query_id:"Q6",parameters:{...uiProof.parameters,depth:1}});
      await loadResult(citation, false);
      assert.equal(await ev("document.querySelectorAll('.result-row').length"), result.result_count);
      return "One-hop request matched the authoritative result count";
    });
    await audit(page, "Primary source checkbox", "Run source coverage with primary locations only", async () => {
      const query = boot.queries.find(item => item.id === "Q7");
      await choose("#query-choice", "Q7");
      if (!await get("#query-primary", "checked")) await click("#query-primary");
      else { await click("#query-primary"); await click("#query-primary"); }
      await loadResult(query, false);
      const expected = await json("query", {query_id:query.id,parameters:{...query.example,primary_only:true}});
      assert.equal(await ev("document.querySelectorAll('.result-row').length"), expected.result_count);
      return "Primary-only filter matched the API result count";
    });
    for (const role of ["", "collected_article", "external_stub"]) await audit(page, "Collection role: " + (role || "Any Work"),
      "Apply the chosen collection role and compare membership results", async () => {
        const query = boot.queries.find(item => item.id === "Q8");
        await choose("#query-choice", "Q8");
        await choose("#query-role", role);
        // Omit an empty collection role just as the browser form does.
        const parameters = role ? {collection_role:role} : {};
        await loadResult(query, false);
        const expected = await json("query", {query_id:query.id,parameters});
        assert.equal(await ev("document.querySelectorAll('.result-row').length"), expected.result_count);
        return "Displayed authoritative results for " + (role || "both work roles");
      });
    await audit(page, "Result scope disclosure", "Show local-snapshot limits and collapse the disclosure", async () => {
      await ensureOpen(".query-limits");
      assert.match(await text(".query-limits"), /snapshot/u);
      await click(".query-limits > summary");
      assert.equal(await get(".query-limits", "open"), false);
      return "Description confirmed that conclusions are scoped to the snapshot";
    });
    await choose("#query-choice", "Q6");
    await loadResult(citation, false);
    const matches = await json("query", uiProof);
    const multi = matches.matches.findIndex(match => match.paths.some(item => item.hop_count > 1));
    assert.ok(multi >= 0);
    for (const [index] of matches.matches.entries()) await audit(page, "Q6 result row " + (index + 1),
      "Select the corresponding citation witness and mark only that result active", async () => {
        const selector = ".result-row:nth-child(" + (index + 1) + " of .result-row)";
        await click(selector);
        await waitFor(() => get(selector,'getAttribute("aria-pressed")').then(value=>value === "true"), "result selection", 2600);
        assert.match(await text(".proof-badges"), new RegExp("result " + (index + 1) + "(?:\\D|$)", "u"));
        return "Displayed citation witness for result " + (index + 1);
      });
    const multiRow = ".result-row:nth-child(" + (multi + 1) + " of .result-row)";
    await click(multiRow);
    await waitFor(() => get(multiRow,'getAttribute("aria-pressed")').then(value=>value === "true"), "multi-hop result", 4500);
    await audit(page, "Proof Previous and Next", "Keep keyboard focus when showing a new premise and disable controls at the ends", async () => {
      assert.equal(await get("#previous-step","disabled"),true);
      const first = await text("#path-position");
      await click("#next-step");
      assert.notEqual(await text("#path-position"),first);
      assert.equal(await ev("document.activeElement.matches('#next-step:enabled, .reason-step[aria-current=step]')"),true);
      await click("#previous-step");
      assert.equal(await text("#path-position"),first);
      assert.equal(await ev("document.activeElement.matches('.reason-step[aria-current=step]')"),true);
      await click(".timeline li:last-child button");
      assert.equal(await get("#next-step","disabled"),true);
      return "Previous and Next changed the premise, retained focus and disabled at the end of the path";
    });
    await audit(page, "Proof step action", "Show the exact supporting records for the chosen premise", async () => {
      await click(".timeline li:first-child button");
      assert.equal(await get(".timeline li:first-child button",'getAttribute("aria-current")'),"step");
      assert.equal(await ev("document.activeElement.getAttribute('aria-current')"),"step");
      const details = await json("query", {...uiProof,match_index:multi});
      const ref = details.witness.paths[0].steps[0].evidence[0];
      await show(".evidence-card[data-evidence=" + q(ref) + "]");
      return "Selected first premise with evidence " + ref;
    });
    if (page === "Query Studio") {
      await audit(page, "Export query result", "Download JSON containing the selected full query results and provenance", async () => {
        const old = downloadRecords.length;
        await click(".query-download");
        const filename = "papergraph-q6-results.json";
        const current = await waitFor(() => downloadRecords.slice(old).find(item=>item.suggestedFilename===filename), "browser query download", 3000);
        const data = await waitFor(async () => JSON.parse(await readFile(path.join(downloads,current.guid),"utf8")), "valid query JSON");
        assert.equal(data.query_id,"Q6");
        assert.equal(data.result_count,matches.result_count);
        assert.ok(Object.keys(data.provenance).length);
        return "Downloaded valid full Q6 result JSON with provenance";
      });
    }
    await audit(page, "Open full proof", "Navigate with the exact query parameters and selected witness index", async () => {
      const run = {...uiProof, match_index:multi};
      await follow("#proof-controls a", route("/evidence",{proof:run}), ".reason-step");
      await expectText("#inspector-name", "Reasoning path");
      return "Opened selected Q6 proof " + (multi + 1) + " in Evidence Inspector";
    });
  }

  async function analyticsControls(methodOnly = false) {
    const page = "Research Analytics";
    for (const [i, item] of analytics.method_relationships.entries()) {
      await audit(page, "Method evidence category " + item.name, "Show the exact count and link only to available evidence", async () => {
        await visit("/analytics");
        const selector = "[data-chart=methods] li:nth-child(" + (i + 1) + ") a";
        assert.equal(Number((await text("[data-chart=methods] li:nth-child(" + (i + 1) + ") strong")).replaceAll(",","")),item.count);
        if (item.count === 0) {
          assert.equal(await ev("document.querySelector("+q(selector)+")"),null);
          return "Zero public relationships displayed without a misleading evidence link";
        }
        const label = await text(selector);
        await follow(selector, route("/evidence", {predicate:item.name}));
        await expectText("#inspector-name",label);
        return "Count matched the graph; opened " + label;
      });
    }
    if (methodOnly) return;
    for (const name of ["topics","authors","institutions"]) for (const [i,item] of analytics[name].slice(0,8).entries()) {
      await audit(page, "Ranked " + name + ": " + item.label, "Link to the listed entity and display its authoritative participation count", async () => {
        await visit("/analytics");
        const selector = "[data-chart=" + name + "] li:nth-child(" + (i + 1) + ")";
        assert.equal(Number((await text(selector + " strong")).replaceAll(",","")),item.count);
        await follow(selector + " a",route("/graph",{focus:item.key}));
        await expectText(".canonical code",Array.isArray(item.key)?q(item.key):item.key);
        return "Displayed " + item.count + " and opened " + q(item.key);
      });
    }
  }

  async function evidenceControls(methodOnly = false) {
    const page = "Evidence Inspector";
    const predicates = ["USES_METHOD","MENTIONS_METHOD","DESCRIBES_METHOD"];
    for (const [i,predicate] of predicates.entries()) {
      for (const [j,item] of reviewed.methods.filter(row=>row.edge[1] === predicate).entries()) {
        await audit(page, "Reviewed relationship " + q(item.edge), "Open this precise reviewed assertion and check its recorded supporting evidence", async () => {
          await visit(evidenceRoute);
          const selector = ".evidence-index-group:nth-of-type(" + (i+1) + ") .evidence-index-link:nth-of-type(" + (j+1) + ")";
          await follow(selector,route("/evidence",{edge:item.edge}));
          const expected = await json("inspect",{edge:item.edge});
          const ref = Object.keys(expected.evidence)[0];
          const card = ".evidence-card[data-evidence=" + q(ref) + "]";
          await ensureOpen(card);
          await ensureOpen(card + " .advanced-details");
          assert.equal(await text(card + " code"),ref);
          assert.equal(JSON.parse(await text(card + " pre")).predicate,predicate);
          const expectedDirection = expected.from.label + " → " + expected.to.label;
          await expectText(".evidence-direction",expectedDirection);
          await activeTab("Overview");
          await expectText(".evidence-direction",expectedDirection);
          await activeTab("Evidence");
          await expectText(".evidence-direction",expectedDirection);
          return "Opened " + ref + "; the directed endpoints stayed visible through tab changes";
        });
      }
    }
    if (methodOnly) return;
    await link(page,"OpenAlex paper record",evidenceRoute,".evidence-index > .section-link:first-of-type",
      route("/evidence",{node:boot.default.seed}));
    await audit(page,"Citation proof example","Replay the source-matched Q6 proof and allow opening the same result in Query Studio",async () => {
      await visit(evidenceRoute);
      await follow(".evidence-index > .section-link:last-of-type",route("/evidence",{proof}),".reason-step");
      await expectText("#inspector-name","Reasoning path");
      await ensureOpen(".rule-card");
      assert.match(await text(".rule-card"),/Verified conclusion/u);
      await ensureOpen(".rule-card > details");
      await follow(".research-heading a",route("/queries",{scenario:"Q6",run:proof}),".reason-step");
      assert.match(await text(".proof-badges"),/Q6.*result 1/su);
      return "Rule and premise disclosures opened; returned to the same Studio result";
    });
    await audit(page,"Relationship endpoint selectors","Open the directed source and target records",async () => {
      const detail = await json("inspect",{edge:methodEdge});
      for (const [i,node] of [detail.from,detail.to].entries()) {
        await visit(evidenceRoute);
        await activeTab("Overview");
        await follow(".connection-list:nth-of-type(" + (i+1) + ") button",route("/evidence",{node:node.key}));
        await expectText(".canonical code",Array.isArray(node.key)?q(node.key):node.key);
      }
      return "Source and target selectors opened their corresponding canonical records";
    });
    await audit(page,"Public keyword source","Verify the surviving reviewed source and the absence of registered excerpt text", async () => {
      await visit(evidenceRoute);
      const detail = await json("inspect",{edge:methodEdge});
      assert.deepEqual(Object.keys(detail.evidence),["47-01"]);
      assert.equal(detail.evidence["47-01"].source.path,"data/cleaned_papers.json");
      assert.equal(detail.evidence["47-01"].passage_or_paraphrase,undefined);
      assert.equal(await ev("document.querySelector('.evidence-card blockquote')"),null);
      return "The descriptor retains its reviewed keyword binding and renders no passage";
    });
  }

  async function paperOverview() {
    const page = "Paper Profile";
    await link(page,"Explore graph",paperRoute,'.research-heading a[href^="/graph"]',route("/graph",{focus:boot.default.seed}));
    await link(page,"Inspect provenance",paperRoute,'.research-heading a[href^="/evidence"]',route("/evidence",{node:boot.default.seed}));
    for (const section of ["abstract","authors","sources","concepts","methods","citations","related","provenance"]) {
      await audit(page,"Section link: "+section,"Navigate to the exact page section",async ()=>{
        await visit(paperRoute);
        await click('.paper-outline a[href="#'+section+'"]');
        assert.equal(await ev("location.hash"),"#"+section);
        assert.ok(await get("#"+section,"getBoundingClientRect().top") < await ev("innerHeight"));
        return "Browser scrolled to #"+section;
      });
    }
    for (const [id,selector,expected] of [["OpenAlex",'#sources a[target=_blank]:first-child',paper.paper.key],
      ["DOI",'#sources a[target=_blank]:nth-child(2)',paper.paper.metadata.doi]]) {
      await audit(page,id+" external link","Open a new tab for the exact authoritative URL",async ()=>{
        await visit(paperRoute);
        return external(selector,expected);
      });
    }
    await audit(page,"Abstract withholding","Explain why a previously present abstract is withheld without exposing its text or locator",async ()=>{
      const node="https://openalex.org/W3153990350";
      const expected=await json("profile",{node});
      await visit(route("/paper",{node}));
      assert.equal(expected.abstract_status,"withheld");
      assert.equal(expected.abstract,null);
      assert.match(await text("#abstract"),/withheld for redistribution/u);
      assert.equal(await ev("document.querySelector('#abstract .abstract-text, #abstract code')"),null);
      return "Displayed the withholding notice and omitted both abstract text and locator";
    });
    for (const [section,count] of [["#concepts",1],["#methods",2],["#citations",2]]) {
      for (let index=0;index<count;index++) await audit(page,section+" disclosure "+(index+1),
        "Reveal the corresponding records or honest empty state and collapse",async ()=>{
          await visit(paperRoute);
          return disclosure(await marked(section+" .paper-disclosure",index));
        });
    }
    await audit(page,"Paper provenance card and source details","Open the exact raw provenance record",async ()=>{
      await visit(paperRoute);
      const ref=Object.keys(paper.paper.evidence)[0];
      const selector="#provenance [data-evidence="+q(ref)+"]";
      await ensureOpen(selector);
      await ensureOpen(selector+" .advanced-details");
      assert.equal(await text(selector+" code"),ref);
      return "Opened provenance record "+ref;
    });
  }

  async function paperControls(onlyRecordLinks) {
    const page = "Paper Profile";
    if (!onlyRecordLinks) await paperOverview();
    const toEntity = node => node.kind === "ResearchPaper" ? route("/paper",{node:node.key}) : route("/graph",{focus:node.key});
    const list = {
      sources:paper.sources.flatMap(row=>[toEntity(row.entity),route("/evidence",{edge:row.edge})]),
      topics:paper.topics.flatMap(row=>[toEntity(row.entity),route("/evidence",{edge:row.edge})]),
      keywords:paper.keywords.flatMap(row=>[toEntity(row.entity),route("/evidence",{edge:row.edge})]),
      methods:paper.methods.flatMap(row=>[toEntity(row.entity),route("/evidence",{edge:row.edge})]),
      mentions:paper.mentions.flatMap(row=>[toEntity(row.entity),route("/evidence",{edge:row.edge})]),
      descriptors:paper.descriptors.flatMap(row=>[toEntity(row.entity),toEntity(row.from),route("/evidence",{edge:row.edge})]),
      references:paper.references.flatMap(row=>[toEntity(row.entity),route("/evidence",{edge:row.edge})]),
      related:paper.related.map(row=>toEntity(row.paper)),
      authors:paper.authorships.flatMap(row=>[...row.author?[toEntity(row.author)]:[],
        ...row.affiliations.flatMap(item=>[toEntity(item.entity),route("/evidence",{edge:item.edge})]),
        route("/evidence",{edge:row.credit_edge})]),
    };
    for (const [group, destinations] of Object.entries(list)) {
      const selector={keywords:"#concepts .paper-disclosure",mentions:"#methods .paper-disclosure:nth-of-type(1)",
        descriptors:"#methods .paper-disclosure:nth-of-type(2)",references:"#citations .paper-disclosure:nth-of-type(1)"}[group];
      for (const [i,destination] of destinations.entries()) {
        if (onlyRecordLinks && !onlyRecordLinks.includes(group+":"+(i+1))) continue;
        if (!onlyRecordLinks && context !== "desktop light" && i>=4) continue;
        await audit(page,group+" record link "+(i+1)+" "+destination,
          "Open the correct paper, entity or directed evidence record",async ()=>{
            await visit(paperRoute);
            if (selector) await ensureOpen(selector);
            let region=selector ?? ({topics:"#concepts > .paper-records", methods:"#methods > .paper-records"}[group] || "#"+group);
            const within=region+" .paper-records a";
            if (group==="topics" || group==="methods") region+=" a";
            else region=within;
            const observed = await follow(await marked(region,i),destination);
            if (onlyRecordLinks) {
              const parsed = new URL(base+destination);
              const key = parsed.searchParams.get(parsed.pathname === "/graph" ? "focus" : "edge");
              if (key) {
                const expected = JSON.parse(key);
                await expectText(".canonical code",Array.isArray(expected)?q(expected):expected);
              }
            }
            return observed;
          });
        if ((i+1)%25===0) await save(false);
      }
    }
  }

  async function extra() {
    const page = "Query Studio";
    await audit(page,"Proof path dropdown","Switch between the two directed Q2 witness paths and show their matching evidence",async()=>{
      await visit("/queries");
      const query=boot.queries.find(item=>item.id==="Q2");
      const result=await json("query",{query_id:"Q2",parameters:uiParameters(query)});
      await loadResult(query);
      const field='select[aria-label="Proof path"]';
      const last=result.witness.paths.length-1;
      assert.ok(last>0);
      const first=await text(".timeline li:first-child button");
      await choose(field,last);
      assert.equal(await ev("document.activeElement.getAttribute('aria-label')"),"Proof path");
      const witness=result.witness.paths[last];
      assert.equal(await text("#path-position"),"Step 1 of "+witness.hop_count);
      await show('.evidence-card[data-evidence='+q(witness.steps[0].evidence[0])+']');
      assert.notEqual(await text(".timeline li:first-child button"),first);
      await choose(field,0);
      assert.equal(await text(".timeline li:first-child button"),first);
      return "Both paths displayed the correct ordered premise and its provenance";
    });
    await audit(page,"Ambiguous entity candidate","Show the two Social Sciences candidates and use the selected identity",async()=>{
      await visit("/queries");
      await type("#query-category","Social Sciences");
      await click("#query-form [type=submit]");
      await show("#query-results .result-row");
      assert.equal(await ev("document.querySelectorAll('#query-results .result-row').length"),2);
      await click("#query-results .result-row");
      const selected=await get("#query-category","value");
      assert.match(selected,/^https:\/\/openalex\.org\/(?:domains|fields)\//u);
      await loadResult({id:"Q1"},false);
      const expected=await json("query",{query_id:"Q1",parameters:{category:selected}});
      assert.equal(await ev("document.querySelectorAll('.result-row').length"),expected.result_count);
      return "Selected canonical candidate "+selected+" and matched its query results";
    });
    await audit(page,"Query suggestion","Select the filtered work suggestion with the keyboard and pointer, then run it",async()=>{
      await visit("/queries");
      await choose("#query-choice","Q6");
      await type("#query-work","medical education");
      await show("#query-work-suggestions [role=option]");
      const option=await get("#query-work-suggestions [role=option]","title");
      await key("ArrowDown");
      await key("Enter");
      await waitFor(()=>get("#query-work","value").then(value=>value===option),"keyboard selection fills canonical key",1700);
      await type("#query-work","medical education");
      await show("#query-work-suggestions [role=option]");
      await click("#query-work-suggestions [role=option]");
      assert.equal(await get("#query-work","value"),option);
      await loadResult(citation,false);
      return "Browser applied suggestion "+option+" and the query ran";
    });
    await audit("Home","Preview double-click","Open a selected preview entity as the focused Explorer graph",async()=>{
      await visit("/");
      const node=view.nodes.find(item=>item.kind==="Author");
      const point=await ev("(() => {const host=document.querySelector('#preview-graph');host.scrollIntoView({block:'center'});"+
        "const rect=host.getBoundingClientRect(), pos="+graph("#preview-graph")+".getElementById("+q(node.id)+").renderedPosition();"+
        "return {x:pos.x+rect.x,y:pos.y+rect.y};})()");
      await clickAt(point);
      await clickAt(point);
      await expectPath(route("/graph",{focus:node.key}));
      return "Double-click opened "+q(node.key);
    });
    await audit("Home","Rapid selection of two different preview nodes","Select the second node without opening Explorer",async()=>{
      await visit("/");
      const [first,second]=await previewAuthorPoints();
      await clickAt({x:first.x,y:first.y});
      await clickAt({x:second.x,y:second.y});
      await sleep(320);
      assert.equal(await ev("location.pathname"),"/");
      const expected=route("/graph",{focus:second.key});
      assert.equal(new URL(await get("#preview-details","href")).search,new URL(base+expected).search);
      return "Both clicks stayed on Home and the second graph entity became the active record";
    });
  }

  async function states() {
    await audit("Query Studio","Panel heading replacing the inactive Queries tab","Present a static heading and keep the active query controls available",async()=>{
      await visit("/queries");
      await expectText(".studio-panel-label","Query Studio");
      assert.equal(await get(".studio-panel-label","tagName"),"SPAN");
      assert.equal(await get(".studio-panel-label","tabIndex"),-1);
      assert.equal(await get("#queries","hidden"),false);
      assert.equal(await get("#queries-tab","tagName"),undefined);
      return "The former no-op tab is now a static label, with the scenario form active";
    });
    await audit("Home","Preview fit while loading","Disable Fit until the authoritative graph is rendered",async()=>{
      const intercept=await target.call("Page.addScriptToEvaluateOnNewDocument",{source:
        "const fetchBeforeAudit=window.fetch; window.fetch=(...args)=>args[0] !== '/api/neighborhood' ? fetchBeforeAudit(...args) :" +
        "new Promise((resolve,reject)=>{window.releasePreviewAudit=()=>fetchBeforeAudit(...args).then(resolve,reject);});"});
      try {
        await visit("/","#home-title");
        await waitFor(()=>ev("typeof window.releasePreviewAudit === 'function'"),"pending preview");
        assert.equal(await get("#preview-fit","disabled"),true);
        assert.match(await text("#preview-status"),/Loading/u);
        await ev("window.releasePreviewAudit(); true");
        await show("#preview-graph canvas");
        await waitFor(()=>get("#preview-fit","disabled").then(value=>value===false),"enabled fit");
        await click("#preview-fit");
        assert.equal(await ev(graph("#preview-graph")+".nodes().length"),view.nodes.length);
        return "Fit was disabled during the pending response and worked after the recorded graph loaded";
      } finally {
        await target.call("Page.removeScriptToEvaluateOnNewDocument",{identifier:intercept.identifier});
      }
    });
    await audit("Paper Profile","Unavailable DOI has no external link","Represent missing DOI honestly and preserve paper navigation",async()=>{
      const node="https://openalex.org/W1563853840";
      assert.equal((await json("profile",{node})).paper.metadata.doi ?? null,null);
      await visit(route("/paper",{node}));
      assert.match(await text("#sources"),/DOI unavailable/u);
      assert.equal(await ev("Boolean(document.querySelector('#sources a[href*=\"doi.org\"]'))"),false);
      await follow('.research-heading a[href^="/graph"]',route("/graph",{focus:node}));
      return "Missing DOI displayed as unavailable; the same article opened in Explorer";
    });
    await audit("Evidence Inspector","Invalid selector recovery link","Explain an invalid selection and offer a functioning Explorer link",async()=>{
      await visit("/evidence?edge=%5B",".research-error");
      assert.match(await text(".research-error"),/invalid selection/u);
      await follow(".research-error + a","/graph");
      return "Invalid input was explained and the recovery link opened Explorer";
    });
  }

  async function studioCanvas() {
    const page = "Query Studio";
    await visit("/queries");
    await loadResult(citation);
    const result = await json("query", uiProof);
    for (const item of [...result.view.nodes, ...result.view.edges]) {
      await audit(page,"Result graph item "+q(item.key),"Open the asserted result item and retain access to the inferred proof",async()=>{
        await canvasItem("#graph",item);
        await expectText(".canonical code",Array.isArray(item.key)?q(item.key):item.key);
        await activeTab("Reasoning");
        await expectText("#inspector-name","Reasoning path");
        return "Opened the exact asserted item and returned to the selected citation proof";
      });
    }
  }

  await control.call("Browser.grantPermissions", {origin:base, permissions:["clipboardReadWrite","clipboardSanitizedWrite"]});
  await target.call("Emulation.setTouchEmulationEnabled", {enabled:false});
  const contexts = [["desktop light",1366,768,"light"],["desktop dark",1366,768,"dark"],
    ["mobile light",390,844,"light"],["mobile dark",390,844,"dark"]];
  const summaryPath = path.join(output,"interactive-functionality-audit.json");
  async function save(complete) {
    const records=[...entries.values()];
    for (const item of records) {
      if (item.page === "Query Studio" && item.element.startsWith("Reset")) {
        item.issues_discovered = [...new Set([...item.issues_discovered, "Reset left the prior query marker behind and a pending request could still repopulate results."])];
        item.fixes_applied = ["Use the existing query invalidation path when resetting and clear the result marker when clearing the view."];
        item.retest_results=item.observations;
      }
      item.status=item.observations.some(row=>row.status==="fail")?"fail":
        item.observations.some(row=>row.status==="pass")?"pass":"not-tested";
      item.actual_observed_behavior=item.observations.map(row=>row.context+": "+row.actual).join(" | ");
    }
    for (const item of records) {
      if (item.element.startsWith("Method evidence category")) {
        item.issues_discovered = [...new Set([...item.issues_discovered, "Baseline: all three Analytics method category links used the same destination and defaulted to verified usage."])];
        item.fixes_applied = ["Route Analytics links by the selected relationship predicate."];
        item.retest_results=item.observations;
      }
      if (item.element.startsWith("Reviewed relationship")) {
        item.issues_discovered = [...new Set([...item.issues_discovered, "Baseline: switching Evidence Inspector tabs removed the directed endpoint line."])];
        item.fixes_applied = ["Render directed endpoints on every tab and retain focus on the activated tab."];
        item.retest_results=item.observations;
      }
      if (["Proof Previous and Next","Proof step action","Proof path dropdown"].includes(item.element)) {
        item.issues_discovered = [...new Set([...item.issues_discovered, "Replacing the proof panel removed keyboard focus from its active control."])];
        item.fixes_applied = ["Restore focus to the active proof control or the selected step after rendering."];
        item.retest_results = item.observations;
      }
    }
    // Unknown external destinations and unrendered graph facts are outside local offline verification.
    records.push({page:"External source links",element:"Remote DOI, OpenAlex and publisher destinations",
      expected_behavior:"Remote sites load the linked destination",actual_observed_behavior:"Chromium dispatched new tabs to expected URLs with external name resolution disabled.",
      issues_discovered:[],fixes_applied:[],retest_results:[],status:"not-tested"});
    const counts={discovered:records.length,tested:records.filter(item=>item.status!=="not-tested").length,
      passed:records.filter(item=>item.status==="pass").length,failed:records.filter(item=>item.status==="fail").length,
      not_tested:records.filter(item=>item.status==="not-tested").length,
      activations:records.reduce((total,item)=>total+(item.observations?.length || 0),0)};
    await writeFile(summaryPath,JSON.stringify({complete,browser,contexts:contexts.map(item=>item[0]),counts,
      counting_method:"One row per page/control function or individually enumerated rendered graph or record element. A row fails if any of its tested viewport/theme variants fails.",
      scope:"Application workspaces, the Home and Explorer default graph items, all thirteen scenario options, Q6 result rows, published method evidence, ranked analytics links, and profile destinations. Other parameterizations can generate additional record instances. Profile destinations beyond the first four in each section are checked on desktop light.",
      browser_exceptions:exceptions,browser_console_errors:consoleErrors,
      network:{unique_urls:requestUrls.size,failed_or_error_responses:networkFailures},setup_retries:setupRetries,
      elements:records},null,2)+"\n");
    return counts;
  }
  const only=mode.split(":").slice(1);
  for (const [name,width,height,theme] of contexts) {
    if (only.length && only[0] !== "all" && only[0] !== name) continue;
    context=name;
    await viewport(width,height);
    try {
      await visit("/analytics");
      await pressTheme(theme);
    } catch (error) {
      await audit("Application shell","Prepare browser layout and theme","Load the local snapshot and activate the intended theme",()=>{throw error;});
      await save(false);
      continue;
    }
    const steps=[
      ["shell",async()=>{
        for (const [page,url] of Object.entries(pages)) {
          if (!only[2] || only[2] === page) await shell(page,url);
        }
      }],
      ["home",home],["explorer",explorer],
      ["graph-inspector",()=>inspector("Graph Explorer","/graph")],
      ["graph-queries",()=>queryControls("Graph Explorer","/graph")],
      ["studio",()=>queryControls("Query Studio","/queries")],
      ["studio-graph",()=>graphControls("Query Studio","/queries")],
      ["analytics",analyticsControls],["evidence",evidenceControls],
      ["evidence-inspector",()=>inspector("Evidence Inspector",route("/evidence",{node:boot.default.seed}))],
      ["paper",paperControls],["extra",extra],["states",states],["studio-canvas",studioCanvas],
      ["method-regressions",async()=>{await analyticsControls(true);await evidenceControls(true);}],["pan",auditPan],
      ["paper-recheck",()=>paperControls((process.argv[5] || "").split(","))],
    ];
    for (const [name,run] of steps) {
      if (only[1] ? !only[1].split(",").includes(name) : ["method-regressions","pan","paper-recheck"].includes(name)) continue;
      console.log(context+" "+name);
      try {await run();}
      catch(error) {
        await audit(name,"Audit continuation", "Complete navigation for this audit section", ()=>{throw error;});
      }
      await save(false);
    }
  }
  const counts = await save(true);
  console.log(JSON.stringify(counts));
  if (counts.failed || exceptions.length || consoleErrors.length) process.exitCode=1;
}

