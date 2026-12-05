/* VeroMesh steward screen: Changes. Propose a change to a data product, see what it reaches
   (each effect certain or likely, with why) and whom it consults or informs, then follow it to
   approved and done. Plain JavaScript; uses the helpers in /common/vm.js and app.js. Every value
   from the API is written with textContent. */
"use strict";

const VMChanges = (() => {
  const c = { products: [], elements: {}, contracts: {}, fields: {}, ready: false };
  const TYPE_LABEL = { "data-products": "Data product", kpis: "KPI", objectives: "Objective", capabilities: "Capability", agents: "Agent", systems: "System" };

  async function load() {
    if (c.ready) return;
    const [products, elements, contracts, fields] = await Promise.all(
      ["data-products", "data-elements", "data-contracts", "contract-fields"].map((t) => api(`/api/v1/${t}`).catch(() => []))
    );
    c.products = products.slice().sort((a, b) => (a.name || a.id).localeCompare(b.name || b.id));
    for (const e of elements) c.elements[e.id] = e.name || e.id;
    for (const x of contracts) c.contracts[x.id] = x;
    for (const f of fields) c.fields[f.id] = f;
    const sel = $("#ch-product");
    sel.replaceChildren(...c.products.map((p) => new Option(p.name || p.id, p.id)));
    $("#ch-form").addEventListener("submit", (ev) => ev.preventDefault());
    sel.addEventListener("change", () => { fillElements(); list(); held(); $("#ch-impact").replaceChildren(); });
    $("#ch-preview").addEventListener("click", () => preview().catch((e) => say(e.message, "error")));
    $("#ch-propose").addEventListener("click", () => propose().catch((e) => say(e.message, "error")));
    c.ready = true;
    fillElements();
  }

  // The business data elements the chosen product holds, to say which the change touches.
  function fillElements() {
    const p = c.products.find((x) => x.id === $("#ch-product").value) || {};
    const ids = [].concat(p.containsDataElements || []);
    const box = $("#ch-elements");
    if (!ids.length) { box.replaceChildren(el("span", "meta", "This data product lists no data elements: the change is to the whole product.")); return; }
    box.replaceChildren(...ids.map((id) => {
      const l = el("label", "inline");
      const cb = el("input");
      cb.type = "checkbox";
      cb.value = id;
      l.title = "The change touches this business data element. With elements ticked, what depends on the whole product is only likely affected.";
      l.append(cb, document.createTextNode(` ${c.elements[id] || id}`));
      return l;
    }));
  }

  function body() {
    const summary = $("#ch-summary").value.trim();
    if (!summary) throw new Error("Say what changes, for example: rename invoice_amount to amount_gross.");
    const out = {
      dataProduct: $("#ch-product").value,
      summary,
      breaking: $("#ch-breaking").checked,
      elements: [...document.querySelectorAll("#ch-elements input:checked")].map((x) => x.value),
    };
    if (dev() && state.person) out.person = state.person;
    return out;
  }

  function badge(certainty) {
    const b = el("span", `kind ${certainty === "certain" ? "consult" : "pending"}`, certainty);
    b.title = certainty === "certain"
      ? "Every link on the way is attested by its owner (and, for given elements, the dependent is known to hold them)."
      : "A link on the way is not attested yet, or whether it uses the elements that change is not recorded.";
    return b;
  }

  function owners(title, rows, help) {
    const sec = el("div");
    const h = el("h3", null, `${title} (${rows.length})`);
    h.title = help;
    sec.append(h);
    if (!rows.length) { sec.append(el("p", "meta", "No one.")); return sec; }
    const ul = el("ul", "plain");
    for (const r of rows) {
      const li = el("li");
      li.append(el("b", null, r.roleName || r.role), document.createTextNode(` (${(r.people || []).map((p) => p.name).join(", ") || "no one fills it"}) `), badge(r.certainty));
      const why = el("ul", "meta");
      for (const w of [].concat(r.why || [])) why.append(el("li", null, w));
      li.append(why);
      ul.append(li);
    }
    sec.append(ul);
    return sec;
  }

  async function preview() {
    const plan = await api("/api/v1/changes/preview", { method: "POST", body: body() });
    const i = plan.impact;
    const parts = [el("p", "lead", `This change to ${i.dataProduct.name} reaches ${i.certain} thing${i.certain === 1 ? "" : "s"} for certain and ${i.likely} more likely.${body().breaking ? " It is breaking: the owners certain to be affected must approve before it goes ahead." : " It breaks nothing: everyone it reaches is informed."}`)];
    const t = el("table", "importance-table");
    const hr = el("tr");
    for (const h of ["What", "Name", "Certainty", "Why only likely"]) hr.append(el("th", null, h));
    t.append(hr);
    const rows = [];
    for (const [key, type] of [["downstream", "data-products"], ["kpis", "kpis"], ["objectives", "objectives"], ["capabilities", "capabilities"], ["agents", "agents"], ["systems", "systems"]]) {
      for (const x of i[key] || []) rows.push([type, x]);
    }
    for (const [type, x] of rows) {
      const tr = el("tr");
      const td = el("td");
      td.append(badge(x.certainty));
      tr.append(el("td", null, TYPE_LABEL[type] || type), el("td", null, x.name), td, el("td", "meta", (x.because || []).join("; ")));
      t.append(tr);
    }
    if (rows.length) parts.push(t);
    else parts.push(el("p", "meta", "Nothing downstream is recorded: only the product's own owners are told."));
    const grid = el("div", "two");
    grid.append(
      owners("Consulted: must approve", plan.consult, "Owners certain to be affected by a breaking change (an administrator's rule may add the likely ones)."),
      owners("Informed", plan.inform, "Owners told of the change; they need not answer.")
    );
    parts.push(grid);
    $("#ch-impact").replaceChildren(...parts);
  }

  async function propose() {
    const r = await api("/api/v1/changes", { method: "POST", body: body() });
    const st = r.status;
    say(st.status === "pending" ? `Proposed. Waiting for ${st.waitingFor.length} owner${st.waitingFor.length === 1 ? "" : "s"} to approve; they are told by email or Teams.` : "Proposed. It breaks nothing that needs an answer: the owners are informed and it may go ahead.", "ok");
    $("#ch-summary").value = "";
    $("#ch-impact").replaceChildren();
    list();
  }

  const STATUS = { pending: "Waiting for approval", approved: "Approved", allowed: "May go ahead", rejected: "Rejected", refused: "Refused" };

  async function list() {
    const box = $("#ch-list");
    let rows;
    try { rows = await api(`/api/v1/changes?dataProduct=${encodeURIComponent($("#ch-product").value)}`); } catch (e) { box.replaceChildren(el("div", "empty", e.message)); return; }
    if (!rows.length) { box.replaceChildren(el("div", "empty", "No changes proposed to this data product yet.")); return; }
    box.replaceChildren(...rows.map((r) => {
      const node = el("article", "card");
      const head = el("header");
      const st = r.status;
      head.append(el("span", `kind ${st.status === "rejected" ? "refuse" : st.status === "pending" ? "pending" : "consult"}`, STATUS[st.status] || st.status), el("h3", null, `${r.change.breaking ? "Breaking: " : ""}${r.change.summary}`));
      node.append(head);
      node.append(el("p", "meta", `proposed by ${r.proposer ? nameOf("people", r.proposer) : "a pipeline"} · ${when(r.at)} · reaches ${r.change.certain} certain, ${r.change.likely} likely${st.done ? ` · ${st.done === "done" ? "done" : "not done"}` : ""}`));
      if (st.waitingFor && st.waitingFor.length) node.append(el("p", null, `Waiting for: ${st.waitingFor.map((x) => nameOf("roles", x)).join(", ")}.`));
      for (const o of st.overrides || []) node.append(el("p", "meta", `${o.verdict === "approved" ? "Approved" : "Rejected"} by ${nameOf("people", o.by)}${o.role ? ` as ${nameOf("roles", o.role)}` : ""}${o.note ? `: ${o.note}` : ""}`));
      if (st.mayAct && !st.done && (r.proposer === state.person || state.steward)) {
        const row = el("div", "buttons");
        for (const [label, outcome] of [["It is done", "done"], ["Not done", "not_done"]]) {
          const b = el("button", outcome === "done" ? "primary" : "secondary", label);
          b.type = "button";
          b.title = "Record on the log whether the change was made.";
          b.addEventListener("click", async () => {
            try { await api(`/api/v1/decisions/${r.id}/outcome`, { method: "POST", body: { outcome } }); say("Recorded.", "ok"); list(); }
            catch (e) { say(e.message, "error"); }
          });
          row.append(b);
        }
        node.append(row);
      }
      return node;
    }));
  }

  // Schema changes to this product's contracts waiting for its owner (issue #145).
  async function held() {
    const box = $("#ch-held");
    const product = $("#ch-product").value;
    let rows = [];
    try { rows = await api("/api/v1/proposals"); } catch (_) { rows = []; }
    const mine = rows.filter((p) => {
      if (p.type === "data-contracts") return (c.contracts[p.id] || {}).dataProduct === product;
      if (p.type === "contract-fields") return (c.contracts[(c.fields[p.id] || {}).dataContract] || {}).dataProduct === product;
      return false;
    });
    $("#ch-held-head").hidden = !mine.length;
    box.replaceChildren(...mine.map((p) => {
      const li = el("li");
      const f = c.fields[p.id];
      li.append(el("b", null, f ? f.field : p.id), document.createTextNode(`: ${p.field} ${JSON.stringify(p.inForce)} → ${JSON.stringify(p.proposed)}, from ${p.source}; waiting for ${(p.attestBy || []).map((x) => nameOf("people", x)).join(", ") || "its owner"}.`));
      return li;
    }));
  }

  async function show() {
    try { await load(); } catch (e) { say(e.message, "error"); return; }
    list();
    held();
  }

  return { show };
})();
