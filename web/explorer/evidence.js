import {api, entityName, h, icon, keyText, relationshipName} from "./components.js";
import {Inspector} from "./inspector.js";
import {evidenceLink, linkTo, linkValue} from "./links.js";
import {pageHead, startResearch} from "./research.js";

const nodeEvidence = node => linkTo("/evidence", {node: node.key});

function reviewedLinks(examples, predicate, description) {
  const entries = examples.filter(entry => entry.edge[1] === predicate);
  return h("section", {class: "evidence-index-group"}, h("h3", {}, relationshipName(predicate)),
    h("p", {class: "muted"}, entries.length ? description : "No reviewed examples in this release."),
    entries.map(entry => h("a", {class: "evidence-index-link", href: evidenceLink(entry.edge)},
      h("strong", {}, entityName(entry.entity)), h("span", {}, entityName(entry.from)))));
}

startResearch(async snapshot => {
  const examples = await api("evidence");
  const edge = linkValue("edge"), node = linkValue("node"), proof = linkValue("proof");
  const predicate = linkValue("predicate");
  const container = h("section", {class: "research-evidence-detail surface", "aria-label": "Selected evidence"});
  const inspector = new Inspector(container, {select: item => location.assign(nodeEvidence(item)),
    async copy(value) {
      try { await navigator.clipboard.writeText(value); notice.textContent = "Copied to clipboard."; }
      catch { notice.textContent = "Clipboard unavailable. Select the identifier to copy it."; }
    }, highlight() {}, showDirection: true});
  const notice = h("p", {class: "muted", role: "status"});
  let back;
  if (proof) {
    const query = await api("query", proof);
    inspector.showQuery(query);
    back = h("a", {class: "research-button", href: linkTo("/queries", {scenario: query.query_id, run: proof})}, "Open result in Query Studio", icon("arrow-right"));
  } else {
    const matching = predicate === null ? examples.methods.find(item => item.edge[1] === "USES_METHOD") ?? examples.methods[0]
      : examples.methods.find(item => item.edge[1] === predicate);
    if (predicate !== null && !matching && !edge && !node) {
      throw new Error("No reviewed method evidence is available for this relationship.");
    }
    const selected = edge ?? (!node && matching?.edge);
    const record = await api("inspect", selected ? {edge: selected} : {node: node || snapshot.default.seed});
    inspector.show(record, "evidence");
    const card = container.querySelector(".evidence-card");
    if (card) card.open = true;
  }
  const citationQuery = snapshot.queries.find(query => query.id === "Q6");
  const sources = h("aside", {class: "evidence-index", "aria-label": "Evidence collection"},
    h("h2", {}, "Reviewed method evidence"),
    reviewedLinks(examples.methods, "USES_METHOD", "Reviewed evidence that the study used the method."),
    reviewedLinks(examples.methods, "MENTIONS_METHOD", "A reviewed passage refers to the method."),
    reviewedLinks(examples.methods, "DESCRIBES_METHOD", "A keyword or topic maps to an entry in the method vocabulary."),
    h("h2", {class: "index-heading"}, "Recorded facts and reasoning"),
    h("a", {class: "section-link", href: nodeEvidence({key: snapshot.default.seed})}, "OpenAlex paper record"),
    h("a", {class: "section-link", title: keyText(citationQuery.example.work),
      href: linkTo("/evidence", {proof: {query_id: "Q6", parameters: citationQuery.example, match_index: 0}})}, "Citation proof example"));
  return [pageHead("Evidence Inspector", "Inspect source records and reviewed evidence, or examine the recorded premises behind a query conclusion.", back),
    notice, h("div", {class: "evidence-workspace"}, sources, container)];
}, node => location.assign(nodeEvidence(node)));
