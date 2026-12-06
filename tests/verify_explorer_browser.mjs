// Run against the local Explorer with Node 22+ and Chrome or Chromium.
import assert from "node:assert/strict";
import {spawn} from "node:child_process";
import {mkdtemp, mkdir, readFile, realpath, rm, writeFile} from "node:fs/promises";
import {tmpdir} from "node:os";
import path from "node:path";
import {setTimeout as sleep} from "node:timers/promises";

const base = process.argv[2] || "http://127.0.0.1:8765";
const output = path.resolve(process.argv[3] || "outputs/step51");
const auditMode = process.argv[4]?.startsWith("interactive");
const libraryMode = process.argv[4] === "library";
const chrome = process.env.PAPERGRAPH_CHROME || "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const temporary = await mkdtemp(path.join(tmpdir(), "papergraph-browser-"));
const downloads = path.join(temporary, "downloads"), profile = path.join(temporary, "profile");
await mkdir(downloads);
await mkdir(output, {recursive: true});
const browser = spawn(chrome, ["--headless=new", "--disable-gpu", "--disable-background-networking",
  "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost",
  "--no-first-run", "--no-default-browser-check", "--remote-debugging-port=0", "--user-data-dir=" + profile,
  "about:blank"], {windowsHide: true, stdio: ["ignore", "ignore", "pipe"]});
let launchError;
let browserLog = "";
browser.stderr.on("data", data => { browserLog = (browserLog + data.toString()).slice(-6000); });
browser.on("error", error => { launchError = error; });

async function waitFor(operation, label, duration = 10000) {
  const until = Date.now() + duration;
  let lastError;
  while (Date.now() < until) {
    if (launchError) throw launchError;
    try {
      const value = await operation();
      if (value) return value;
    } catch (error) { lastError = error; }
    await sleep(70);
  }
  throw new Error(`Timed out waiting for ${label}: ${lastError?.message || "condition was false"}`);
}

async function channel(url) {
  const socket = new WebSocket(url);
  await new Promise((resolve, reject) => {
    socket.addEventListener("open", resolve, {once: true});
    socket.addEventListener("error", reject, {once: true});
  });
  let id = 0;
  const pending = new Map(), listeners = new Map();
  socket.addEventListener("close", event => {
    for (const [, reject, timer] of pending.values()) {
      clearTimeout(timer);
      reject(new Error(`CDP closed (${event.code}) ${event.reason}\n${browserLog}`));
    }
    pending.clear();
  });
  socket.addEventListener("message", event => {
    const data = JSON.parse(event.data);
    if (data.id) {
      if (!pending.has(data.id)) return;
      const [resolve, reject, timer] = pending.get(data.id);
      pending.delete(data.id);
      clearTimeout(timer);
      if (data.error) reject(new Error(data.error.message)); else resolve(data.result);
    } else listeners.get(data.method)?.(data.params);
  });
  return {
    call(method, params = {}) {
      const command = ++id;
      return new Promise((resolve, reject) => {
        const timer = setTimeout(() => {
          pending.delete(command);
          reject(new Error(`CDP command timed out: ${method}\n${browserLog}`));
        }, 18000);
        pending.set(command, [resolve, reject, timer]);
        socket.send(JSON.stringify({id: command, method, params}));
      });
    },
    on(method, listener) { listeners.set(method, listener); },
    close() { socket.close(); },
  };
}

const tests = [], screenshots = [], exceptions = [], consoleErrors = [], downloaded = [];
const downloadRecords = [];
const requestUrls = new Set();
const networkFailures = [];
const check = label => tests.push(label);
const json = async (route, body) => {
  const response = await fetch(base + "/api/" + route, body == null ? undefined : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
  });
  assert.equal(response.status, 200);
  return response.json();
};

let target, control;
try {
  const devtools = await waitFor(() => readFile(path.join(profile, "DevToolsActivePort"), "utf8"), "Chromium DevTools", 20000);
  const [port] = devtools.trim().split(/\r?\n/);
  const endpoint = `http://127.0.0.1:${port}`;
  const version = await (await fetch(endpoint + "/json/version")).json();
  const pages = await (await fetch(endpoint + "/json/list")).json();
  control = await channel(version.webSocketDebuggerUrl);
  target = await channel(pages.find(page => page.type === "page").webSocketDebuggerUrl);
  await target.call("Page.enable");
  await target.call("Runtime.enable");
  target.on("Network.requestWillBeSent", event => requestUrls.add(event.request.url));
  if (auditMode) {
    const requestPaths = new Map();
    target.on("Network.requestWillBeSent", event => {
      requestUrls.add(event.request.url);
      requestPaths.set(event.requestId,event.request.url);
    });
    target.on("Network.loadingFailed", event => {
      if (!event.canceled) networkFailures.push({url:requestPaths.get(event.requestId), error:event.errorText});
      requestPaths.delete(event.requestId);
    });
    target.on("Network.responseReceived", event => {
      if (event.response.status >= 400 && !event.response.url.endsWith("/favicon.ico")) {
        networkFailures.push({url:event.response.url, status:event.response.status});
      }
      requestPaths.delete(event.requestId);
    });
  }
  await target.call("Network.enable");
  target.on("Runtime.exceptionThrown", event => exceptions.push(event.exceptionDetails.exception?.description || event.exceptionDetails.text));
  target.on("Runtime.consoleAPICalled", event => {
    if (event.type === "error") consoleErrors.push(event.args.map(arg => arg.description || arg.value).join(" "));
  });
  await control.call("Browser.setDownloadBehavior", {behavior: auditMode ? "allowAndName" : "allow",
    downloadPath: downloads, eventsEnabled: true});
  control.on("Browser.downloadWillBegin", event => {
    downloaded.push(event.suggestedFilename);
    downloadRecords.push(event);
  });

  const ev = async expression => {
    const reply = await target.call("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true, userGesture: true});
    if (reply.exceptionDetails) throw new Error(reply.exceptionDetails.exception?.description || reply.exceptionDetails.text);
    return reply.result.value;
  };
  const ready = async () => {
    if (exceptions.length) throw new Error(exceptions.join("\n"));
    return ev(`(() => { const status = document.querySelector('#graph-message');
      if (status?.dataset.error === 'true' && !status.hidden) throw new Error(status.textContent);
      return document.querySelector('#inspector-name')?.textContent && status?.hidden; })()`);
  };
  const cy = "document.querySelector('#graph')._cyreg.cy";
  const text = selector => ev(`document.querySelector(${JSON.stringify(selector)})?.textContent`);
  const clickAt = async ({x, y}) => {
    await target.call("Input.dispatchMouseEvent", {type: "mouseMoved", x, y});
    await target.call("Input.dispatchMouseEvent", {type: "mousePressed", x, y, button: "left", clickCount: 1});
    await target.call("Input.dispatchMouseEvent", {type: "mouseReleased", x, y, button: "left", clickCount: 1});
  };
  const click = async selector => {
    const point = await ev(`(() => { const element = document.querySelector(${JSON.stringify(selector)});
      if (!element) throw Error('Missing element: ' + ${JSON.stringify(selector)}); element.scrollIntoView({block:'nearest'});
      const rect = element.getBoundingClientRect(); if (!rect.width || !rect.height) throw Error('Hidden control: ' + ${JSON.stringify(selector)});
      return {x: rect.x+rect.width/2,y: rect.y+rect.height/2}; })()`);
    await clickAt(point);
  };
  const setValue = (selector, value, event = "change") => ev(`(() => {
    const input = document.querySelector(${JSON.stringify(selector)});
    input.value = ${JSON.stringify(value)}; input.dispatchEvent(new Event(${JSON.stringify(event)}, {bubbles:true})); })()`);
  const viewport = (width, height) => target.call("Emulation.setDeviceMetricsOverride", {width, height, deviceScaleFactor: 1, mobile: false});
  const key = async value => {
    await target.call("Input.dispatchKeyEvent", {type: "keyDown", key: value});
    await target.call("Input.dispatchKeyEvent", {type: "keyUp", key: value});
  };
  const assertViewport = async () => {
    assert.equal(await ev("document.documentElement.scrollWidth === innerWidth && document.documentElement.scrollHeight === innerHeight"), true);
    assert.equal(await ev(`(() => {
      const nav = document.querySelector('#navigation').getBoundingClientRect();
      const graph = document.querySelector('#graph').getBoundingClientRect();
      const inspector = document.querySelector('#inspector').getBoundingClientRect();
      const tools = document.querySelector('.canvas-top .toolbar').getBoundingClientRect();
      const context = document.querySelector('.canvas-context').getBoundingClientRect();
      return nav.right <= graph.left && graph.right <= inspector.left && tools.right <= inspector.left &&
        context.right <= tools.left + 1 && graph.height >= innerHeight - 263;
    })()`), true);
  };
  const screenshot = async file => {
    await sleep(300);
    if (process.argv[4] === "checks-only") return;
    const image = await target.call("Page.captureScreenshot", {format: "png", fromSurface: true});
    await writeFile(path.join(output, file), Buffer.from(image.data, "base64"));
    screenshots.push(file);
  };
  const pressTheme = async theme => {
    if (await ev("document.documentElement.dataset.theme") !== theme) await click("#theme");
    await waitFor(async () => await ev("document.documentElement.dataset.theme") === theme, theme + " palette");
  };
  const homeReady = () => ev("location.pathname === '/' && !document.querySelector('#home-snapshot-facts')?.hidden && Boolean(document.querySelector('#home-title'))");
  const graphReady = () => ev("location.pathname === '/graph'").then(onGraph => onGraph && ready());
  const activePage = () => ev("[...document.querySelectorAll('#primary-nav [aria-current=page]')].map(link => link.textContent)");
  const assertHeader = async () => {
    assert.deepEqual(await ev("[document.documentElement.lang, document.characterSet]"), ["en", "UTF-8"]);
    const geometry = await ev(`(() => {
      const rects = ['.brand', '.nav-shell', '.search-shell', '.app-actions'].map(selector => document.querySelector(selector).getBoundingClientRect());
      const clean = rects[0].left >= 0 && rects.at(-1).right <= innerWidth &&
        rects.slice(1).every((rect, index) => rects[index].right <= rect.left) &&
        document.documentElement.scrollWidth === document.documentElement.clientWidth;
      return {clean, page: location.pathname, width: innerWidth, client: document.documentElement.clientWidth,
        scroll: document.documentElement.scrollWidth, rects: rects.map(rect => [rect.left,rect.right])};
    })()`);
    assert.ok(geometry.clean, JSON.stringify(geometry));
  };

  async function verifyFooter() {
    const paper = new URLSearchParams({node: JSON.stringify("https://openalex.org/W2606916050")});
    const routes = ["/", "/library", "/graph", "/queries", "/analytics", "/evidence", "/paper?" + paper];
    const sizes = [
      {device: "desktop", width: 1366, height: 768, capture: true},
      {device: "compact-desktop", width: 901, height: 768},
      {device: "tablet", width: 768, height: 1024, capture: true},
      {device: "mobile", width: 390, height: 844, capture: true},
      {device: "narrow-mobile", width: 320, height: 640},
    ];
    const layout = () => ev(`(() => {
      const footer = document.querySelector("body > .site-footer");
      const [credit, copyright] = footer.children;
      const bounds = element => {
        const {left, right, top, bottom} = element.getBoundingClientRect();
        return {left, right, top, bottom};
      };
      const rect = bounds(footer), first = bounds(credit), second = bounds(copyright);
      const main = bounds(document.querySelector("main"));
      const status = document.querySelector(".status-bar");
      const root = document.documentElement, style = getComputedStyle(footer);
      const visible = [credit, copyright].every(item => {
        const box = bounds(item);
        return item.contains(document.elementFromPoint((box.left + box.right) / 2, (box.top + box.bottom) / 2));
      });
      return {
        directFooters: document.querySelectorAll("body > footer").length,
        text: [credit.textContent.trim(), copyright.textContent.trim()],
        width: root.clientWidth, height: innerHeight, scrollWidth: root.scrollWidth, scrollHeight: root.scrollHeight,
        rect, first, second, main, status: status && bounds(status), visible,
        counts: status && bounds(status.querySelector("#visible-counts")),
        snapshot: status && bounds(status.querySelector(".snapshot-details")),
        pageTop: rect.top + scrollY, pageBottom: rect.bottom + scrollY,
        background: style.backgroundColor, color: style.color, font: style.fontFamily,
      };
    })()`);

    for (const {device, width, height, capture} of sizes) {
      await viewport(width, height);
      for (const route of routes) {
        const url = new URL(route, base).href;
        await target.call("Page.navigate", {url});
        await waitFor(() => ev(`location.href === ${JSON.stringify(url)} && document.readyState === "complete"
          && document.querySelector("#snapshot-tag").dataset.available === "true"
          && !document.querySelector("main[aria-busy=true]")
          && (location.pathname !== "/" || !document.querySelector("#home-topics").hidden)`), device + " " + route);
        await ev("document.fonts.ready.then(() => true)");
        let light;
        for (const theme of ["light", "dark"]) {
          await pressTheme(theme);
          await ev('document.querySelector(".site-footer").scrollIntoView({block:"end", behavior:"instant"})');
          const info = await layout();
          const label = `${device} ${theme} ${route}`;
          assert.equal(info.directFooters, 1, label);
          assert.deepEqual(info.text, ["Developed by Syed Abdullah Bin Masood", "© 2026 PaperGraph"], label);
          assert.equal(info.scrollWidth, info.width, label);
          assert.ok(Math.abs(info.pageBottom - info.scrollHeight) <= 1, label + " has blank space after the footer");
          assert.ok(info.main.bottom <= info.rect.top + 1, label + " overlaps the main content");
          if (info.status && width > 900) {
            assert.ok(info.status.right <= info.rect.left + 1, label + " overlaps the status bar");
            assert.ok(info.counts.right <= info.snapshot.left + 1 && info.snapshot.right <= info.status.right + 1,
              label + " crowds the existing graph status");
            assert.equal(info.scrollHeight, info.height, label);
          } else if (info.status) {
            assert.ok(info.status.bottom <= info.rect.top + 1, label + " overlaps the status bar");
          }
          assert.ok(info.visible, label + " has obscured attribution");
          for (const line of [info.first, info.second]) {
            assert.ok(line.left >= info.rect.left && line.right <= info.rect.right
              && line.top >= info.rect.top && line.bottom <= info.rect.bottom, label + " has clipped text");
          }
          assert.ok(width <= 540 ? info.first.bottom <= info.second.top : info.first.right <= info.second.left, label);
          assert.match(info.font, /Inter/u);
          if (theme === "light") light = info;
          else {
            assert.notEqual(info.background, light.background, label);
            assert.notEqual(info.color, light.color, label);
            assert.ok(Math.abs(info.pageTop - light.pageTop) <= 1, label + " shifted the footer");
            assert.ok(Math.abs(info.pageBottom - light.pageBottom) <= 1, label + " shifted the page end");
          }
          if (route === "/" && capture) await screenshot(`footer-${device}-${theme}.png`);
          check(label);
        }
      }
    }
    assert.deepEqual(exceptions, []);
    assert.deepEqual(consoleErrors, []);
    const report = {browser: version.Browser, tests_passed: tests.length, tests, screenshots};
    await writeFile(path.join(output, "footer-verification.json"), JSON.stringify(report, null, 2) + "\n");
    console.log(JSON.stringify({tests_passed: tests.length, screenshots}));
  }

  async function verifyExplorer() {
  await viewport(1280, 720);
  await target.call("Page.navigate", {url: base});
  await waitFor(homeReady, "Home and validated snapshot", 20000);
  assert.deepEqual(await activePage(), ["Home"]);
  assert.equal(await ev("document.querySelectorAll('.home-intro input[type=search]').length"), 0);
  assert.equal(await ev("Boolean(document.querySelector('.app-bar #entity-search'))"), true);
  assert.equal(await ev("document.querySelector('.home-browse').classList.contains('primary')"), true);
  assert.equal(await ev("document.querySelector('.home-action').classList.contains('primary')"), false);
  assert.deepEqual(await ev("[...document.querySelectorAll('#primary-nav a')].map(link => link.pathname)"),
    ["/", "/library", "/graph", "/queries", "/analytics", "/evidence"]);
  const homeSnapshot = await json("bootstrap");
  assert.deepEqual(await ev("[...document.querySelectorAll('#home-snapshot-facts dd')].map(cell => Number(cell.textContent.replaceAll(',', '')))"),
    [homeSnapshot.graph_totals.collected, homeSnapshot.predicates.find(item => item.name === "CITES").count,
      homeSnapshot.graph_totals.method_usage]);
  check("Home uses the validated snapshot and navigation shows only implemented pages");
  const preview = await json("neighborhood", homeSnapshot.default);
  const mini = "document.querySelector('#preview-graph')._cyreg.cy";
  await waitFor(() => ev("!document.querySelector('#preview-fit').disabled"), "interactive validated graph preview");
  assert.deepEqual(await ev(`${mini}.edges().map(edge => edge.id()).sort()`), preview.edges.map(edge => edge.id).sort());
  await ev("document.querySelector('#preview-fit').click()");
  assert.equal(await ev("document.querySelector('#preview-details').pathname"), "/paper");
  check("Home preview renders the exact recorded relationships and offers a paper profile");
  await ev("document.activeElement.blur()");
  await key("Tab");
  assert.equal(await ev("document.activeElement.className"), "skip-link");
  await key("Enter");
  await waitFor(() => ev("document.activeElement.id === 'main-content'"), "keyboard skip to main content");
  await ev("document.activeElement.blur()");
  check("Skip link reaches Home content from the keyboard");

  const viewports = [[1280, 720], [1366, 768], [1920, 1080], [2560, 1440]];
  for (const [width, height] of viewports) {
    await viewport(width, height);
    await ev("window.scrollTo(0,0)");
    for (const theme of ["light", "dark"]) {
      await pressTheme(theme);
      await assertHeader();
      assert.equal(await ev("document.querySelector('.home-intro').getBoundingClientRect().bottom <= innerHeight"), true);
      await screenshot(`home-${width}x${height}-${theme}.png`);
      check(`Home ${width}×${height} ${theme} layout and screenshot`);
    }
  }
  await viewport(860, 720);
  await waitFor(() => ev("document.querySelector('#nav-toggle').checkVisibility()"), "compact navigation breakpoint");
  await click("#nav-toggle");
  assert.equal(await ev("document.querySelector('#nav-toggle').getAttribute('aria-expanded')"), "true");
  await key("Tab");
  assert.equal(await ev("document.activeElement.textContent"), "Home");
  await assertHeader();
  await screenshot("home-compact-navigation.png");
  await key("Escape");
  assert.equal(await ev("document.querySelector('#nav-toggle').getAttribute('aria-expanded')"), "false");
  assert.equal(await ev("document.activeElement.id"), "nav-toggle");
  check("Compact navigation expands, accepts Tab and restores focus on Escape");

  await viewport(1280, 720);
  for (const selector of [".home-browse", '#primary-nav a[href="/library"]']) {
    await click(selector);
    await waitFor(() => ev("location.pathname === '/library' && document.querySelector('#library-results')?.getAttribute('aria-busy') === 'false'"),
      "Research Library opened from Home");
    assert.deepEqual(await activePage(), ["Research Library"]);
    assert.equal(await text("#library-status"), `${homeSnapshot.graph_totals.collected} of ${homeSnapshot.graph_totals.collected} collected papers match`);
    await ev("history.back(); true");
    await waitFor(homeReady, "back to Home from Research Library");
  }
  check("Home browse button and shared Research Library link open the validated collection");
  await click('.home-action');
  await waitFor(graphReady, "Home action opens Graph Explorer", 20000);
  assert.deepEqual(await activePage(), ["Graph Explorer"]);
  assert.equal(await ev("document.documentElement.dataset.theme"), "dark");
  await target.call("Page.reload");
  await waitFor(graphReady, "Graph Explorer direct route after reload", 20000);
  assert.equal(await ev("document.documentElement.dataset.theme"), "dark");
  await ev("history.back(); true");
  await waitFor(homeReady, "browser Back to Home");
  assert.deepEqual(await activePage(), ["Home"]);
  await ev("history.forward(); true");
  await waitFor(graphReady, "browser Forward to Graph Explorer");
  assert.deepEqual(await activePage(), ["Graph Explorer"]);
  assert.equal(await ev("document.documentElement.dataset.theme"), "dark");
  check("Home action, direct loads, reload and browser history retain active navigation and theme");

  await click(".brand");
  await waitFor(homeReady, "brand opens Home");
  await key("/");
  assert.equal(await ev("document.activeElement.id"), "entity-search");
  await setValue("#entity-search", "W2020786104", "input");
  await waitFor(() => ev("Boolean(document.querySelector('.search-hit'))"), "shared search on Home");
  await key("ArrowDown");
  assert.ok(await ev("document.querySelector('#entity-search').getAttribute('aria-activedescendant')"));
  await key("Enter");
  await waitFor(async () => await graphReady() && await text("#inspector-name") === "Finding Density Functionals with Machine Learning",
    "Home search opens focused Explorer");
  assert.equal(await ev("JSON.parse(new URLSearchParams(location.search).get('focus'))"), "https://openalex.org/W2020786104");
  await target.call("Page.reload");
  await waitFor(async () => await graphReady() && await text("#inspector-name") === "Finding Density Functionals with Machine Learning",
    "focused Explorer link survives reload");
  await click("#reset");
  await waitFor(async () => await graphReady() && await text("#inspector-name") === "Machine learning models and bankruptcy prediction",
    "reset restores starting graph");
  assert.equal(await ev("new URLSearchParams(location.search).has('focus')"), false);
  check("Global keyboard search opens an entity deep link and reset clears its focus");

  const matches = await json("search?q=" + encodeURIComponent("k-fold cross-validation"));
  const method = matches.matches.find(node => node.kind === "ResearchMethod");
  assert.ok(Array.isArray(method?.key));
  const structured = new URL("/graph", base);
  structured.searchParams.set("focus", JSON.stringify(method.key));
  await target.call("Page.navigate", {url: structured.href});
  await waitFor(async () => await graphReady() && await text("#inspector-name") === method.label, "structured canonical method link");
  assert.deepEqual(await ev("JSON.parse(new URLSearchParams(location.search).get('focus'))"), method.key);
  check("Typed canonical entity keys survive direct navigation into the Inspector");

  await target.call("Page.navigate", {url: new URL("/graph?focus=malformed", base).href});
  await waitFor(async () => await graphReady() && (await text("#toast")).includes("linked entity is unavailable"), "malformed focus fallback");
  assert.equal(await text("#inspector-name"), "Machine learning models and bankruptcy prediction");
  assert.equal(await ev("new URLSearchParams(location.search).has('focus')"), false);
  check("Malformed entity deep links explain the problem and recover to the default graph");
  await waitFor(() => ev("document.querySelector('#toast').hidden"), "linked entity notice clears before capture");
  await key("Tab");
  assert.equal(await ev("document.activeElement.className"), "skip-link");
  await key("Enter");
  await waitFor(() => ev("document.activeElement.id === 'workspace'"), "keyboard skip to Explorer workspace");
  await ev("document.activeElement.blur()");
  check("Explorer skip link focuses the workspace without changing its data");
  try {
    await waitFor(ready, "initial graph and inspector", 20000);
  } catch (error) {
    console.error(await ev(`({url: location.href, status: document.querySelector('#snapshot-state')?.innerText,
      message: document.querySelector('#graph-message')?.innerText, text: document.body?.innerText.slice(0, 650)})`));
    throw error;
  }
  const initialNodes = await ev(cy + ".nodes().length");
  const initialEdges = await ev(cy + ".edges().length");
  assert.ok(initialNodes > 8 && initialNodes < 35);
  assert.ok(initialEdges < 36);
  check("Validated bounded initial graph");
  for (const [width, height] of viewports) {
    await viewport(width, height);
    await sleep(70);
    await click("#fit");
    for (const theme of ["light", "dark"]) {
      await pressTheme(theme);
      await assertViewport();
      await assertHeader();
      await screenshot(`explorer-${width}x${height}-${theme}.png`);
      check(`${width}×${height} ${theme} layout and screenshot`);
    }
  }
  await viewport(1366, 768);
  await pressTheme("light");
  const zones = () => ev("[...document.querySelectorAll('.graph-zone')].map(zone => zone.dataset.group)");
  assert.ok((await zones()).includes("people") && (await zones()).includes("concepts"));
  assert.equal(await text("#view-name"), "Knowledge Graph");
  assert.equal(await ev("document.querySelector('.advanced-details').open"), false);
  await click(".legend-key summary");
  assert.match(await text(".legend-body"), /Verified method use.*Textual mention.*Descriptor mapping/u);
  await click(".legend-key summary");
  await screenshot("explorer-semantic-layout.png");
  check("Semantic regions and legend describe existing entities and method distinctions");

  const beforeZoom = await ev(cy + ".zoom()");
  await click("#zoom-in");
  assert.ok(await ev(cy + ".zoom()") > beforeZoom);
  await click("#zoom-out");
  await click("#fit");
  await click("#labels");
  assert.equal(await ev("document.querySelector('#labels').title"), "Labels · All");
  check("Zoom, fit and label visibility");

  const position = await ev(`(() => {
    const node = ${cy}.nodes().filter('[kind="Author"]').first();
    const point = node.renderedPosition(), rect = document.querySelector('#graph').getBoundingClientRect();
    return {id: node.id(), x: point.x + rect.x, y: point.y + rect.y, model: node.position(),
      key: node.data('key')};
  })()`);
  await clickAt(position);
  await waitFor(async () => (await text(".canonical code")) === position.key || (await text(".canonical code")) === JSON.stringify(position.key),
    "node canvas inspection");
  assert.equal(await ev(`${cy}.nodes('.chosen').length`), 1);
  assert.ok(await ev(`${cy}.nodes('.faded').first().effectiveOpacity()`) >= .7);
  await screenshot("explorer-selection.png");
  await target.call("Input.dispatchMouseEvent", {type: "mousePressed", x: position.x, y: position.y, button: "left", clickCount: 1});
  for (let offset = 9; offset <= 45; offset += 9) {
    await target.call("Input.dispatchMouseEvent", {type: "mouseMoved", x: position.x + offset, y: position.y + offset / 2, buttons: 1});
  }
  await target.call("Input.dispatchMouseEvent", {type: "mouseReleased", x: position.x + 45, y: position.y + 22.5, button: "left", clickCount: 1});
  assert.notDeepEqual(await ev(`${cy}.getElementById(${JSON.stringify(position.id)}).position()`), position.model);
  check("Canvas node selection and dragging");

  const panStart = await ev(`${cy}.pan()`);
  const blank = await ev(`(() => { const {left,top} = document.querySelector('#graph').getBoundingClientRect();
    return {x:left+14,y:top+11}; })()`);
  await target.call("Input.dispatchMouseEvent", {type: "mousePressed", ...blank, button: "left", clickCount: 1});
  for (let offset = 10; offset <= 60; offset += 10) {
    await target.call("Input.dispatchMouseEvent", {type: "mouseMoved", x: blank.x + offset, y: blank.y + 10, buttons: 1});
  }
  await target.call("Input.dispatchMouseEvent", {type: "mouseReleased", x: blank.x + 60, y: blank.y + 10, button: "left", clickCount: 1});
  assert.notDeepEqual(await ev(`${cy}.pan()`), panStart);
  check("Canvas panning");
  await ev("document.querySelector('#graph').focus()");
  const keyboardPan = await ev(`${cy}.pan().x`);
  await key("ArrowRight");
  assert.ok(await ev(`${cy}.pan().x`) < keyboardPan);
  check("Canvas keyboard navigation");
  await click("#reset");
  await waitFor(ready, "reset view");
  await sleep(420);

  const edgePosition = await ev(`(() => {
    const edge = ${cy}.edges().filter('[predicate="HAS_AFFILIATION"]').first();
    const source = edge.renderedSourceEndpoint(), target = edge.renderedTargetEndpoint();
    const control = edge.renderedControlPoints()?.[0] ?? {x: (source.x + target.x) / 2, y: (source.y + target.y) / 2};
    const t = .29, s = 1 - t;
    const rect = document.querySelector('#graph').getBoundingClientRect();
    return {x: s*s*source.x + 2*s*t*control.x + t*t*target.x + rect.x,
      y: s*s*source.y + 2*s*t*control.y + t*t*target.y + rect.y};
  })()`);
  await clickAt(edgePosition);
  await waitFor(async () => (await text("#inspector-name")) === "Recorded Affiliation", "relationship inspection");
  await click(".inspector-tabs button:nth-child(2)");
  await waitFor(() => ev("Boolean(document.querySelector('.evidence-card[data-evidence]'))"), "live scholarly evidence");
  await click('.evidence-card[data-evidence] summary');
  await waitFor(() => ev("document.querySelector('#toast').hidden"), "clear transient toast before capture");
  await screenshot("explorer-evidence-inspector.png");
  check("Edge selection and approved evidence");

  const beforeFilter = await ev(`${cy}.nodes().length`);
  const pinned = await ev(`${cy}.nodes('.root').position()`);
  await click('#kinds [data-group="Research concepts"] summary');
  await click('#kinds input[aria-label="Topics"]');
  await waitFor(async () => (await ev(`${cy}.nodes().length`)) < beforeFilter, "entity filter");
  assert.deepEqual(await ev(`${cy}.nodes('.root').position()`), pinned);
  await click('#kinds input[aria-label="Topics"]');
  await waitFor(async () => (await ev(`${cy}.nodes().length`)) === beforeFilter, "restore entity filter");
  await click("#predicate-count");
  if (!await ev("document.querySelector('#predicates [data-group=\"Publication links\"]').open")) {
    await click('#predicates [data-group="Publication links"] summary');
  }
  await click('#predicates input[aria-label="Covers Topic"]');
  await waitFor(async () => await ev(`${cy}.edges().filter('[predicate="HAS_TOPIC"]').length`) === 0, "relationship filter");
  await click('#predicates input[aria-label="Covers Topic"]');
  await waitFor(async () => await ev(`${cy}.edges().filter('[predicate="HAS_TOPIC"]').length`) > 0, "restore relationship filter");
  check("Entity and relationship filtering");
  check("Filtering preserves surviving node positions");
  await click("#collapse-filters");
  await click("#collapse-inspector");
  await screenshot("explorer-collapsed-panels.png");
  await click("#show-filters");
  await click("#show-inspector");
  await setValue("#layout", "circle");
  await sleep(350);
  await setValue("#layout", "breadthfirst");
  await sleep(350);
  await setValue("#layout", "cose");
  await sleep(350);
  const coordinates = () => ev(`${cy}.nodes().map(node => node.position())`);
  const forced = await coordinates();
  assert.equal(await ev("document.querySelector('.graph-groups').hidden"), true);
  await screenshot("explorer-force-layout.png");
  await click("#relayout");
  await sleep(300);
  assert.deepEqual(await coordinates(), forced);
  await setValue("#layout", "focus");
  await sleep(300);
  assert.notDeepEqual(await coordinates(), forced);
  check("Seeded force layout is deterministic and actually rearranges the graph");
  await click("#fullscreen");
  const fullscreenMode = await waitFor(() => ev(`document.fullscreenElement ? 'native' :
    document.querySelector('#canvas-shell').classList.contains('immersive') ? 'viewport' : ''`), "fullscreen");
  assert.equal(await ev(`(() => {
    const rect = document.querySelector('#canvas-shell').getBoundingClientRect();
    return rect.width === innerWidth && rect.height === innerHeight;
  })()`), true);
  await click("#fullscreen");
  await waitFor(() => ev("!document.fullscreenElement && !document.querySelector('#canvas-shell').classList.contains('immersive')"), "exit fullscreen");
  check("Panel toggles, four layouts and fullscreen (" + fullscreenMode + ")");
  await target.call("Emulation.setEmulatedMedia", {features: [{name: "prefers-reduced-motion", value: "reduce"}]});
  await setValue("#layout", "circle");
  assert.equal(await ev("performance.getEntriesByName('explorer-render').at(-1).detail"), "layout");
  await setValue("#layout", "focus");
  await target.call("Emulation.setEmulatedMedia", {features: []});
  check("Reduced-motion preference disables animated layout transitions");

  await click('#depth button[data-depth="1"]');
  await waitFor(async () => (await ev(`${cy}.nodes().length`)) < initialNodes, "one-hop bound");
  const authorship = await ev(`(() => {
    const node = ${cy}.nodes().filter('[kind="Authorship"]').first();
    const point = node.renderedPosition(), rect = document.querySelector('#graph').getBoundingClientRect();
    return {id: node.id(), key: node.data('key'), x: point.x + rect.x, y: point.y + rect.y, label: node.data('label')};
  })()`);
  await target.call("Input.dispatchMouseEvent", {type: "mouseMoved", x: authorship.x, y: authorship.y});
  await waitFor(async () => (await text("#graph-tooltip")).includes(authorship.label), "authorship hover label");
  await clickAt(authorship);
  await waitFor(async () => (await text("#inspector-name")) === authorship.label, "authorship selection");
  const prior = await ev(`${cy}.nodes('.root').position()`);
  await click("#expand");
  await waitFor(() => ev("document.querySelector('#graph-message').hidden"), "neighborhood expansion");
  assert.deepEqual(await ev(`${cy}.nodes('.root').position()`), prior);
  const boot = await json("bootstrap");
  const expectedExpansion = await json("neighborhood", {...boot.default, depth: 1, expansions: [authorship.key]});
  assert.equal(await ev(`${cy}.edges().length`), expectedExpansion.scope.edges);
  assert.match(await text("#scope-status"), new RegExp(expectedExpansion.scope.omitted.filtered + " filtered"));
  await screenshot("explorer-expanded.png");
  check("Expanded scope reports the deduplicated whole view and preserves positions");
  await click("#reset");
  await waitFor(ready, "authorship graph reset");
  const affiliation = await ev(`(() => {
    const edge = ${cy}.edges('[predicate="HAS_AFFILIATION"]').first();
    return [edge.source().data('kind'), edge.target().data('kind'), edge.data('display')]; })()`);
  assert.deepEqual(affiliation, ["Authorship", "Institution", "Recorded Affiliation"]);
  assert.equal(await ev(`${cy}.edges('[predicate="HAS_SOURCE"]').first().data('display')`), "Publication Source");
  const affiliationPosition = await ev(`(() => {
    const edge = ${cy}.edges('[predicate="HAS_AFFILIATION"]').first(), point = edge.renderedMidpoint();
    const {left, top} = document.querySelector('#graph').getBoundingClientRect();
    return {x: point.x + left, y: point.y + top}; })()`);
  await clickAt(affiliationPosition);
  await waitFor(async () => (await text("#inspector-name")) === "Recorded Affiliation", "recorded affiliation context");
  assert.equal(await text("#inspect-content .muted"), "This affiliation was recorded for this authorship.");
  await screenshot("explorer-authorship-affiliation.png");
  check("Authorship and source labels preserve what the snapshot establishes");

  await click("#reset");
  await waitFor(ready, "reset before connections");
  const record = await json("inspect", {node: boot.default.seed});
  const citations = record.connections.find(group => group.predicate === "CITES" && group.direction === "out");
  await click(".inspector-tabs button:nth-child(2)");
  const citationsGroup = '.connection-group[data-predicate="CITES"][data-direction="out"]';
  await click(citationsGroup + " summary");
  const shown = () => ev(`document.querySelector(${JSON.stringify(citationsGroup)}).querySelectorAll('.connection').length`);
  let loaded = await shown();
  while (loaded < citations.count) {
    await click(citationsGroup + " .connection-footer button");
    await waitFor(async () => (await shown()) > loaded, "next connection page");
    loaded = await shown();
  }
  assert.equal(loaded, citations.count);
  check("Inspector connection pages reach the full authoritative total");

  await setValue("#entity-search", "Social Sciences", "input");
  await waitFor(async () => (await text("#search-status")).includes("Multiple entities"), "ambiguous names");
  await click("#entity-search");
  const beforeEnter = await text("#inspector-name");
  await key("Enter");
  assert.equal(await text("#inspector-name"), beforeEnter);
  await key("ArrowDown");
  assert.ok(await ev("document.querySelector('#entity-search').getAttribute('aria-activedescendant')"));
  await screenshot("explorer-entity-search.png");
  await key("Enter");
  await waitFor(async () => (await text("#inspector-name")) === "Social Sciences", "explicit keyboard result");
  check("Search distinguishes ambiguous exact matches and only picks an explicit keyboard choice");

  await setValue("#entity-search", "W2020786104", "input");
  await waitFor(() => ev("Boolean(document.querySelector('.search-hit'))"), "entity search results");
  await click(".search-hit");
  await waitFor(async () => (await text("#inspector-name")) === "Finding Density Functionals with Machine Learning", "search navigation");
  check("Depth, expansion and canonical entity search");
  if (!await ev("document.querySelector('#predicates').closest('details').open")) await click("#predicate-count");
  await setValue("#direction", "out");
  await click("#predicates .filter-actions button:nth-child(2)");
  await waitFor(() => ev("document.querySelector('#graph-message').hidden"), "publication relationship preset");
  if (!await ev("document.querySelector('#predicates [data-group=\"Publication links\"]').open")) {
    await click('#predicates [data-group="Publication links"] summary');
  }
  await click('#predicates input[aria-label="Cites"]');
  await waitFor(async () => await ev(`${cy}.nodes().length`) >= 32, "medium graph with citations");
  await click("#relayout");
  await sleep(330);
  const medium = await ev(`({nodes:${cy}.nodes().length, edges:${cy}.edges().length, zoom:${cy}.zoom()})`);
  assert.ok(medium.nodes >= 32 && medium.nodes < boot.limits.nodes, JSON.stringify(medium));
  await screenshot("explorer-medium-neighborhood.png");
  await ev(`for (const control of document.querySelectorAll('#predicates input:checked:not([aria-label="Cites"])')) control.click()`);
  await waitFor(async () => await ev(`${cy}.edges().length > 0 && ${cy}.edges().every(edge => edge.data('predicate') === 'CITES')`), "citation-only graph");
  await click("#relayout");
  await screenshot("explorer-citation-network.png");
  check("Medium mixed graph and a citation-only graph are navigable");

  await click("#reset");
  await waitFor(ready, "reset before larger network");
  const predicatesOpen = await ev("document.querySelector('#predicates').closest('details').open");
  if (!predicatesOpen) await click("#predicate-count");
  await click("#predicates .filter-actions button:first-child");
  await waitFor(async () => await ev(`${cy}.nodes().length`) >= 50, "larger bounded network");
  const larger = await ev(`({nodes:${cy}.nodes().length, edges:${cy}.edges().length})`);
  assert.equal(larger.nodes, boot.limits.nodes);
  assert.ok(larger.edges <= boot.limits.edges);
  await click("#relayout");
  await sleep(330);
  assert.match(await text("#scope-status"), /Display Limit Reached/u);
  const dense = await ev(`(() => {
    const nodes = ${cy}.nodes(), box = node => node.boundingBox({includeLabels:false, includeOverlays:false});
    const overlap = (a, b) => a.x1 < b.x2 && a.x2 > b.x1 && a.y1 < b.y2 && a.y2 > b.y1;
    return {labels: nodes.filter(node => Boolean(node.style('label'))).length, zoom: ${cy}.zoom(),
      renderMs: performance.getEntriesByName('explorer-render').at(-1).duration,
      collisions: nodes.toArray().flatMap((node, index, all) => all.slice(index + 1)
        .filter(other => overlap(box(node), box(other)))).length}; })()`);
  await screenshot("explorer-larger-neighborhood.png");
  assert.equal(dense.collisions, 0);
  assert.ok(dense.labels >= 12, `important labels remain visible at the maximum neighborhood size: ${JSON.stringify(dense)}`);
  check("Larger graph remains bounded and shows its actual scope");
  check("Dense semantic layout keeps node bodies separate and preserves important labels");
  await pressTheme("dark");
  await screenshot("explorer-larger-neighborhood-dark.png");
  await pressTheme("light");
  await setValue("#layout", "cose");
  await sleep(330);
  const denseForceRender = await ev("performance.getEntriesByName('explorer-render').at(-1).duration");
  await screenshot("explorer-dense-force.png");
  await setValue("#layout", "focus");
  await sleep(330);

  await click("#queries-tab");
  const bootstrap = await json("bootstrap");
  for (const query of bootstrap.queries) {
    const parameters = Object.fromEntries(Object.entries(query.example).filter(([name]) =>
      name in query.required || name in query.optional || query.options.includes(name)));
    const expected = await json("query", {query_id:query.id, parameters});
    await setValue("#query-choice", query.id);
    await click("#query-form button[type=submit]");
    await waitFor(async () => (await text("#view-name")) === "Query Results"
      && await ev(`document.querySelector('#view-name').dataset.query === ${JSON.stringify(query.id)}`), query.id + " real result");
    assert.equal(await ev("document.querySelectorAll('#query-results .result-row').length"), expected.result_count);
    assert.equal(await ev("document.querySelector('#graph-message').hidden"), expected.result_count > 0);
    assert.doesNotMatch(await ev("document.querySelector('#query-results').innerText"), /\b(?:null|undefined|NaN)\b|\[object Object\]/u);
    check(query.id + " query rendered in browser");
  }
  check("All successful query results omit accidental value coercion");
  await setValue("#query-choice", "Q6");
  assert.equal(await ev("document.querySelector('#query-work').value"), "Machine learning and medical education");
  await click("#query-form button[type=submit]");
  await waitFor(() => ev("document.querySelector('#view-name').textContent === 'Query Results' && document.querySelector('#view-name').dataset.query === 'Q6'"), "citation results");
  await screenshot("explorer-query-results.png");
  const row = await ev(`[...document.querySelectorAll('.result-row')].findIndex(row => row.title.includes('W1267646904'))`);
  assert.ok(row >= 0, "expected two-hop citation result");
  await click(`.result-row:nth-of-type(${row + 1})`);
  await waitFor(async () => (await text("#path-position")) === "Step 1 of 2", "two-hop proof");
  await click("#next-step");
  assert.equal(await text("#path-position"), "Step 2 of 2");
  await screenshot("explorer-query-proof.png");
  check("Selected result and sequential R6 proof highlighting");

  const display = await ev(`(async () => {
    const {countLabel, h, metadataText, replaceContent} = await import('/components.js');
    const node = h('div', {}, null, undefined, NaN, {missing: true}, 'shown');
    replaceContent(node, [null, undefined, {}, NaN, h('span', {}, node.textContent), 0]);
    return [node.textContent, metadataText(null), metadataText(NaN), metadataText({}),
      countLabel(1, 'relationship'), countLabel(2, 'relationship')]; })()`);
  assert.deepEqual(display, ["shown0", "Not recorded", "Unavailable", "See advanced details", "1 relationship", "2 relationships"]);
  check("Missing values and structured data are rendered safely with correct singular and plural labels");

  for (const format of ["json", "svg", "png"]) {
    await click("#export-menu summary");
    await click(`[data-export="${format}"]`);
    const file = await waitFor(() => readFile(path.join(downloads, "papergraph." + format)), format + " download");
    if (format === "json") {
      const exported = JSON.parse(file);
      assert.equal(exported.edges.length, 2);
      assert.ok(exported.provenance["openalex:/20/referenced_work_ids/0"]);
      assert.equal(exported.query.match.inferences[0].rule_id, "R6");
      assert.ok(exported.legend.some(item => item.label === "Recorded direction"));
    } else if (format === "svg") {
      const vector = file.toString();
      const inspect = await ev(`(() => { const svg = new DOMParser().parseFromString(${JSON.stringify(vector)}, "image/svg+xml");
        const graph = JSON.parse(svg.querySelector('metadata').textContent);
        return {arrows: [...svg.querySelectorAll('[data-edge][marker-end]')].map(path => [path.dataset.source, path.dataset.target]),
          legend: Boolean(svg.querySelector('[data-legend]')), label: [...svg.querySelectorAll('[data-label-for] text')].map(t => t.textContent),
          stub: svg.querySelector('[data-node$="W1267646904"]').getAttribute('stroke-dasharray'),
          proof: Boolean(graph.provenance['openalex:/20/referenced_work_ids/0'])}; })()`);
      assert.equal(inspect.arrows.length, 2);
      assert.ok(inspect.arrows.some(([, targetId]) => targetId.endsWith("W1267646904")));
      assert.ok(inspect.legend && inspect.proof && inspect.stub);
      assert.match(inspect.label.join(" "), /External work\s+W1267646904/u);
    } else {
      assert.equal(file.subarray(1, 4).toString(), "PNG");
      assert.ok(file.readUInt32BE(16) > 1000);
      assert.ok(file.includes(Buffer.from("iTXtPaperGraph")) && file.includes(Buffer.from("openalex:/20/referenced_work_ids/0")));
      assert.ok(file.includes(Buffer.from("Recorded direction")));
    }
    await writeFile(path.join(output, "citation-witness." + format), file);
    check(format.toUpperCase() + " download and provenance");
  }

  await ev("document.querySelector('#query-work').value = 'https://openalex.org/W999999999999999'");
  await click("#query-form button[type=submit]");
  await waitFor(() => ev("!document.querySelector('#query-error').hidden"), "API query failure");
  assert.equal(await ev(`${cy}.elements().length`), 0);
  assert.equal(await ev("document.querySelectorAll('.result-row, #inspector-name, .reason-step').length"), 0);
  assert.equal(await ev("document.querySelector('#export-menu summary').getAttribute('aria-disabled')"), "true");
  await ev("document.querySelector('#query-work').value = '[broken'");
  await click("#query-form button[type=submit]");
  assert.match(await text("#query-error"), /structured identifier/i);
  check("Failed and malformed queries invalidate old canvas, proof, result and export state");

  await setValue("#query-work", "W2889976627", "input");
  await ev(`(() => { const original = window.fetch;
    window.fetch = (...args) => args[0] === '/api/query' ? new Promise((resolve, reject) => {
      window.resumeVerifiedQuery = () => { window.fetch = original; return original(...args).then(resolve, reject); };
    }) : original(...args); })()`);
  await click("#query-form button[type=submit]");
  await waitFor(() => ev("typeof window.resumeVerifiedQuery === 'function'"), "held query request");
  await setValue("#query-choice", "Q5");
  await ev("window.resumeVerifiedQuery()");
  await sleep(180);
  assert.equal(await ev(`${cy}.elements().length`), 0);
  assert.match(await text("#graph-message"), /Run the query/);
  check("A late verified response cannot restore results after the form changes");

  await setValue("#query-choice", "Q10");
  await setValue("#query-method", "Logistic regression", "input");
  await click("#query-form button[type=submit]");
  await waitFor(() => ev("document.querySelector('#view-name').textContent === 'Query Results'"), "zero verified uses");
  assert.match(await text(".result-heading"), /^0 results$/u);
  assert.match(await text("#query-results .muted"), /No matches in this snapshot/u);
  assert.doesNotMatch(await ev("document.querySelector('#query-results').innerText"), /\bnull\b/u);
  check("Keyword descriptors and text mentions do not appear as verified use in an empty result");

  const renders = await ev("performance.getEntriesByName('explorer-render').map(entry => ({duration: entry.duration, mode: entry.detail}))");
  const forces = await ev("performance.getEntriesByName('explorer-force').map(entry => ({duration: entry.duration, nodes: entry.detail}))");
  assert.ok(forces.some(sample => sample.nodes === boot.limits.nodes));
  const parallel = await ev(`(async () => {
    const {GraphSurface} = await import('/graph.js');
    const {makeSVG} = await import('/exports.js');
    const parent = document.createElement('div');
    parent.style.cssText = 'position:absolute;left:-1400px;width:650px;height:360px';
    document.body.append(parent);
    const graph = new GraphSurface(parent, {zoom() {}, expand() {}, select() {}});
    const nodes = [{id:'paper', kind:'ResearchPaper', label:'Synthetic example for export label wrapping'},
      {id:'method', kind:'ResearchMethod', label:'Synthetic method'},
      {id:'author', kind:'Author', label:'Synthetic author'}, {id:'credit', kind:'Authorship', label:'Synthetic credit'}];
    const edges = ['USES_METHOD','MENTIONS_METHOD'].map(id => ({id, predicate:id, source:'paper', target:'method'}));
    graph.mode = 'all';
    graph.setView({nodes, edges}, nodes[0], 'focus');
    const svg = new DOMParser().parseFromString(await makeSVG(graph, {legend: []}).text(), 'image/svg+xml');
    const shapes = Object.fromEntries([...svg.querySelectorAll('[data-node]')].map(node => [node.dataset.node, node.tagName]));
    const arrows = [...svg.querySelectorAll('[data-edge]')];
    const paperLabel = [...svg.querySelectorAll('[data-label-for="paper"] text')].map(t => t.textContent).join(' ');
    const result = {shapes, correctDirection: arrows.every(e => e.dataset.source === 'paper' && e.dataset.target === 'method'),
      parallel: new Set(arrows.map(e => e.getAttribute('d'))).size,
      paperLabel, rootWidth: 2 * Number(svg.querySelector('[data-node="paper"]').getAttribute('rx'))};
    graph.cy.destroy();
    parent.remove();
    return result;
  })()`);
  assert.deepEqual(parallel.shapes, {paper: "ellipse", method: "polygon", author: "ellipse", credit: "polygon"});
  assert.equal(parallel.rootWidth, 72);
  assert.equal(parallel.parallel, 2);
  assert.equal(parallel.correctDirection, true);
  assert.equal(parallel.paperLabel.replace(/\s+/gu, " "), "Synthetic example for export label wrapping");
  check("Vector rendering preserves computed shapes, wrapped labels and parallel directed arrows");

  const visit = async (route, selector) => {
    await target.call("Page.navigate", {url: new URL(route, base).href});
    await waitFor(() => ev(`document.querySelector(${JSON.stringify(selector)}) !== null && document.readyState === 'complete'`), route);
  };
  const routeWith = (route, fields) => route + "?" + new URLSearchParams(Object.entries(fields).map(([key, value]) => [key, JSON.stringify(value)]));
  const studioRoute = routeWith("/queries", {scenario: "Q6"});
  const paperRoute = routeWith("/paper", {node: "https://openalex.org/W2606916050"});
  const abstractRoute = routeWith("/paper", {node: "https://openalex.org/W3153990350"});

  await visit("/", "#home-questions a");
  await waitFor(() => ev("!document.querySelector('#preview-fit').disabled"), "preview renderer");
  const previewRoot = await ev(`(() => { const p = ${mini}.nodes('.root').renderedPosition();
    const rect = document.querySelector('#preview-graph').getBoundingClientRect();
    return {x:p.x + rect.left, y:p.y + rect.top}; })()`);
  await clickAt(previewRoot);
  assert.match(await text("#preview-selection"), /bankruptcy prediction/u);
  await click("#preview-details");
  await waitFor(() => ev("location.pathname === '/paper' && document.querySelector('#methods')"), "preview profile link");
  assert.match(await text(".research-heading h1"), /Machine learning models and bankruptcy prediction/u);
  assert.match(await text("#abstract"), /unavailable/u);
  assert.match(await text("#authors"), /Flávio Barboza[\s\S]*Universidade Federal de Uberlândia/u);
  assert.match(await text("#methods"), /Verified method use is unknown[\s\S]*Reviewed textual mentions[\s\S]*Logistic regression/u);
  await ev("document.querySelector('#methods').scrollIntoView({block:'start'}); document.querySelector('#methods details').open = true");
  await screenshot("paper-authorship-methods.png");
  await visit(abstractRoute, "#abstract .research-empty");
  assert.match(await text("#abstract"), /withheld for redistribution/u);
  assert.equal(await ev("document.querySelector('#abstract .abstract-text, #abstract code')"), null);
  await screenshot("paper-abstract-provenance.png");
  check("Home preview opens a full paper profile with credit, method distinctions and abstract withholding status");

  await visit("/", "#home-questions a");
  await click("#home-questions a:first-child");
  await waitFor(() => ev("location.pathname === '/queries' && document.querySelector('#query-choice').value === 'Q6'"), "example opens its query workflow");
  assert.deepEqual(await activePage(), ["Query Studio"]);
  assert.equal(await ev("document.querySelectorAll('#query-choice optgroup').length"), 4);
  await setValue("#query-work", "medical education", "input");
  await waitFor(() => ev("document.querySelectorAll('#query-work-suggestions [role=option]').length > 0"), "validated query entity suggestions");
  check("Home questions open the categorized Query Studio with snapshot-backed entity suggestions");
  for (const query of bootstrap.queries) {
    await setValue("#query-choice", query.id);
    await click("#query-form button[type=submit]");
    await waitFor(() => ev(`document.querySelector('#view-name').textContent === 'Query Results' && document.querySelector('#view-name').dataset.query === '${query.id}'`), query.id + " Query Studio");
    assert.doesNotMatch(await text("#query-results"), /\b(?:null|undefined|NaN)\b|\[object Object\]/u);
    check(query.id + " executes in Query Studio");
  }
  await setValue("#query-choice", "Q1");
  await setValue("#query-category", "Social Sciences", "input");
  await click("#query-form button[type=submit]");
  await waitFor(() => ev("document.querySelectorAll('#query-results .result-row').length === 2"), "ambiguous Studio candidates");
  await click("#query-results .result-row:first-child");
  assert.match(await ev("document.querySelector('#query-category').value"), /^https:\/\/openalex\.org\/(fields|domains)\//u);
  await click("#query-form button[type=submit]");
  await waitFor(() => ev("document.querySelector('#view-name').textContent === 'Query Results'"), "explicit candidate resolves");
  await setValue("#query-choice", "Q10");
  await setValue("#query-method", "Logistic regression", "input");
  await click("#query-form button[type=submit]");
  await waitFor(async () => (await text(".result-heading")) === "0 results", "verified-method empty result");
  await setValue("#query-method", "No such method in this vocabulary", "input");
  await click("#query-form button[type=submit]");
  await waitFor(() => ev("!document.querySelector('#query-error').hidden"), "invalid Studio input");
  assert.equal(await ev(`${cy}.elements().length`), 0);
  check("Studio resolves explicit ambiguous candidates and clears the canvas for empty or invalid queries");
  await setValue("#query-choice", "Q6");
  await click("#query-form button[type=submit]");
  await waitFor(() => ev("document.querySelector('#view-name').dataset.query === 'Q6' && document.querySelector('#view-name').textContent === 'Query Results'"), "Studio citation proof");
  const twoHop = await ev("[...document.querySelectorAll('.result-row')].findIndex(row => row.title.endsWith('W1267646904'))");
  assert.ok(twoHop >= 0);
  await click('.result-row[title$="W1267646904"]');
  await waitFor(async () => (await text("#path-position")) === "Step 1 of 2", "two-step Studio proof");
  await click(".query-download");
  const studioExport = await waitFor(() => readFile(path.join(downloads, "papergraph-q6-results.json")), "full query export");
  assert.equal(JSON.parse(studioExport).query_id, "Q6");
  assert.ok(JSON.parse(studioExport).matches.length > 0);
  await writeFile(path.join(output, "citation-results.json"), studioExport);
  await click("#proof-controls a");
  await waitFor(() => ev("location.pathname === '/evidence' && Boolean(document.querySelector('.rule-card'))"), "proof evidence workspace");
  assert.match(await text(".rule-card"), /R6/u);
  await click("#next-step");
  assert.equal(await text("#path-position"), "Step 2 of 2");
  await click(".rule-card summary");
  assert.match(await text(".rule-card"), /Verified conclusion[\s\S]*Citation reachability[\s\S]*W1267646904/u);
  await ev("document.querySelector('.rule-card').scrollIntoView({block:'start'})");
  await screenshot("evidence-reasoning-proof.png");
  await ev("window.scrollTo(0,0)");
  await click(".research-heading a");
  await waitFor(() => ev("location.pathname === '/queries' && document.querySelector('#view-name').textContent === 'Query Results'"), "evidence returns to the same result");
  assert.equal(await ev("document.querySelector('#view-name').dataset.query"), "Q6");
  check("Query export preserves full results and inference evidence round-trips to the same result");

  const collected = await json("analytics");
  await visit("/analytics", ".analytics-grid");
  assert.deepEqual(await activePage(), ["Research Analytics"]);
  assert.deepEqual(await ev("[...document.querySelectorAll('[data-chart=citations] strong')].map(node => Number(node.textContent.replaceAll(',', '')))"),
    [collected.citations.external, collected.citations.collected]);
  assert.equal(await ev("[...document.querySelectorAll('.year-chart strong')].reduce((total, node) => total + Number(node.textContent), 0)"), collected.collected - collected.unknown_year);
  await click('[data-chart="topics"] a');
  await waitFor(graphReady, "analytics link opens topic in Explorer");
  assert.equal(await text("#inspector-name"), collected.topics[0].label);
  await click('#depth button[data-depth="1"]');
  await waitFor(() => ev("history.state?.graphScope?.depth === 1"), "Explorer saves the traversal scope");
  const focusKey = await ev("history.state.graphScope.seed");
  await click('#primary-nav a[href="/analytics"]');
  await waitFor(() => ev("location.pathname === '/analytics' && Boolean(document.querySelector('.analytics-grid'))"), "navigate away from graph");
  await ev("history.back(); true");
  await waitFor(graphReady, "browser history restores Explorer");
  assert.deepEqual(await ev("history.state.graphScope.seed"), focusKey);
  assert.equal(await ev("document.querySelector('#depth button[data-depth=\"1\"]').getAttribute('aria-pressed')"), "true");
  check("Browser history preserves the focused graph and its traversal controls");
  await visit("/evidence", ".research-evidence-detail .evidence-card");
  assert.deepEqual(await activePage(), ["Evidence Inspector"]);
  assert.match(await text(".research-evidence-detail"), /Reviewed descriptor mapping[\s\S]*Source location/u);
  for (const group of [1, 2]) {
    assert.match(await text(`.evidence-index-group:nth-of-type(${group})`), /No reviewed examples in this release/u);
    assert.equal(await ev(`document.querySelector('.evidence-index-group:nth-of-type(${group}) a')`), null);
  }
  await click('.evidence-index-group:nth-of-type(3) a');
  await waitFor(async () => (await text("#inspector-name")) === "Describes Research Method", "reviewed descriptor");
  check("Analytics charts match snapshot totals and evidence index keeps usage, mentions and descriptors separate");

  const selectedPaper = await json("profile", {node: bootstrap.default.seed});
  const delayed = await target.call("Page.addScriptToEvaluateOnNewDocument", {source: `
    const originalFetch = window.fetch;
    window.fetch = (resource, options) => resource === '/api/bootstrap' ? new Promise((resolve, reject) => {
      window.releaseBootstrap = () => originalFetch(resource, options).then(resolve, reject);
    }) : originalFetch(resource, options);`});
  try {
    await visit("/", "#entity-search");
    await waitFor(() => ev("typeof window.releaseBootstrap === 'function'"), "pending Home snapshot request");
    await setValue("#entity-search", "unmatched paper zzxqverification51", "input");
    await waitFor(async () => (await text("#search-status")) === "No entities match this search.", "empty global search during loading");
    assert.equal(await ev("document.querySelectorAll('#search-options .search-hit').length"), 0);
    await ev("window.releaseBootstrap(); true");
    await waitFor(homeReady, "Home completes loading after early search");
  } finally {
    await target.call("Page.removeScriptToEvaluateOnNewDocument", {identifier: delayed.identifier});
  }
  await setValue("#entity-search", selectedPaper.paper.label, "input");
  await waitFor(() => ev("document.querySelectorAll('#search-options .search-hit').length === 1"), "real global search result");
  await screenshot("integration-paper-search.png");
  await click("#search-options .search-hit");
  await waitFor(graphReady, "global search opens the selected work in Explorer");
  assert.equal(await text("#inspector-name"), selectedPaper.paper.label);
  await click('#inspect-content a[href^="/paper"]');
  await waitFor(() => ev("location.pathname === '/paper' && Boolean(document.querySelector('.paper-layout'))"), "Inspector opens the full profile");
  assert.equal(await text(".research-heading h1"), selectedPaper.paper.label);
  assert.deepEqual(await ev("JSON.parse(new URLSearchParams(location.search).get('node'))"), selectedPaper.paper.key);
  await click('.research-heading a[href^="/graph"]');
  await waitFor(graphReady, "paper profile opens the same graph root");
  assert.equal(await text("#inspector-name"), selectedPaper.paper.label);
  assert.deepEqual(await ev("history.state.graphScope.seed"), selectedPaper.paper.key);
  check("Empty global search recovers into the correct graph root and paper profile");

  const credit = selectedPaper.authorships[0];
  for (const [selector, entity, disclosure] of [
    ["#authors .paper-records > li:first-child > div > a:first-child", credit.author],
    ["#authors .author-institutions span:first-child > a:first-child", credit.affiliations[0].entity],
    ["#concepts .paper-records li:first-child > div > a", selectedPaper.topics[0].entity],
    ["#methods .paper-records li:first-child > div > a", selectedPaper.descriptors[0].entity,
      "#methods details:nth-of-type(2) summary"],
  ]) {
    await visit(paperRoute, ".paper-layout");
    if (disclosure) await click(disclosure);
    await click(selector);
    await waitFor(graphReady, "profile opens linked graph entity");
    assert.equal(await text("#inspector-name"), entity.label);
    assert.deepEqual(await ev("JSON.parse(new URLSearchParams(location.search).get('focus'))"), entity.key);
  }
  await visit(paperRoute, ".paper-layout");
  await click("#authors .author-institutions span:first-child > a:nth-child(2)");
  await waitFor(async () => (await text("#inspector-name")) === "Recorded Affiliation", "publication-specific affiliation evidence");
  assert.match(await text(".evidence-direction"), /Flávio Barboza.*Universidade Federal de Uberlândia/u);
  assert.deepEqual(await ev("JSON.parse(new URLSearchParams(location.search).get('edge'))"), credit.affiliations[0].edge);
  await screenshot("integration-affiliation-evidence.png");
  await visit(paperRoute, ".paper-layout");
  await click("#related .paper-records li:first-child a");
  await waitFor(async () => (await text(".research-heading h1")) === selectedPaper.related[0].paper.label, "related paper profile");
  assert.deepEqual(await ev("JSON.parse(new URLSearchParams(location.search).get('node'))"), selectedPaper.related[0].paper.key);
  check("Profile links preserve related paper, author, institution, topic, method, and directed affiliation identities");

  await visit(studioRoute, "#query-choice option");
  await click("#query-form button[type=submit]");
  await waitFor(() => ev("Boolean(document.querySelector('.query-download'))"), "query result ready for stale export test");
  const downloadCount = downloaded.length;
  await ev(`(() => {const original = window.fetch;
    window.fetch = (resource, options) => resource === '/api/bootstrap' ? Promise.resolve(new Response(
      JSON.stringify({error: 'An authority file changed. Restart PaperGraph to validate the current snapshot.'}),
      {status: 409, headers: {'Content-Type': 'application/json'}})) : original(resource, options); })()`);
  await click(".query-download");
  await waitFor(async () => (await text("#snapshot-state")) === "Authority changed", "stale authority blocks cached export");
  assert.equal(await ev("document.querySelector('#query-results').children.length"), 0);
  assert.equal(await ev(`${cy}.elements().length`), 0);
  assert.equal(await ev("document.querySelector('#proof-controls').hidden"), true);
  assert.equal(await text("#coverage"), "");
  await screenshot("integration-stale-result.png");
  assert.equal(downloaded.length, downloadCount);
  check("A stale authority response clears cached query results and blocks their download");

  const injected = await target.call("Page.addScriptToEvaluateOnNewDocument", {source: `
    const actualFetch = window.fetch;
    window.fetch = (resource, options) => resource === '/api/bootstrap' ? Promise.resolve(new Response(
      '<html>unexpected service reply</html>', {status: 502, headers: {'Content-Type': 'text/html'}})) : actualFetch(resource, options);`});
  try {
    await visit("/analytics", ".research-error");
    assert.match(await text(".research-error"), /unreadable response/u);
    assert.equal(await text("#snapshot-state"), "Snapshot unavailable");
    assert.equal(await ev("document.querySelector('main').hasAttribute('aria-busy')"), false);
  } finally {
    await target.call("Page.removeScriptToEvaluateOnNewDocument", {identifier: injected.identifier});
  }
  await target.call("Page.reload");
  await waitFor(() => ev("Boolean(document.querySelector('.analytics-grid'))"), "analytics recovers after reload");
  assert.equal(await text("#snapshot-state"), "Validated snapshot");
  check("An unreadable service response ends loading with actionable feedback and reload recovers");

  const responsive = [...viewports, [768, 1024], [390, 844]];
  const responsivePages = [
    ["home", "/", "#home-questions a"], ["explorer", "/graph", "#inspector-name"],
    ["studio", routeWith("/queries", {scenario: "Q6", run: {query_id: "Q6", parameters: bootstrap.queries.find(item => item.id === "Q6").example, match_index: 0}}), ".reason-step"],
    ["analytics", "/analytics", ".analytics-grid"], ["evidence", "/evidence", ".evidence-card"], ["paper", paperRoute, ".paper-layout"],
  ];
  for (const [name, route, selector] of responsivePages) {
    if (name === "home" || name === "explorer") {
      // The desktop defaults were captured earlier in both themes.
      await viewport(...responsive[4]);
    }
    for (const [width, height] of name === "home" || name === "explorer" ? responsive.slice(4) : responsive) {
      await viewport(width, height);
      await visit(route, selector);
      await ev("window.scrollTo(0,0)");
      if (name === "home") await waitFor(() => ev("!document.querySelector('#preview-fit').disabled"), "home viewport preview");
      for (const theme of ["light", "dark"]) {
        await pressTheme(theme);
        await assertHeader();
        assert.equal(await ev(`(() => {
          const layout = [...document.querySelectorAll('main, .side-panel, .canvas-shell, .research-heading, .analysis-panel, .home-preview')];
          return layout.every(item => {const rect = item.getBoundingClientRect(); return rect.left >= -1 && rect.right <= innerWidth + 1;}); })()`), true,
        `${name} ${width}×${height} ${theme} layout bounds`);
        if (width <= 900 && (name === "explorer" || name === "studio")) {
          assert.equal(await ev("document.querySelector('#navigation').getBoundingClientRect().bottom <= document.querySelector('#canvas-shell').getBoundingClientRect().top && document.querySelector('#canvas-shell').getBoundingClientRect().bottom <= document.querySelector('#inspector').getBoundingClientRect().top"), true);
          await ev("document.querySelector('#canvas-shell').scrollIntoView({block:'start'})");
        }
        await screenshot(`${name}-${width}x${height}-${theme}.png`);
      }
      check(`${name} ${width}×${height} responds in light and dark`);
    }
  }

  await target.call("Emulation.setLocaleOverride", {locale:"de_DE"});
  await visit("/graph", "#inspector-name");
  assert.equal(await ev("new Intl.NumberFormat().format(1234)"), "1.234");
  const recordedPaper = await json("profile", {node:bootstrap.default.seed});
  const expectedCitationCount = new Intl.NumberFormat("en-US").format(recordedPaper.paper.metadata.cited_by_count);
  const localized = await ev("(() => { const label=[...document.querySelectorAll('.info-grid dt')]" +
    ".find(item=>item.textContent==='OpenAlex citation count');" +
    "return {language:document.documentElement.lang, encoding:document.characterSet, citations:label?.nextElementSibling.textContent}; })()");
  assert.deepEqual(localized, {language:"en", encoding:"UTF-8", citations:expectedCitationCount});
  await visit(paperRoute, ".paper-layout");
  assert.equal(await text(".research-heading h1"), recordedPaper.paper.label);
  await target.call("Emulation.setLocaleOverride", {locale:""});
  check("English UI and count formatting remain stable under a German browser locale and preserve the paper title");

  const extraction = [];
  for (let i = 0; i < 7; i++) {
    const view = await json("neighborhood", bootstrap.default);
    extraction.push(view.elapsed_ms);
    assert.equal(view.nodes.length, initialNodes);
  }
  assert.ok(renders.length >= 13, "expected real graph rendering measurements");
  assert.deepEqual(exceptions, []);
  assert.deepEqual(consoleErrors, []);
  const externalRequests = [...requestUrls].filter(request => {
    const url = new URL(request);
    return url.origin !== new URL(base).origin && !["about:", "blob:", "data:"].includes(url.protocol);
  });
  assert.ok(requestUrls.size > 0);
  assert.deepEqual(externalRequests, []);
  check("Page resources and API traffic stayed on loopback");
  const median = values => [...values].sort((a, b) => a - b)[Math.floor(values.length / 2)];
  const report = {browser: version.Browser, viewport_device_scale: 1, tests_passed: tests.length, tests,
    initial_nodes: initialNodes, initial_relationships: initialEdges, medium_neighborhood: medium,
    largest_neighborhood: {...larger, ...dense}, screenshots, exceptions, consoleErrors,
    network: {unique_urls: requestUrls.size, external_requests: externalRequests},
    performance: {extraction_samples_ms: extraction, extraction_median_ms: median(extraction),
      initial_render_ms: renders[0].duration, browser_render_samples: renders,
      force_solver_samples: forces, dense_semantic_render_ms: dense.renderMs, dense_force_render_ms: denseForceRender,
      browser_render_median_ms: median(renders.map(sample => sample.duration)),
      reconcile_median_ms: median(renders.filter(sample => sample.mode === "reconcile").map(sample => sample.duration)),
      conditions: "Loopback, seven warm default extractions and one desktop Chromium page. Browser samples span model updates through layout and viewport fitting, when invoked. Animated layouts are included in the mixed median."}};
  await writeFile(path.join(output, "browser-verification.json"), JSON.stringify(report, null, 2) + "\n");
  console.log(JSON.stringify(report, null, 2));
  }
  if (auditMode) {
    const {runInteractiveAudit} = await import("./verify_interactive_audit.mjs");
    await runInteractiveAudit({base, output, mode: process.argv[4], target, control, ev, click, clickAt, key, waitFor,
      json, viewport, pressTheme, text, ready, exceptions, consoleErrors, requestUrls, networkFailures,
      downloads, downloadRecords, browser: version.Browser});
  } else if (libraryMode) {
    const {verifyLibrary} = await import("./verify_research_library.mjs");
    await verifyLibrary({base, output, target, control, ev, clickAt, key, waitFor, json, viewport, pressTheme, text, screenshot,
      assertHeader, exceptions, consoleErrors, requestUrls, screenshots, browser:version.Browser});
  } else if (process.argv[4] === "footer") await verifyFooter();
  else await verifyExplorer();
} finally {
  if (control) await control.call("Browser.close").catch(() => {});
  target?.close();
  control?.close();
  browser.kill();
  await sleep(400);
  const temporaryRoot = await realpath(tmpdir());
  const verified = await realpath(temporary);
  if (path.dirname(verified) === temporaryRoot && path.basename(verified).startsWith("papergraph-browser-")) {
    await rm(verified, {recursive: true, force: true, maxRetries: 3, retryDelay: 150}).catch(() => {});
  }
}
