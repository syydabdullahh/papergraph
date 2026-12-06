import {api, entityName, h, relationshipName, typeName} from "./components.js";
import {graphLink, linkTo} from "./links.js";
import {number, pageHead, startResearch} from "./research.js";

function chart(title, caption, rows, {limit, tone = "violet", id} = {}) {
  const shown = limit ? rows.slice(0, limit) : rows;
  const max = Math.max(1, ...shown.map(row => row.count));
  const list = h("ol", {class: "chart-list", "aria-label": title, "data-chart": id, "data-tone": tone}, shown.map(row =>
    h("li", {title: `${row.label} · ${number.format(row.count)}`},
      row.href ? h("a", {href: row.href}, row.label) : h("span", {}, row.label),
      h("div", {class: "chart-track", "aria-hidden": "true"}, h("i", {style: `--fraction:${row.count / max * 100}%`})),
      h("strong", {}, number.format(row.count)))));
  return h("section", {class: "analysis-panel"}, h("h2", {}, title), h("p", {class: "muted"}, caption),
    shown.length ? list : h("p", {class: "research-empty"}, "No records are available for this measure."));
}

function entityRows(rows) {
  return rows.map(row => ({label: entityName(row), count: row.count, href: graphLink(row)}));
}

function publicationChart(data) {
  const max = Math.max(1, ...data.years.map(item => item.count));
  return h("section", {class: "analysis-panel year-panel"}, h("h2", {}, "Publications by year"),
    h("p", {class: "muted"}, `Collected articles with a recorded publication year. ${number.format(data.unknown_year)} without a year.`),
    h("ol", {class: "year-chart", "aria-label": "Publications by year",
      style: `--years:${Math.max(1, data.years.length)};--years-per-row:${Math.max(1, Math.ceil(data.years.length / 2))}`}, data.years.map(({year, count}) => {
      const share = count / max * 100;
      return h("li", {title: `${year} · ${count} ${count === 1 ? "paper" : "papers"}`,
        style: `--fraction:${share}%;--bar-height:${share}px`}, h("span", {class: "year-label"}, year),
        h("span", {class: "year-bar", "aria-hidden": "true"}), h("strong", {}, count));
    })));
}

startResearch(async () => {
  const data = await api("analytics");
  const citationTotal = data.citations.collected + data.citations.external;
  const external = data.entities.find(item => item.name === "Work").count;
  const metrics = [["Collected research papers", data.collected], ["External works referenced", external],
    ["Direct citation links", citationTotal], ["Papers with verified method use", data.method_papers]];
  const ranked = {limit: 8};
  return [pageHead("Research Analytics", "Descriptive counts from the local OpenAlex collection. Participation and topic counts include each paper once per listed entity."),
    h("dl", {class: "research-metrics"}, metrics.map(([label, count]) => h("div", {}, h("dt", {}, label), h("dd", {}, number.format(count))))),
    h("div", {class: "analytics-grid"}, publicationChart(data), h("div", {class: "analysis-stack"},
      chart("Citation destinations", "Direct citation relationships from collected articles. Multiple papers can cite the same work.",
        [{label: "External works", count: data.citations.external}, {label: "Collected research papers", count: data.citations.collected}], {id: "citations"}),
      chart("Research method evidence", `${data.method_papers} of ${data.collected} papers have reviewed usage evidence. Each bar counts relationships.`,
        data.method_relationships.map(row => ({label: relationshipName(row.name), count: row.count,
          href: row.count ? linkTo("/evidence", {predicate: row.name}) : null})), {id: "methods"})),
      chart("Research topics", "Top 8 topics by the number of assigned papers. Papers can have several topics.", entityRows(data.topics), {...ranked, id: "topics"}),
      chart("Author participation", "Top 8 resolved authors by distinct papers with recorded credit.", entityRows(data.authors), {...ranked, id: "authors"}),
      chart("Institution participation", "Top 8 institutions by distinct papers with a recorded affiliation.", entityRows(data.institutions), {...ranked, id: "institutions"}),
      chart("Entity types", "Direct types in the enriched graph, including external works and graph schema categories.",
        data.entities.map(row => ({label: typeName(row.name, true), count: row.count})), {id: "entities"}),
      chart("Relationship types", "Directed, recorded relationships in the enriched graph.",
        data.relationships.map(row => ({label: relationshipName(row.name), count: row.count})), {id: "relationships"}))];
});
