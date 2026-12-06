import {api, countLabel, entityName, evidenceCards, h, icon, keyText, metricList, nodeList, number, pretty,
  relationshipName, symbol, typeName, webLink} from "./components.js";
import {entityLink, evidenceLink} from "./links.js";

const methodNotes = {
  DESCRIBES_METHOD: "Descriptor mapping from a keyword or topic.",
  MENTIONS_METHOD: "Accepted textual mention.",
  USES_METHOD: "Reviewed evidence that the study used the method.",
  HAS_AFFILIATION: "This affiliation was recorded for this authorship.",
  HAS_SOURCE: "The source is listed in the paper’s publication metadata.",
};

const conclusionNames = {
  R1: "Superclass ancestry", R2: "Inherited category membership", R3: "Broader research concept",
  R4: "Indexed under a broader concept", R5: "Credited author", R6: "Citation reachability",
  R7: "Institution represented on the paper", R8: "Shared authorship", R9: "Shared direct reference",
};

export class Inspector {
  constructor(container, actions) {
    this.container = container;
    this.actions = actions;
    this.tab = "overview";
    this.record = null;
    this.query = null;
  }

  show(record, tab = "overview") {
    this.record = record;
    this.tab = tab;
    this.render();
    this.container.scrollTop = 0;
  }

  showQuery(query) {
    this.query = query;
    this.record = null;
    this.path = 0;
    this.step = 0;
    this.tab = query?.witness ? "reasoning" : "overview";
    this.render();
    this.container.scrollTop = 0;
  }

  tabs() {
    const choices = [];
    if (this.record) {
      choices.push(["overview", "Overview"]);
      if (this.record.connections) choices.push(["connections", `Links (${number.format(this.record.connection_count)})`]);
      choices.push(["evidence", `Evidence (${number.format(this.record.evidence_count)})`]);
    }
    if (this.query?.witness) choices.push(["reasoning", "Reasoning"]);
    return h("div", {class: "tabs inspector-tabs", role: "group", "aria-label": "Inspector views"},
      choices.map(([key, label]) => h("button", {type: "button", class: "tab", "aria-pressed": String(this.tab === key),
        click: () => {
          this.tab = key;
          this.render();
          this.container.querySelector('.inspector-tabs [aria-pressed="true"]')?.focus({preventScroll: true});
        }}, label)));
  }

  heading(record) {
    const entity = record.type === "entity";
    const name = entity ? entityName(record) : relationshipName(record.predicate);
    const badge = entity ? typeName(record.kind) : ({
      USES_METHOD: "Verified method use", MENTIONS_METHOD: "Textual mention", DESCRIBES_METHOD: "Descriptor mapping",
    })[record.predicate] || "Recorded relationship";
    const id = keyText(record.key);
    const copy = h("button", {class: "icon-button", title: "Copy canonical identifier", "aria-label": "Copy canonical identifier",
      click: () => this.actions.copy(id)}, icon("copy"));
    const root = entity && this.actions.expand ? h("button", {class: "secondary-button wide", id: "expand", type: "button",
      click: () => this.actions.expand(record)}, icon("plus"), "Expand connections") : null;
    const full = entity && record.kind === "ResearchPaper" ? h("a", {class: "section-link", href: entityLink(record)},
      "Read full paper profile", icon("arrow-right")) : !entity && this.actions.expand ?
      h("a", {class: "section-link", href: evidenceLink(record.key)}, "Open Evidence Inspector", icon("arrow-right")) : null;
    return h("section", {class: "nameplate"}, h("span", {class: "badge"}, entity ? symbol(record.kind) : icon("route"), badge),
      h("h3", {id: "inspector-name"}, name),
      full, root, h("details", {class: "advanced-details"}, h("summary", {}, "Advanced details"),
        h("div", {class: "canonical", title: id}, h("code", {}, id), copy),
        h("pre", {}, JSON.stringify(record.metadata, null, 2))));
  }

  overview(record) {
    if (record.type === "relationship") {
      return h("section", {class: "panel-section"}, h("h3", {}, "Endpoints"),
        nodeList([record.from], this.actions.select, "Source"),
        nodeList([record.to], this.actions.select, "Target"),
        methodNotes[record.predicate] && h("p", {class: "muted"}, methodNotes[record.predicate]));
    }
    const meta = record.metadata;
    const info = [["Evidence records", record.evidence_count]];
    if (record.kind === "ResearchPaper") {
      const doi = webLink(meta.doi, "Open DOI");
      if (doi) doi.setAttribute("aria-label", "Open DOI " + meta.doi);
      const copy = h("button", {class: "icon-button", title: "Copy DOI", "aria-label": "Copy DOI",
        click: () => this.actions.copy(meta.doi, "DOI")}, icon("copy"));
      info.push(["Publication year", keyText(meta.publication_year)], ["OpenAlex citation count", meta.cited_by_count],
        ["DOI", doi ? h("span", {class: "doi-control"}, doi, copy) : "DOI unavailable"]);
    }
    const usage = record.kind === "ResearchPaper" && (record.connections.some(group => group.predicate === "USES_METHOD") ?
      "See Links for verified method use." : "Verified method use is unknown.");
    return [
      h("section", {class: "panel-section"}, h("h3", {}, "Details"), metricList(info),
        record.role === "external_stub" && h("p", {class: "muted"}, "The collection records citations to this work. Its outgoing references and publication details are unavailable.")),
      h("section", {class: "panel-section"}, h("h3", {}, "Connections"),
        usage && h("p", {class: "muted"}, usage),
        h("button", {type: "button", class: "connection-entry", click: () => { this.tab = "connections"; this.render(); }},
          h("span", {}, `Browse ${countLabel(record.connection_count, "relationship")}`), icon("arrow-right"))),
    ];
  }

  connections(record) {
    const groups = record.connections.map((group, index) => {
      let nextOffset = group.next_offset;
      const list = nodeList(group.neighbors, this.actions.select);
      const status = h("p", {class: "muted connection-status", role: "status"});
      const more = h("button", {type: "button", class: "secondary-button", hidden: nextOffset === null});
      const update = () => {
        status.textContent = `${number.format(list.children.length)} of ${number.format(group.count)} shown`;
        more.hidden = nextOffset === null;
        more.textContent = `Show ${Math.min(24, group.count - list.children.length)} more`;
      };
      more.addEventListener("click", async () => {
        more.disabled = true;
        try {
          const page = await api("connections", {node: record.key, predicate: group.predicate,
            direction: group.direction, offset: nextOffset});
          list.append(...nodeList(page.neighbors, this.actions.select).children);
          nextOffset = page.next_offset;
          update();
        } catch (error) {
          status.textContent = error.message;
        } finally {
          more.disabled = false;
        }
      });
      update();
      return h("details", {class: "connection-group", open: index === 0, "data-predicate": group.predicate,
        "data-direction": group.direction}, h("summary", {}, icon("chevron-right"), h("span", {}, relationshipName(group.predicate),
        h("small", {}, group.direction === "out" ? "Outgoing" : "Incoming")), h("strong", {}, number.format(group.count))),
      list, h("div", {class: "connection-footer"}, status, more));
    });
    return h("section", {class: "panel-section links-section"}, h("header", {class: "section-heading"},
      h("h3", {}, "Connections"), h("span", {class: "count-label"}, number.format(record.connection_count))),
    groups.length ? groups : h("p", {class: "muted"}, "No asserted connections are available."));
  }

  reasoning() {
    const {query_id, witness, provenance, entities, selected} = this.query;
    const catalog = new Map(entities.map(entity => [keyText(entity.id), entity]));
    const label = key => {
      const entity = catalog.get(keyText(key));
      return entityName(entity);
    };
    const paths = witness.paths;
    const path = paths[this.path];
    if (!path) return h("section", {class: "panel-section"}, h("p", {}, "No relationship path is available for this result."));
    const step = path.steps[this.step];
    const edgeIds = path.steps.map(fact => JSON.stringify([fact.source, fact.predicate, fact.target]));
    this.actions.highlight(edgeIds, edgeIds[this.step]);
    const renderWithFocus = selector => {
      this.render();
      (this.container.querySelector(selector) ||
        this.container.querySelector('.reason-step[aria-current="step"]'))?.focus({preventScroll: true});
    };
    const pathSelect = h("select", {"aria-label": "Proof path", change: event => {
      this.path = Number(event.target.value); this.step = 0; renderWithFocus('select[aria-label="Proof path"]');
    }}, paths.map((item, index) => h("option", {value: index, selected: index === this.path},
      `${pretty(item.role)} · ${countLabel(item.hop_count, "step")}`)));
    const move = (delta, event) => {
      this.step += delta;
      renderWithFocus("#" + event.currentTarget.id + ":enabled");
    };
    const text = fact => `${label(fact.source)} → ${label(fact.target)}`;
    const traversal = fact => fact.direction === "reverse" ? `${label(fact.target)} → ${label(fact.source)}` : text(fact);
    const rules = witness.inferences.map(inference => {
      const proofs = [...inference.proofs, ...inference.alternative_proofs].map((proof, index) => {
        const references = proof.premises.flatMap(fact => fact.evidence);
        const records = Object.fromEntries(references.map(ref => [ref, provenance[ref]]));
        return h("details", {}, h("summary", {},
          `${index < inference.proofs.length ? "Proof" : "Alternative proof"} · ${countLabel(proof.hop_count, "step")}`),
        proof.premises.map(fact => h("p", {}, relationshipName(fact.predicate), " · ", text(fact))), evidenceCards(records));
      });
      return h("details", {class: "evidence-card rule-card"}, h("summary", {}, icon("chevron-right"),
        h("span", {}, h("strong", {}, inference.rule_id), h("small", {}, conclusionNames[inference.rule_id]))),
        h("p", {}, h("strong", {}, "Verified conclusion"), h("br"),
          `${conclusionNames[inference.rule_id]} · ${inference.arguments.map(label).join(" · ")}`),
        inference.limitations.map(note => h("p", {class: "muted"}, note)), proofs);
    });
    return [
      h("section", {class: "nameplate"}, h("div", {class: "proof-badges"},
        h("span", {class: "badge"}, `${query_id} · result ${selected + 1}`),
        [...new Set(witness.inferences.map(inference => inference.rule_id))].map(rule => h("span", {class: "badge rule-badge"}, rule))),
        h("h3", {id: "inspector-name"}, "Reasoning path"), pathSelect,
        witness.usage_status && h("p", {class: "muted"}, "Method use · " + pretty(witness.usage_status))),
      h("section", {class: "panel-section"}, h("h3", {}, "Traversal"),
        h("div", {class: "path-controls"},
          h("button", {class: "icon-button", id: "previous-step", disabled: this.step === 0,
            "aria-label": "Previous proof step", click: event => move(-1, event)}, icon("chevron-left")),
          h("output", {id: "path-position"}, `Step ${this.step + 1} of ${path.hop_count}`),
          h("button", {class: "icon-button", id: "next-step", disabled: this.step >= path.steps.length - 1,
            "aria-label": "Next proof step", click: event => move(1, event)}, icon("chevron-right"))),
        h("ol", {class: "timeline"}, path.steps.map((fact, index) => h("li", {},
          h("button", {class: "reason-step" + (index === this.step ? " active" : ""),
            "aria-current": index === this.step ? "step" : null,
            click: () => { this.step = index; renderWithFocus('.reason-step[aria-current="step"]'); }},
          h("span", {class: "timeline-number"}, String(index + 1)),
          h("span", {class: "step-body"}, h("strong", {}, relationshipName(fact.predicate)),
            h("small", {class: "step-direction"}, icon(fact.direction === "reverse" ? "arrow-left" : "arrow-right"),
              fact.direction === "reverse" ? "Reverse traversal of recorded relationship" : "Recorded relationship"), h("span", {}, traversal(fact))))))),
        evidenceCards(Object.fromEntries(step.evidence.map(ref => [ref, provenance[ref]])))),
      h("section", {class: "panel-section"}, h("h3", {}, "Inference"),
        rules.length ? rules : h("p", {class: "muted"}, "Recorded relationships directly support this result.")),
    ];
  }

  render() {
    const record = this.record;
    if (!record && !this.query?.witness) {
      this.container.replaceChildren(h("p", {class: "muted panel-section"},
        "Select an entity or relationship to inspect its evidence."));
      return;
    }
    if (this.tab === "reasoning") {
      this.container.replaceChildren(this.tabs(), ...[this.reasoning()].flat());
      return;
    }
    const elements = [this.heading(record)];
    if (this.actions.showDirection && record.type === "relationship") {
      elements.push(h("p", {class: "evidence-direction muted"}, entityName(record.from), " → ", entityName(record.to)));
    }
    elements.push(this.tabs());
    if (this.tab === "connections") elements.push(this.connections(record));
    else if (this.tab === "evidence") {
      elements.push(h("section", {class: "panel-section"}, h("h3", {}, "Supporting evidence"), evidenceCards(record.evidence)));
    } else elements.push(...[this.overview(record)].flat());
    this.container.replaceChildren(...elements);
  }
}
