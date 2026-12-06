import {abstractNotice, api, countLabel, entityName, evidenceCards, h, icon, webLink} from "./components.js";
import {evidenceLink, graphLink, linkTo, linkValue} from "./links.js";
import {entityAnchor, number, pageHead, startResearch} from "./research.js";

function records(items, empty) {
  return items.length ? h("ul", {class: "paper-records"}, items.map(item => h("li", {},
    h("div", {}, entityAnchor(item.entity), item.from && h("small", {class: "muted"}, "From descriptor: ", entityAnchor(item.from)),
      item.primary && h("small", {class: "muted"}, "Primary location"),
      item.published_location && h("small", {class: "muted"}, "Publication location recorded")),
    h("a", {class: "record-evidence", href: evidenceLink(item.edge), "aria-label": `Evidence for ${entityName(item.entity)}`}, "Evidence")))) :
    h("p", {class: "research-empty"}, empty);
}

function block(id, title, ...content) {
  return h("section", {class: "paper-section", id}, h("h2", {}, title), ...content);
}

function disclosures(title, items, message) {
  return h("details", {class: "paper-disclosure"}, h("summary", {}, title, h("span", {}, number.format(items.length))), records(items, message));
}

startResearch(async () => {
  const node = linkValue("node");
  if (!node) throw new Error("Choose a collected research paper from search or the Explorer.");
  const result = await api("profile", {node});
  const {paper, abstract, authorships, sources, topics, keywords, methods, mentions, descriptors, references, incoming, related} = result;
  const metadata = paper.metadata;
  document.title = `${entityName(paper)} · PaperGraph`;
  const summary = [metadata.publication_year ?? "Publication year unavailable",
    Number.isFinite(metadata.cited_by_count) ? countLabel(metadata.cited_by_count, "citation") + " in the OpenAlex snapshot" : "Citation count unavailable"];
  const actions = h("div", {class: "research-actions"}, h("a", {class: "research-button primary", href: graphLink(paper)}, "Explore graph", icon("arrow-right")),
    h("a", {class: "section-link", href: linkTo("/evidence", {node: paper.key})}, "Inspect provenance"));
  const sections = [["abstract", "Abstract"], ["authors", "Authors"], ["sources", "Publication sources"], ["concepts", "Topics and keywords"],
    ["methods", "Research methods"], ["citations", "Citations"], ["related", "Related research"], ["provenance", "Provenance"]];
  const authors = authorships.length ? h("ol", {class: "paper-records"}, authorships.map(item => h("li", {},
    h("div", {}, item.author ? entityAnchor(item.author) : entityName(item.credit),
      item.affiliations.length ? h("div", {class: "author-institutions"}, item.affiliations.map(row => h("span", {}, entityAnchor(row.entity),
        " · ", h("a", {class: "muted", href: evidenceLink(row.edge)}, "affiliation evidence")))) : h("small", {class: "muted"}, "Affiliation unavailable")),
    h("a", {class: "record-evidence", href: evidenceLink(item.credit_edge)}, "Authorship")))) : h("p", {class: "muted"}, "Authorship information unavailable.");
  return [pageHead(entityName(paper), summary.join(" · "), actions),
    h("div", {class: "paper-layout"}, h("article", {},
      block("abstract", "Abstract", abstract ? h("div", {}, h("p", {class: "abstract-text"}, abstract.text),
        h("details", {class: "advanced-details"}, h("summary", {}, "Abstract source"),
          h("p", {}, "Reconstructed from the OpenAlex abstract index in the original snapshot."),
          h("code", {}, `${abstract.path} ${abstract.locator}`), h("p", {}, h("code", {}, abstract.sha256)))) :
        h("p", {class: "research-empty"}, abstractNotice(result.abstract_status))),
      block("authors", "Authors and recorded affiliations", authors),
      block("sources", "Publication sources", records(sources, "Publication sources are unavailable."),
        h("p", {class: "research-actions"}, webLink(paper.key, "OpenAlex"), webLink(metadata.doi, "DOI") || h("span", {class: "muted"}, "DOI unavailable"))),
      block("concepts", "Topics and keywords", h("h3", {}, "Research topics"), records(topics, "Topics are unavailable."),
        disclosures("Keywords", keywords, "Keywords are unavailable.")),
      block("methods", "Research methods", h("h3", {}, "Verified method use"), records(methods, "Verified method use is unknown."),
        disclosures("Reviewed textual mentions", mentions, "No reviewed textual mentions are recorded."),
        disclosures("Descriptor mappings from topics or keywords", descriptors, "No reviewed descriptor mappings are recorded.")),
      block("citations", "Citation relationships", h("p", {class: "muted"}, "These are directed links in the local graph. OpenAlex’s citation count reflects its own snapshot coverage."),
        disclosures("Works this paper cites", references, "No outgoing citation links are recorded."),
        disclosures("Collected papers citing this work", incoming, "No citing papers are recorded in this collection.")),
      block("related", "Related research", h("p", {class: "muted"}, "Up to eight collected papers ranked by shared assigned topics."),
        related.length ? h("ul", {class: "paper-records"}, related.map(row => h("li", {}, h("div", {}, entityAnchor(row.paper),
          h("small", {class: "muted"}, row.topics.map(entityName).join(" · ")))))) : h("p", {class: "muted"}, "No shared-topic papers were found.")),
      block("provenance", "Provenance", evidenceCards(paper.evidence))),
    h("nav", {class: "paper-outline", "aria-label": "Paper sections"}, h("h2", {}, "On this page"),
      sections.map(([id, title]) => h("a", {href: "#" + id}, title))))];
});
