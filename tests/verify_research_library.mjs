import assert from "node:assert/strict";
import {writeFile} from "node:fs/promises";
import path from "node:path";

const q = JSON.stringify;
const ids = payload => payload.papers.map(paper => paper.key);
const paperRoute = (route, field, id) => route + "?" + new URLSearchParams({[field]: q(id)});

export async function verifyLibrary(t) {
  const {base, output, target, control, ev, clickAt, key, waitFor, json, viewport, pressTheme, text, screenshot,
    assertHeader, exceptions, consoleErrors, requestUrls, screenshots, browser} = t;
  const bootstrap = await json("bootstrap");
  const catalogue = await json("library/options");
  const rows = [];
  const cases = [];
  const opened = [];
  target.on("Page.windowOpen", event => opened.push(event.url));
  const enter = async () => {
    await target.call("Input.dispatchKeyEvent", {type:"keyDown",key:"Enter",code:"Enter",windowsVirtualKeyCode:13,text:"\r"});
    await target.call("Input.dispatchKeyEvent", {type:"keyUp",key:"Enter",code:"Enter",windowsVirtualKeyCode:13});
  };

  const click = async selector => {
    const point = await ev(`(() => {
      const node = document.querySelector(${q(selector)});
      if (!node) throw new Error("No control found");
      node.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"});
      for (const box of node.getClientRects()) for (const fraction of [.5,.25,.75]) {
        const x=box.left+box.width*fraction, y=box.top+box.height/2;
        if (node.contains(document.elementFromPoint(x,y))) return {x,y};
      }
      throw new Error("Control cannot be reached by pointer: " + ${q(selector)});
    })()`);
    await clickAt(point);
  };
  const state = property => ev("new URLSearchParams(location.search).get(" + q(property) + ")");
  const ready = () => ev("document.querySelector('#library-results')?.getAttribute('aria-busy') === 'false'");
  async function visit(route, selector) {
    await target.call("Page.navigate", {url: base+route});
    await waitFor(() => ev(`location.pathname+location.search === ${q(route)} && Boolean(document.querySelector(${q(selector)}))`), route, 9000);
    if (route.startsWith("/library")) await waitFor(ready, "library query settled", 9000);
  }
  async function expectView(parameters = {}) {
    const expected = await json("library", parameters);
    const count = expected.matching + " of " + expected.available + " collected papers " +
      (expected.matching === 1 ? "matches" : "match");
    await waitFor(async () => await ready() && await text("#library-status") === count &&
      q(await ev("[...document.querySelectorAll('.library-result')].map(row=>row.dataset.paperId)")) === q(ids(expected)),
    "expected library results", 7500);
    return expected;
  }
  const type = async term => {
    await click("#library-search");
    await target.call("Input.dispatchKeyEvent",{type:"keyDown",key:"a",code:"KeyA",modifiers:2,windowsVirtualKeyCode:65,commands:["selectAll"]});
    await target.call("Input.dispatchKeyEvent",{type:"keyUp",key:"a",code:"KeyA",modifiers:2,windowsVirtualKeyCode:65});
    await target.call("Input.insertText",{text:term});
    assert.equal(await ev("document.querySelector('#library-search').value"),term);
  };
  async function choose(selector, value) {
    const data=await ev(`(() => {const select=document.querySelector(${q(selector)});
      select.scrollIntoView({block:"center"}); select.focus();
      return {index:select.selectedIndex,values:[...select.options].map(option=>option.value)};})()`);
    const end=data.values.indexOf(String(value));
    assert.ok(end>=0, selector+" has expected option "+value);
    if (end!==data.index && end===data.values.length-1) await key("End");
    else if (end!==data.index && end===0) await key("Home");
    else for(let i=data.index;i!==end;i+=Math.sign(end-data.index)) await key(i<end?"ArrowDown":"ArrowUp");
    assert.equal(await ev("document.querySelector("+q(selector)+").value"),String(value));
  }
  async function filtersOpen() {
    if (!await ev("document.querySelector('.library-filters').open")) await click(".library-filters > summary");
    assert.equal(await ev("document.querySelector('.library-filters').open"),true);
  }
  async function record(page, name, expected, action) {
    const row={page,element:name,expected_behavior:expected,fixes_applied:[],retest_results:[]};
    try {
      row.actual_observed_behavior=await action();
      row.status="pass";
    } catch (error) {
      row.actual_observed_behavior=error.message;
      row.status="fail";
      console.error(page+" "+name+": "+error.message);
    }
    rows.push(row);
  }

  await viewport(1366,768);
  await record("Home","Browse Research Papers","Open all collected articles without entering a search",async()=>{
    await visit("/","#preview-graph canvas");
    await click(".home-browse");
    await waitFor(()=>ev("location.pathname === '/library'"),"library via Home CTA");
    const page=await expectView();
    assert.equal(page.available,bootstrap.graph_totals.collected);
    assert.equal(page.matching,page.available);
    assert.deepEqual(await ev("[...document.querySelectorAll('#primary-nav [aria-current=page]')].map(a=>a.textContent)"),["Research Library"]);
    return "Opened "+page.available+" collected articles and marked Research Library current";
  });
  await record("Home","Research Library navigation","Open the unfiltered Library from the shared navigation",async()=>{
    await visit("/","#preview-graph canvas");
    await click('#primary-nav a[href="/library"]');
    await expectView();
    assert.equal(await ev("location.pathname"),"/library");
    return "Shared navigation opened the complete collection";
  });
  for (const [index, topic] of (await json("analytics")).topics.slice(0,3).entries()) {
    await record("Home","Browse topic "+topic.label,"Open matching papers for the selected recorded topic",async()=>{
      await visit("/","#home-topics a");
      await click("#home-topics li:nth-child("+(index+1)+") a");
      await waitFor(async()=>await state("topic")===topic.key,"topic deep link");
      const page=await expectView({filters:{topic:topic.key}});
      assert.equal(page.matching,topic.count);
      return "Displayed "+page.matching+" papers for "+topic.label;
    });
  }

  await record("Research Library","Next page","Reach every collected article once with no search term",async()=>{
    await visit("/library","#library-results");
    const seen = new Set();
    const artifacts = [];
    let page = await expectView();
    while (true) {
      const visible=await ev(`[...document.querySelectorAll('.library-result')].map(row => ({
        id:row.dataset.paperId,title:row.querySelector('h2').textContent,authors:row.querySelector('.library-authors').textContent,
        metadata:row.querySelector('.library-metadata').textContent,abstract:row.querySelector('.library-abstract').textContent,
        details:row.querySelector('[data-action=details]').getAttribute('href'),graph:row.querySelector('[data-action=graph]').getAttribute('href'),
        original:row.querySelector('[data-action=original] a')?.href ?? null}))`);
      for (const [index, paper] of page.papers.entries()) {
        const displayed=visible[index];
        assert.ok(!seen.has(displayed.id), "duplicate paper "+displayed.id);
        seen.add(displayed.id);
        assert.equal(paper.kind,"ResearchPaper");
        assert.equal(displayed.title,paper.label);
        assert.equal(displayed.authors,paper.authors.map(author=>author.label || "Author name unavailable").join(", ") || "Authors unavailable");
        assert.equal(paper.abstract_preview,null);
        assert.equal(displayed.abstract,paper.abstract_status==="withheld" ?
          "Abstract withheld for redistribution." : "Abstract unavailable in the source snapshot.");
        assert.ok(displayed.metadata.includes(paper.publication_source || "Publication source unavailable"));
        assert.ok(displayed.metadata.includes(String(paper.publication_year ?? "Publication year unavailable")));
        assert.equal(displayed.details,paperRoute("/paper","node",displayed.id));
        assert.equal(displayed.graph,paperRoute("/graph","focus",displayed.id));
        assert.equal(displayed.original,paper.original_url ? new URL(paper.original_url).href:null);
        artifacts.push({id:paper.key,abstract_status:paper.abstract_status,original:displayed.original!==null});
      }
      if (page.page===page.pages) break;
      await click("#library-next");
      page=await expectView({page:page.page+1});
    }
    assert.equal(seen.size,bootstrap.graph_totals.collected);
    assert.equal(artifacts.filter(paper=>paper.abstract_status==="withheld").length,84);
    assert.equal(artifacts.filter(paper=>paper.abstract_status==="unavailable").length,16);
    assert.equal(await ev("document.querySelector('#library-next').disabled"),true);
    cases.push({name:"unfiltered browsing",available:page.available,pages:page.pages,unique:seen.size,papers:artifacts});
    return "Traversed "+page.pages+" pages, independently checking "+seen.size+" displayed records and their links";
  });
  await record("Research Library","Previous page","Return to the previous page, with the first-page boundary disabled",async()=>{
    let page=await expectView({page:10});
    await click("#library-prev");
    page=await expectView({page:page.page-1});
    assert.equal(await state("page"),String(page.page));
    await visit("/library","#library-results");
    await expectView();
    assert.equal(await ev("document.querySelector('#library-prev').disabled"),true);
    return "Previous returned to page 9 and is disabled on page 1";
  });

  for (const [kind, term] of [
    ["title","LEARNING models and bankrupt"],["topic","Corporate insolv"],["keyword","support vector mach"],
    ["author","FLAVIO barb"],["institution","uberlandia"],["publication year","2017"],
    ["DOI","10.1016/j.eswa.2017.04.006"],["method descriptor","logistic regres"],
  ]) await record("Research Library","Search by "+kind,"Submit a partial term and show the matching collected papers",async()=>{
    await visit("/library","#library-results");
    await type(term);
    if (kind==="title") await enter(); else await click(".library-search-form button");
    const found=await expectView({q:term});
    assert.ok(ids(found).includes(bootstrap.default.seed));
    if (kind==="method descriptor") {
      const labels=await ev("document.querySelector('.library-result').textContent");
      assert.ok(labels.includes("Method descriptors"));
      assert.ok(!labels.includes("Verified method use") && !labels.includes("Textual mentions"));
    }
    cases.push({name:"search by "+kind,term,matching:found.matching});
    return "Displayed "+found.matching+" matches, including the expected validated work";
  });

  for (const gesture of ["keyboard","pointer"]) await record("Research Library","Suggestions by "+gesture,
    "Select a snapshot suggestion and run the matching search",async()=>{
      await visit("/library","#library-results");
      await type("logistic regres");
      await waitFor(()=>ev("Boolean(document.querySelector('#library-suggestion-list button'))"),"matching suggestions");
      const category=await ev("[...document.querySelectorAll('#library-suggestion-list small')].map(item=>item.textContent)");
      assert.ok(category.includes("Method descriptor"));
      assert.ok(!category.includes("Verified method use") && !category.includes("Method mention"));
      const label=await text("#library-suggestion-list button strong");
      if (gesture==="keyboard") {
        await key("Escape");
        assert.equal(await ev("document.querySelector('#library-search').getAttribute('aria-expanded')"),"false");
        await type("logiStic reg");
        await waitFor(()=>ev("document.querySelector('#library-search').getAttribute('aria-expanded') === 'true' && !!document.querySelector('#library-suggestion-list button')"),"reopened suggestions");
        await key("ArrowDown");
        assert.ok(await ev("document.querySelector('#library-search').getAttribute('aria-activedescendant')"));
        await enter();
      } else await click("#library-suggestion-list button");
      const found=await expectView({q:label});
      assert.equal(await state("q"),label);
      assert.ok(found.matching>0);
      return "Selected "+label+" and showed "+found.matching+" matches";
    });

  const filterCases=[
    ...Object.entries(catalogue.facets).filter(([,items])=>items.length).map(([name,items])=>[name,items[0].value,items[0].count]),
    ["year_from",catalogue.years.at(-1)],["year_to",catalogue.years.at(-1)],
    ["abstract","available",0],["abstract","unavailable",16],["abstract","withheld",84],
  ];
  assert.deepEqual(catalogue.facets.method,[]);
  for (const [name,value,count] of filterCases) await record("Research Library",name+" filter"+(name==="abstract"?" "+value:""),
    "Apply the filter and display its authoritative result count",async()=>{
      await visit("/library","#library-results");
      await filtersOpen();
      await choose("#library-"+name,value);
      const found=await expectView({filters:{[name]:value}});
      if (count!=null) assert.equal(found.matching,count);
      assert.equal(await state(name),String(value));
      cases.push({name:"filter "+name,value,matching:found.matching});
      return "Displayed "+found.matching+" matching collected papers";
    });

  await record("Research Library","Combined filters and clear filters","Intersect two compatible filters and reset them together",async()=>{
    await visit("/library","#library-results");
    await filtersOpen();
    const topic=catalogue.facets.topic[0].value;
    const topicResult=await json("library",{filters:{topic}});
    const availability=topicResult.papers[0].abstract_status;
    await choose("#library-topic",topic);
    await choose("#library-abstract",availability);
    const result=await expectView({filters:{topic,abstract:availability}});
    assert.ok(result.matching>0 && result.matching<=topicResult.matching);
    await click("#library-clear");
    const clear=await expectView();
    assert.equal(clear.matching,catalogue.available);
    assert.equal(await state("topic"),null);
    assert.equal(await ev("document.querySelector('#library-clear').disabled"),true);
    cases.push({name:"combined filters",filtered:result.matching,cleared:clear.matching});
    return "Combined filters kept "+result.matching+" results. Clearing restored "+clear.matching;
  });

  await visit("/library","#library-results");
  for (const sort of ["least-cited","newest","oldest","title-asc","title-desc","most-cited"]) {
    await record("Research Library","Sort "+sort,"Apply the selected sort and preserve the collection size",async()=>{
      await choose("#library-sort",sort);
      const found=await expectView({sort});
      assert.equal(found.matching,catalogue.available);
      cases.push({name:"sort "+sort,first:found.papers[0].key,matching:found.matching});
      return "Displayed the expected order starting with "+found.papers[0].key;
    });
  }

  await record("Research Library","Empty results and recovery","Show zero matches and recover with a new search",async()=>{
    await type("unmatched-52-2-no-collected-paper");
    await click(".library-search-form button");
    const noMatch=await expectView({q:"unmatched-52-2-no-collected-paper"});
    assert.equal(noMatch.matching,0);
    assert.match(await text("#library-empty"),/No matching papers/u);
    assert.equal(await ev("document.querySelector('.library-pagination').hidden"),true);
    await type("bankruptcy");
    await enter();
    const found=await expectView({q:"bankruptcy"});
    assert.ok(found.matching);
    return "Displayed the empty state, hid pagination and recovered with "+found.matching+" matches";
  });

  await record("Research Library","View Paper Details and browser history",
    "Open the exact profile and restore search, filters, sort and page via Back and Forward",async()=>{
      await visit("/library","#library-results");
      await type("machine learning");
      await enter();
      await expectView({q:"machine learning"});
      await choose("#library-sort","oldest");
      await expectView({q:"machine learning",sort:"oldest"});
      await filtersOpen();
      const year=catalogue.years.at(-1);
      await choose("#library-year_from",year);
      const parameters={q:"machine learning",sort:"oldest",filters:{year_from:year}};
      const first=await expectView(parameters);
      assert.ok(first.pages>=2);
      await click("#library-next");
      const second=await expectView({...parameters,page:2});
      const origin=await ev("location.pathname + location.search");
      const firstPaper=second.papers[0];
      await click('[data-action="details"]');
      await waitFor(() => ev("location.pathname+location.search").then(value=>value===paperRoute("/paper","node",firstPaper.key)), "selected profile route");
      await waitFor(async()=>await text(".research-heading h1")===firstPaper.label,"correct paper heading");
      await ev("history.back(); true");
      await waitFor(() => ev("location.pathname+location.search").then(value=>value===origin),"restored discovery URL");
      await expectView({...parameters,page:2});
      assert.equal(await ev("document.querySelector('#library-search').value"),parameters.q);
      assert.equal(await ev("document.querySelector('#library-sort').value"),parameters.sort);
      assert.equal(await ev("document.querySelector('#library-year_from').value"),String(year));
      await ev("history.forward(); true");
      await waitFor(async()=>await ev("location.pathname")==="/paper" && await text(".research-heading h1")===firstPaper.label,"Forward returned to paper");
      return "Opened "+firstPaper.label+"; Back restored the 2nd results page and Forward reopened the exact profile";
    });
  await record("Research Library","Explore Knowledge Graph","Open the existing Explorer at the selected paper",async()=>{
    await visit("/library","#library-results");
    const page=await expectView();
    const paper=page.papers[0];
    await click('[data-action="graph"]');
    await waitFor(() => ev("location.pathname+location.search").then(value=>value===paperRoute("/graph","focus",paper.key)), "focused Explorer URL");
    await waitFor(async()=>await text("#inspector-name")===paper.label,"the same work in Explorer");
    assert.equal(await text(".canonical code"),paper.key);
    return "Explorer and Inspector opened "+paper.key;
  });
  await record("Research Library","Open Original Paper","Open the recorded paper URL in a separate tab with an internet requirement",async()=>{
    await visit("/library","#library-results");
    const first=await ev("document.querySelector('.library-result:has([data-action=original])').dataset.paperId");
    const paper=(await expectView()).papers.find(item=>item.key===first);
    const selector=".library-result[data-paper-id="+q(first)+"] [data-action=original] a";
    assert.match(await text(".library-result[data-paper-id="+q(first)+"] [data-action=original]"),/Internet required/u);
    const before=new Set((await control.call("Target.getTargets")).targetInfos.map(info=>info.targetId));
    await click(selector);
    const destination=new URL(paper.original_url).href;
    await waitFor(()=>opened.includes(destination),"destination requested by Chromium",4500);
    const close=(await control.call("Target.getTargets")).targetInfos.filter(info=>info.type==="page"&&!before.has(info.targetId));
    for(const info of close) await control.call("Target.closeTarget",{targetId:info.targetId});
    return "Chromium opened the recorded destination "+destination+" with external name resolution disabled";
  });
  await record("Research Library","Invalid year range recovery","Explain an inverted range and clear it without leaving the library",async()=>{
    await visit("/library","#library-results");
    await filtersOpen();
    await choose("#library-year_from",catalogue.years[0]);
    await choose("#library-year_to",catalogue.years.at(-1));
    await waitFor(()=>ev("document.querySelector('#library-error').hidden === false"),"year range error");
    assert.match(await text("#library-error"),/starting year first/u);
    await click("#library-clear");
    await expectView();
    assert.equal(await ev("document.querySelector('#library-error').hidden"),true);
    return "Displayed the year range error, then restored the full collection";
  });

  for (const [width,height] of [[1280,720],[1366,768],[1920,1080],[2560,1440],[768,1024],[390,844]]) {
    await viewport(width,height);
    for (const theme of ["light","dark"]) await record("Research Library",width+"×"+height+" "+theme+" layout and theme",
      "Switch the shared theme and keep navigation, controls, and titles within the viewport",async()=>{
        await visit("/library","#library-results");
        await pressTheme(theme);
        await assertHeader();
        const layout=await ev(`(() => {
          const selectors=[".research-heading",".library-search-form",".library-filters",".library-toolbar",".library-results"];
          const width=document.documentElement.clientWidth;
          const bounds=selectors.map(selector=>{
            const box=document.querySelector(selector).getBoundingClientRect();
            return [selector,box.left,box.right];
          });
          const measure=document.createElement("canvas").getContext("2d");
          const hints=["#library-search","#entity-search"].map(selector=>{
            const field=document.querySelector(selector), style=getComputedStyle(field);
            measure.font=style.fontSize+" "+style.fontFamily;
            return measure.measureText(field.placeholder).width <= field.clientWidth + 1;
          });
          return {width,scroll:document.documentElement.scrollWidth,bounds,hints};
        })()`);
        assert.ok(layout.scroll===layout.width && layout.bounds.every(([,left,right])=>left>=-1 && right<=layout.width+1) &&
          layout.hints.every(Boolean),
          JSON.stringify(layout));
        const mode=width>=1000?"desktop":width>=600?"tablet":"mobile";
        await screenshot("library-"+mode+"-"+width+"x"+height+"-"+theme+".png");
        return "Rendered without horizontal overflow and captured "+theme+" theme";
      });
  }
  await record("Research Library","Responsive navigation breakpoint","Keep the new navigation link available without crowding the shared search",async()=>{
    for (const width of [1201,1260,1261]) {
      await viewport(width,800);
      await visit("/library","#library-results");
      await assertHeader();
      assert.equal(await ev("document.querySelector('#nav-toggle').checkVisibility()"),width<=1260);
    }
    return "Verified compact navigation at 1201 and 1260 pixels and full navigation at 1261 pixels";
  });
  await viewport(390,844);
  await record("Research Library","Mobile filter disclosure","Expand, use a native filter, and collapse the compact filter panel",async()=>{
    await visit("/library","#library-results");
    assert.equal(await ev("document.querySelector('.library-filters').open"),false);
    await filtersOpen();
    await choose("#library-abstract","withheld");
    await expectView({filters:{abstract:"withheld"}});
    await click(".library-filters > summary");
    assert.equal(await ev("document.querySelector('.library-filters').open"),false);
    return "Expanded filters on mobile, applied Abstract availability and collapsed the panel";
  });
  await record("Home","Mobile navigation to Research Library","Expand mobile navigation and choose the library",async()=>{
    await visit("/","#preview-graph canvas");
    await click("#nav-toggle");
    assert.equal(await ev("document.querySelector('#nav-toggle').getAttribute('aria-expanded')"),"true");
    await click('#primary-nav a[href="/library"]');
    await expectView();
    assert.equal(await ev("location.pathname"),"/library");
    return "Mobile navigation opened the full collection";
  });
  await record("Research Library","Mobile search and open profile","Search typed text from the compact layout and open the matching profile",async()=>{
    await visit("/library","#library-results");
    await type("bankruptcy");
    await click(".library-search-form button");
    const found=await expectView({q:"bankruptcy"});
    assert.ok(found.matching);
    await click('[data-action="details"]');
    const expected=found.papers[0];
    await waitFor(async()=>await ev("location.pathname")==="/paper" && await text(".research-heading h1")===expected.label,
      "correct compact profile");
    return "Mobile search opened "+expected.label;
  });

  const nonLocal = [...requestUrls].filter(url=> !url.startsWith(base+"/") && !/^(about|blob|data):/u.test(url));
  const counts={discovered:rows.length,tested:rows.length,passed:rows.filter(row=>row.status==="pass").length,
    failed:rows.filter(row=>row.status==="fail").length,not_tested:0};
  const report={browser,counts,exceptions,console_errors:consoleErrors,non_local_page_requests:nonLocal,screenshots,
    elements:rows,scope:"Every new control type was activated. All 100 loaded paper previews and their rendered actions were checked against the validated results. Route transitions were exercised on selected previews.",
    limitations:["External URLs were sent to new browser tabs with external DNS disabled. Publisher availability and full-text access were outside offline verification."]};
  await writeFile(path.join(output,"interactive-functionality-audit.json"),JSON.stringify(report,null,2)+"\n");
  await writeFile(path.join(output,"discovery-validation.json"),JSON.stringify({browser,counts,cases,
    snapshot_counts:bootstrap.graph_totals, non_local_page_requests:nonLocal},null,2)+"\n");
  console.log(JSON.stringify(counts));
  assert.equal(counts.failed,0);
  assert.deepEqual(exceptions,[]);
  assert.deepEqual(consoleErrors,[]);
  assert.deepEqual(nonLocal,[]);
}

