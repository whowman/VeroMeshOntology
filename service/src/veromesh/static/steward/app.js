/* VeroMesh steward screen. Plain JavaScript, no build step; sign-in, the API helper and the
   licence banner are in /common/vm.js. Every value from the API is written with textContent. */
"use strict";

Object.assign(state, { me: null, person: null, roles: [], steward: false, admin: false, names: {} });

const withPerson = (path) => (dev() && state.person ? path + (path.includes("?") ? "&" : "?") + "person=" + encodeURIComponent(state.person) : path);

// ------------------------------------------------------------------ names

async function loadNames() {
  const types = ["actions", "agents", "people", "roles"];
  const lists = await Promise.all(types.map((t) => api(`/api/v1/${t}`).catch(() => [])));
  types.forEach((t, i) => { for (const e of lists[i]) state.names[`${t}:${e.id}`] = e.name || e.id; });
}
const nameOf = (type, id) => (id ? state.names[`${type}:${id}`] || id : "");
const money = (amount, cur) => (amount ? `${Number(amount).toLocaleString()} ${cur || ""}`.trim() : "");

// ------------------------------------------------------------------ waiting for you

const ASK = {
  answer: { label: "Your answer", buttons: [["Approve", "approved", "primary"], ["Reject", "rejected", "danger"]] },
  escalation: { label: "Above the limit", buttons: [["Approve", "approved", "primary"]] },
  stop: { label: "Allowed", buttons: [["Stop", "rejected", "danger"]] },
};

async function showInbox() {
  const box = $("#inbox");
  box.replaceChildren(el("p", "lead", "Loading…"));
  let items;
  try { items = await api(withPerson("/api/v1/decisions/inbox")); } catch (e) { box.replaceChildren(el("div", "empty", e.message)); return; }
  const rec = await api(withPerson("/api/v1/meetings/recorded")).catch(() => []);
  const open = rec.filter((r) => r.standing === "open");
  $("#inbox-count").textContent = items.filter((i) => i.ask !== "stop").length + open.length || "";
  $("#recorded-head").hidden = $("#recorded-lead").hidden = !open.length;
  $("#recorded").replaceChildren(...open.map(recordedCard));
  if (!items.length) { box.replaceChildren(el("div", "empty", open.length ? "No decisions are waiting for you." : "Nothing is waiting for you.")); return; }
  box.replaceChildren(...items.map(card));
}

// An attestation a steward recorded for you in a meeting: confirm it, or object (dispute).
function recordedCard(r) {
  const node = el("article", "card");
  const head = el("header");
  head.append(el("span", "kind pending", r.type), el("h3", null, r.name || r.id));
  node.append(head);
  node.append(el("p", "meta", `as ${nameOf("roles", r.role)} · recorded by ${nameOf("people", r.recordedBy)} on ${when(r.at)} · you may object until ${r.objectionUntil}`));
  const chips = el("div", "fields");
  for (const f of r.fields) chips.append(el("span", "chip", f));
  node.append(chips);
  const answer = el("div", "answer");
  const note = el("input", "note");
  note.type = "text";
  note.placeholder = "Note (optional; say what is wrong if you object)";
  note.setAttribute("aria-label", "Note");
  const buttons = el("div", "buttons");
  for (const [label, verdict, style] of [["Confirm", "attested", "primary"], ["Object", "disputed", "danger"]]) {
    const b = el("button", style, label);
    b.type = "button";
    b.addEventListener("click", async () => {
      node.querySelectorAll("button").forEach((x) => { x.disabled = true; });
      try {
        const body = { verdict, role: r.role, fields: r.fields, note: note.value || null };
        if (dev()) body.attester = state.person;
        await api(`/api/v1/${r.type}/${encodeURIComponent(r.id)}/attestations`, { method: "POST", body });
        say(`${verdict === "attested" ? "Confirmed" : "Objected to"}: ${r.name || r.id}.`, "ok");
        showInbox();
      } catch (e) { say(e.message, "error"); node.querySelectorAll("button").forEach((x) => { x.disabled = false; }); }
    });
    buttons.append(b);
  }
  answer.append(note, buttons);
  node.append(answer);
  return node;
}

function card(item) {
  const d = item.decision;
  const ask = ASK[item.ask];
  const node = $("#card").content.firstElementChild.cloneNode(true);
  const kind = node.querySelector(".kind");
  kind.textContent = ask.label;
  kind.classList.add(item.ask);
  const change = d.basis && d.basis.change;
  if (change) {
    // A proposed change to a data product (Changes tab), routed to you as an owner it reaches.
    node.querySelector("h3").textContent = `${change.breaking ? "Breaking change" : "Change"} to ${change.dataProductName || change.dataProduct} · ${change.summary}`;
    node.querySelector(".amount").textContent = `${change.certain} certain, ${change.likely} likely`;
    node.querySelector(".meta").textContent = `proposed by ${d.principal ? nameOf("people", d.principal) : "a pipeline"} · ${when(d.recordedAt)}` + (item.asRole ? ` · you answer as ${nameOf("roles", item.asRole)}` : "");
  } else {
    node.querySelector("h3").textContent = nameOf("actions", d.action) + (d.note ? ` · ${d.note}` : "");
    node.querySelector(".amount").textContent = money(d.amount, d.currency);
    node.querySelector(".meta").textContent =
      `${nameOf("agents", d.agent)}, acting for ${nameOf("people", d.principal)} · asked ${when(d.recordedAt)}` +
      (item.asRole ? ` · you answer as ${nameOf("roles", item.asRole)}` : "");
  }
  const reasons = node.querySelector(".reasons");
  const lines = [...(d.reasons || [])];
  if (item.ask === "escalation" && d.basis && d.basis.escalateTo) lines.push("Approving takes responsibility for an action above the agent's authority.");
  for (const r of lines) reasons.append(el("li", null, r));
  const note = node.querySelector(".note");
  const buttons = node.querySelector(".buttons");
  for (const [label, verdict, style] of ask.buttons) {
    const b = el("button", style, label);
    b.type = "button";
    b.addEventListener("click", async () => {
      node.querySelectorAll("button").forEach((x) => { x.disabled = true; });
      try {
        const body = { verdict, note: note.value || null };
        if (item.asRole) body.role = item.asRole;
        if (dev()) body.person = state.person;
        const r = await api(`/api/v1/decisions/${d.id}/overrides`, { method: "POST", body });
        const what = change ? `the change to ${change.dataProductName || change.dataProduct}` : `${nameOf("actions", d.action)} ${money(d.amount, d.currency)}`;
        say(`${label === "Stop" ? "Stopped" : verdict === "approved" ? "Approved" : "Rejected"}: ${what}. It now stands ${r.status.status}.`, "ok");
        showInbox();
      } catch (e) {
        say(e.message, "error");
        node.querySelectorAll("button").forEach((x) => { x.disabled = false; });
      }
    });
    buttons.append(b);
  }
  return node;
}

// ------------------------------------------------------------------ facts to confirm

async function showFacts() {
  const box = $("#facts");
  box.replaceChildren(el("p", "lead", "Loading…"));
  const type = $("#facts-type").value;
  let rows;
  try { rows = await api("/api/v1/attestations?limit=500" + (type ? "&type=" + encodeURIComponent(type) : "")); } catch (e) { box.replaceChildren(el("div", "empty", e.message)); return; }
  if (!type) $("#facts-count").textContent = rows.length || "";
  await VMHelp.load();
  const typeSel = $("#facts-type");
  for (const t of [...new Set(rows.map((r) => r.type))]) {
    if (![...typeSel.options].some((o) => o.value === t)) typeSel.append(new Option(t, t));
  }
  if (!rows.length) { box.replaceChildren(el("div", "empty", "Every fact is attested.")); return; }
  box.replaceChildren(...rows.map(factCard));
}

function factCard(row) {
  const node = el("article", "card");
  const head = el("header");
  const k = el("span", "kind pending", row.type);
  head.append(k, el("h3", null, row.name || row.id));
  node.append(head);
  node.append(el("p", "meta", `${row.id}` + (row.ownerRole ? ` · owner: ${nameOf("roles", row.ownerRole)}` : "")));
  const chips = el("div", "fields");
  const open = [];
  for (const [f, s] of Object.entries(row.fields || {})) {
    const chip = el("span", "chip " + (s === "attested" ? "ok" : s === "disputed" || s === "expired" ? "bad" : ""), `${VMHelp.fieldLabel(row.type, f)}: ${s}`);
    chip.title = VMHelp.fieldHelp(row.type, f);
    chips.append(chip);
    if (s !== "attested") open.push(f);
  }
  node.append(chips);
  const answer = el("div", "answer");
  const note = el("input", "note");
  note.type = "text";
  note.placeholder = "Note (optional)";
  note.setAttribute("aria-label", "Note");
  const buttons = el("div", "buttons");
  for (const [label, verdict, style] of [["Attest", "attested", "primary"], ["Dispute", "disputed", "danger"]]) {
    const b = el("button", style, label);
    b.type = "button";
    b.addEventListener("click", async () => {
      const role = $("#attest-role").value;
      if (!role) { say("Choose the role you attest as.", "error"); return; }
      b.disabled = true;
      try {
        const body = { verdict, role, fields: open, note: note.value || null };
        if (dev()) body.attester = state.person;
        const r = await api(`/api/v1/${row.type}/${encodeURIComponent(row.id)}/attestations`, { method: "POST", body });
        say(`${verdict === "attested" ? "Attested" : "Disputed"}: ${row.name || row.id}.` + (r.warnings && r.warnings.length ? " " + r.warnings.join(" ") : ""), "ok");
        showFacts();
      } catch (e) { say(e.message, "error"); b.disabled = false; }
    });
    buttons.append(b);
  }
  answer.append(note, buttons);
  node.append(answer);
  return node;
}

// ------------------------------------------------------------------ meetings

const STANDING = { open: "pending", confirmed: "approved", disputed: "rejected", stands: "approved" };

async function showMeetings() {
  const pick = $("#mtg-pick");
  const list = await api("/api/v1/meetings").catch((e) => { say(e.message, "error"); return []; });
  const keep = pick.value;
  pick.replaceChildren(new Option("New meeting…", ""), ...list.slice().reverse().map((m) => new Option(`${m.heldOn} · ${m.name}`, m.id)));
  pick.value = list.some((m) => m.id === keep) ? keep : "";
  const people = $("#mtg-people");
  if (!people.options.length) {
    const ids = Object.keys(state.names).filter((k) => k.startsWith("people:")).map((k) => k.slice(7));
    people.replaceChildren(...ids.map((p) => new Option(nameOf("people", p), p)));
  }
  if (!$("#mtg-date").value) $("#mtg-date").value = new Date().toISOString().slice(0, 10);
  await showMeeting();
}

async function showMeeting() {
  const id = $("#mtg-pick").value;
  $("#mtg-new").hidden = !!id;
  $("#mtg-body").hidden = !id;
  if (!id) return;
  const box = $("#mtg-recorded");
  box.replaceChildren(el("p", "lead", "Loading…"));
  let m;
  try { m = await api(`/api/v1/meetings/${encodeURIComponent(id)}`); } catch (e) { box.replaceChildren(el("div", "empty", e.message)); return; }
  $("#mtg-meta").textContent = `${m.name} · held ${m.heldOn} · created by ${nameOf("people", m.createdBy)}` + (m.link ? ` · ${m.link}` : "");
  if (!m.recorded.length) { box.replaceChildren(el("div", "empty", "Nothing recorded in this meeting yet.")); return; }
  const table = el("table");
  const hr = el("tr");
  for (const h of ["Fact", "Owner", "As", "Fields", "Objection until", "Told", "Now"]) hr.append(el("th", null, h));
  table.append(hr);
  for (const r of m.recorded) {
    const tr = el("tr");
    tr.append(el("td", null, `${r.name || r.id} (${r.type})`), el("td", null, nameOf("people", r.person)), el("td", null, nameOf("roles", r.role)));
    tr.append(el("td", null, r.fields.join(", ")), el("td", null, r.objectionUntil));
    const told = (r.notified || []).map((n) => `${n.notice === "reminder" ? "reminded" : "told"} by ${n.channel} ${when(n.at)}`).join("; ");
    tr.append(el("td", r.notifyProblem ? "bad" : null, told || (r.notifyProblem ? `not yet: ${r.notifyProblem}` : "not yet")));
    const c = el("td"); c.append(el("span", "kind " + (STANDING[r.standing] || ""), r.standing)); tr.append(c);
    table.append(tr);
  }
  box.replaceChildren(table);
}

async function createMeeting(ev) {
  ev.preventDefault();
  const body = { name: $("#mtg-name").value.trim(), heldOn: $("#mtg-date").value, link: $("#mtg-link").value.trim() || null };
  if (dev()) body.createdBy = state.person;
  try {
    const m = await api("/api/v1/meetings", { method: "POST", body });
    $("#mtg-name").value = ""; $("#mtg-link").value = "";
    $("#mtg-pick").append(new Option(`${m.heldOn} · ${m.name}`, m.id));
    $("#mtg-pick").value = m.id;
    say(`Meeting created: ${m.name}.`, "ok");
    showMeeting();
  } catch (e) { say(e.message, "error"); }
}

async function preread() {
  const people = [...$("#mtg-people").selectedOptions].map((o) => o.value);
  const box = $("#mtg-waiting");
  if (!people.length) { say("Choose who is attending.", "error"); return; }
  box.replaceChildren(el("p", "lead", "Loading…"));
  let r;
  try { r = await api("/api/v1/meetings/preread", { method: "POST", body: { people } }); } catch (e) { box.replaceChildren(el("div", "empty", e.message)); return; }
  const blocks = [];
  for (const p of r.people) {
    const sec = el("article", "card");
    const head = el("header");
    head.append(el("h3", null, p.name || p.person), el("span", "amount", `${p.waiting.length} waiting`));
    sec.append(head);
    if (!p.waiting.length) { sec.append(el("p", "meta", "Nothing waits for this person.")); blocks.push(sec); continue; }
    // One row per fact and role; a fact with unconfirmed and expired fields appears once.
    const rows = new Map();
    for (const w of p.waiting) {
      const k = `${w.type}|${w.id}|${w.role}`;
      const row = rows.get(k) || { ...w, fields: {} };
      Object.assign(row.fields, w.fields);
      rows.set(k, row);
    }
    const list = el("ul", "reasons");
    for (const w of rows.values()) {
      const li = el("li");
      const label = el("label");
      const box2 = el("input");
      box2.type = "checkbox";
      box2.className = "mtg-item";
      label.title = "Tick if the owner confirmed these facts in the meeting. Recording counts them as attested; the owner is told and may object.";
      box2.dataset.item = JSON.stringify({ type: w.type, id: w.id, owner: p.person, role: w.role, fields: Object.keys(w.fields) });
      label.append(box2, document.createTextNode(` ${w.name || w.id} (${w.type}) as ${nameOf("roles", w.role)}: ` + Object.entries(w.fields).map(([f, s]) => `${f} ${s}`).join(", ")));
      li.append(label);
      list.append(li);
    }
    sec.append(list);
    blocks.push(sec);
  }
  box.replaceChildren(...blocks);
  $("#mtg-record").hidden = !r.total;
}

async function recordMeeting() {
  const items = [...document.querySelectorAll(".mtg-item:checked")].map((b) => JSON.parse(b.dataset.item));
  if (!items.length) { say("Tick what the owners confirmed.", "error"); return; }
  const body = { items };
  if (dev()) body.recordedBy = state.person;
  const btn = $("#mtg-record");
  btn.disabled = true;
  try {
    const r = await api(`/api/v1/meetings/${encodeURIComponent($("#mtg-pick").value)}/attestations`, { method: "POST", body });
    say(`Recorded ${r.recorded.length} for their owners. They may object until ${r.objectionUntil}.`, "ok");
    await preread();
    showMeeting();
  } catch (e) { say(e.message, "error"); }
  btn.disabled = false;
}

// ------------------------------------------------------------------ decisions

async function showLog() {
  const box = $("#log");
  box.replaceChildren(el("p", "lead", "Loading…"));
  try {
    const v = await api("/api/v1/decisions/verify");
    const chip = $("#chain");
    chip.textContent = v.ok ? `Chain intact · ${v.entries} entries` : `Chain broken at entry ${v.brokenAtSeq}: ${v.problem}`;
    chip.className = "chip " + (v.ok ? "ok" : "bad");
    const all = await api("/api/v1/decisions?kind=decision&limit=1000");
    const recent = all.slice(-100).reverse();
    if (!recent.length) { box.replaceChildren(el("div", "empty", "No decisions yet.")); return; }
    const statuses = await Promise.all(recent.map((d) => api(`/api/v1/decisions/${d.id}/status`).catch(() => null)));
    const table = el("table");
    const hr = el("tr");
    for (const h of ["When", "Agent", "Action", "Amount", "Check", "Now", "Done"]) hr.append(el("th", null, h));
    table.append(hr);
    recent.forEach((d, i) => {
      const s = statuses[i] || {};
      const tr = el("tr");
      tr.append(el("td", null, when(d.recordedAt)), el("td", null, nameOf("agents", d.agent)), el("td", null, nameOf("actions", d.action) + (d.note ? ` · ${d.note}` : "")));
      tr.append(el("td", "num", money(d.amount, d.currency)));
      const c1 = el("td"); c1.append(el("span", "kind " + d.outcome, d.outcome)); tr.append(c1);
      const c2 = el("td"); if (s.status) c2.append(el("span", "kind " + s.status, s.status)); tr.append(c2);
      tr.append(el("td", null, s.done || ""));
      table.append(tr);
    });
    box.replaceChildren(table);
  } catch (e) { box.replaceChildren(el("div", "empty", e.message)); }
}

// ------------------------------------------------------------------ measures

async function showMeasures() {
  const box = $("#measures");
  try {
    const m = await api("/api/v1/decisions/measures");
    const pct = (v) => (v === null || v === undefined ? "–" : `${Math.round(v * 100)}%`);
    const tile = (label, value, detail) => { const t = el("div", "tile"); t.append(el("div", "label", label), el("div", "value", value), el("div", "detail", detail)); return t; };
    box.replaceChildren(
      tile("Decisions", String(m.decisions), `${m.byOutcome.allow} allowed · ${m.byOutcome.consult} consulted · ${m.byOutcome.refuse} refused · ${m.carriedOut} carried out`),
      tile("Override rate", pct(m.overrideRate.value), `${m.overrideRate.overruled} of ${m.overrideRate.of} overruled by a person`),
      tile("Consultation precision", pct(m.consultationPrecision.value), `${m.consultationPrecision.rejected} rejected of ${m.consultationPrecision.answered} answered · ${m.consultationPrecision.pending} waiting`),
      tile("Within delegation", pct(m.delegationExtended.withinDelegation), `${m.delegationExtended.escalationsApproved} escalations approved by the principal`),
    );
  } catch (e) { box.replaceChildren(el("div", "empty", e.message)); }
}

// ------------------------------------------------------------------ hover descriptions

// What each column heading, tile and card label on the steward screen means, shown on hover.
const HINTS = {
  "Source": "The system the facts come from.",
  "Decides": "The question this source answers in the model, such as who fills a role or who reports to whom.",
  "Band": "How well the source keeps these facts: high, medium or low. Low makes agents consult its owner.",
  "Measured": "Whether the band is measured from the last 90 days, or the rating declared until there is enough history.",
  "Why": "What lowered the band: corrections, lateness, gaps, contradictions or failed loads.",
  "Decisions": "Decisions on the log in the period, by answer, and how many were carried out.",
  "Override rate": "Decisions a person overruled (an allowed action stopped, a refusal approved), over all decisions. High means the model's answers are often wrong.",
  "Consultation precision": "Of the consultations owners answered, the share they rejected. Low means owners are asked about things they always approve.",
  "Within delegation": "The share of decisions within what the agent may do alone, and escalations the person it acts for approved.",
  "Critical data elements": "Data elements marked critical, and how many are complete on every check.",
  "Owned": "Has a named owner and a steward.",
  "Bound to columns": "Linked to the columns in the catalog that hold it.",
  "Bound": "Linked to the columns in the catalog that hold it.",
  "Attested": "Confirmed by its owner or steward, and still current.",
  "Data element": "A business fact your data products carry, such as a supplier's bank account.",
  "Defined": "Has a business definition.",
  "Sourced": "Its system of record is named.",
  "Classified": "Has a data classification, such as confidential or personal.",
  "Columns": "The catalog columns bound to it.",
  "Your answer": "The model says the owner must be consulted: approve to let the agent go ahead, reject to stop it.",
  "Above the limit": "The action is beyond what the agent may do alone: approve to let it go ahead this once.",
  "Allowed": "The agent may go ahead, but you can still stop it before it is carried out.",
  "Approve": "Let the agent go ahead. Your answer and note go on the decision log.",
  "Reject": "Stop the agent. Your answer and note go on the decision log.",
  "Stop": "Stop this allowed action before it is carried out.",
  "Attest": "Confirm these facts are right, as the role chosen above.",
  "Dispute": "Say these facts are wrong. Agents stop relying on them until they are put right.",
  "Bind": "Link this catalog column to the data element.",
  "Not this element": "Reject the suggestion: this column does not hold the data element.",
};

function explain(root) {
  for (const n of root.querySelectorAll("th, .tile .label, .card .kind, .card button")) {
    const h = HINTS[n.textContent.trim()];
    if (h && !n.title) n.title = h;
  }
}

// Whatever the screen draws (tables, tiles, cards) gets its descriptions as it appears.
let explaining = 0;
new MutationObserver(() => {
  if (explaining) return;
  explaining = requestAnimationFrame(() => { explaining = 0; explain(document.querySelector("main")); });
}).observe(document.querySelector("main"), { childList: true, subtree: true });

// ------------------------------------------------------------------ sources and fidelity

async function showSources() {
  const box = $("#sources");
  box.replaceChildren(el("p", "lead", "Loading…"));
  try {
    const all = await api("/api/v1/fidelity");
    const table = el("table");
    const head = el("tr");
    for (const h of ["Source", "Decides", "Band", "Measured", "Why"]) head.append(el("th", "", h));
    table.append(head);
    for (const [source, domains] of Object.entries(all)) {
      for (const [domain, f] of Object.entries(domains)) {
        const tr = el("tr");
        tr.append(el("td", "", source), el("td", "", domain));
        const td = el("td");
        td.append(el("span", `kind band-${f.band}`, f.band));
        tr.append(td, el("td", "", f.measured ? `yes (${f.signals.facts} facts)` : `declared ${f.declared}`), el("td", "", (f.reasons || []).join("; ") || "–"));
        table.append(tr);
      }
    }
    box.replaceChildren(table.children.length > 1 ? table : el("div", "empty", "No registered source decides a domain yet."));
  } catch (e) { box.replaceChildren(el("div", "empty", e.message)); }
}

// ------------------------------------------------------------------ data elements

const CHECKS = [["defined", "Defined"], ["owned", "Owned"], ["sourced", "Sourced"], ["classified", "Classified"], ["bound", "Bound"], ["attested", "Attested"]];
const shortCol = (urn) => { const m = /,([^,()]+)\)$/.exec(urn); const ds = /urn:li:dataset:\(urn:li:dataPlatform:([^,]+),([^,]+),/.exec(urn); return ds ? `${ds[1]} · ${ds[2]} · ${m ? m[1] : ""}` : urn; };

async function showCoverage() {
  const tiles = $("#cov-tiles");
  const tableBox = $("#cov-table");
  tableBox.replaceChildren(el("p", "lead", "Loading…"));
  const productSel = $("#cov-product");
  if (productSel.options.length === 1) {
    const products = await api("/api/v1/data-products").catch(() => []);
    for (const p of products) productSel.append(new Option(p.name || p.id, p.id));
  }
  const q = new URLSearchParams();
  if (productSel.value) q.set("dataProduct", productSel.value);
  if ($("#cov-critical").checked) q.set("criticalOnly", "true");
  let cov;
  try { cov = await api("/api/v1/data-elements/coverage" + (q.toString() ? "?" + q : "")); } catch (e) { tableBox.replaceChildren(el("div", "empty", e.message)); return; }
  const pct = (x) => (x.share === null ? "–" : `${Math.round(x.share * 100)}%`);
  const tile = (label, value, detail) => { const t = el("div", "tile"); t.append(el("div", "label", label), el("div", "value", value), el("div", "detail", detail)); return t; };
  const crit = cov.critical;
  tiles.replaceChildren(
    tile("Critical data elements", String(crit.elements), `${crit.complete} complete · ${cov.all.elements} elements in all`),
    tile("Owned", pct(crit.owned), `${crit.owned.count} of ${crit.elements} critical have an owner and a steward`),
    tile("Bound to columns", pct(crit.bound), `${crit.bound.count} of ${crit.elements} critical are in the catalog`),
    tile("Attested", pct(crit.attested), `${crit.attested.count} of ${crit.elements} critical confirmed by their owner or steward`),
  );
  if (!cov.elements.length) { tableBox.replaceChildren(el("div", "empty", "No data elements in this scope yet.")); }
  else {
    const table = el("table");
    const hr = el("tr");
    for (const h of ["Data element", ...CHECKS.map((c) => c[1]), "Columns"]) hr.append(el("th", null, h));
    table.append(hr);
    for (const e of cov.elements) {
      const tr = el("tr");
      const name = el("td");
      name.append(el("div", null, e.name));
      if (e.critical) name.append(el("span", "kind consult", "critical"));
      tr.append(name);
      for (const [k] of CHECKS) {
        const td = el("td", "check");
        const ok = e.checks[k];
        const m = el("span", "mark " + (ok ? "ok" : "gap"), ok ? "✓" : "✗");
        m.setAttribute("aria-label", ok ? "yes" : "no");
        td.append(m);
        tr.append(td);
      }
      const cols = el("td", "cols");
      cols.textContent = e.columns.map(shortCol).join("\n") || "none";
      cols.style.whiteSpace = "pre-line";
      tr.append(cols);
      table.append(tr);
    }
    tableBox.replaceChildren(table);
  }
  showSuggestions();
}

async function showSuggestions() {
  const box = $("#suggestions");
  box.replaceChildren(el("p", "lead", "Asking the catalog…"));
  let got;
  try { got = await api("/api/v1/data-elements/suggestions"); } catch (e) { box.replaceChildren(el("div", "empty", e.message)); return; }
  $("#suggest-count").textContent = got.suggestions.length || "";
  const parts = [];
  for (const p of got.problems) parts.push(el("div", "message error", `${p.dataElement}: ${p.problem}`));
  if (!got.elementsWithTerms) parts.push(el("div", "empty", "No data element names catalog terms yet. Add the glossary terms or tags that mark its columns (Catalog terms) and matching columns will appear here."));
  else if (!got.suggestions.length) parts.push(el("div", "empty", "No new columns to review."));
  for (const s of got.suggestions) parts.push(suggestionCard(s));
  box.replaceChildren(...parts);
}

function suggestionCard(s) {
  const node = el("article", "card");
  const head = el("header");
  head.append(el("span", "kind " + (s.critical ? "consult" : "pending"), s.critical ? "critical" : "element"), el("h3", null, `${s.name} in ${shortCol(s.column)}`));
  node.append(head);
  node.append(el("p", "meta", "The catalog marks this column with " + s.matched.join(", ")));
  node.append(el("p", "cols", s.column));
  const answer = el("div", "answer");
  const note = el("input", "note");
  note.type = "text";
  note.placeholder = "Note (optional, kept with a rejection)";
  note.setAttribute("aria-label", "Note");
  const buttons = el("div", "buttons");
  for (const [label, path, style] of [["Bind", "accept", "primary"], ["Not this element", "reject", "secondary"]]) {
    const b = el("button", style, label);
    b.type = "button";
    b.addEventListener("click", async () => {
      node.querySelectorAll("button").forEach((x) => { x.disabled = true; });
      try {
        await api(`/api/v1/data-elements/suggestions/${path}`, { method: "POST", body: { items: [{ dataElement: s.dataElement, column: s.column }], note: note.value || null } });
        say(`${path === "accept" ? "Bound" : "Rejected"}: ${s.name} in ${shortCol(s.column)}.`, "ok");
        showCoverage();
      } catch (e) { say(e.message, "error"); node.querySelectorAll("button").forEach((x) => { x.disabled = false; }); }
    });
    buttons.append(b);
  }
  answer.append(note, buttons);
  node.append(answer);
  return node;
}

// ------------------------------------------------------------------ tabs and start

const SHOW = { inbox: showInbox, facts: showFacts, meetings: showMeetings, log: showLog, measures: showMeasures, sources: showSources, coverage: showCoverage, map: () => VMMap.show(), changes: () => VMChanges.show() };

function openTab(name) {
  document.querySelectorAll(".tabs button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === name)));
  document.querySelectorAll(".tab").forEach((s) => { s.hidden = s.id !== "tab-" + name; });
  SHOW[name]();
}

async function choosePerson(pid) {
  state.person = pid;
  store.keep("vm.actas", pid);
  const p = await api(`/api/v1/people/${encodeURIComponent(pid)}`).catch(() => null);
  state.roles = (p && p.rolesFilled) || [];
  fillRoles();
  $("#who").textContent = `${nameOf("people", pid)} · ${state.roles.map((r) => nameOf("roles", r)).join(", ") || "no roles"}`;
}

function fillRoles() {
  const sel = $("#attest-role");
  sel.replaceChildren(...state.roles.map((r) => new Option(nameOf("roles", r), r)));
}

async function start() {
  try {
    state.config = await (await fetch("/api/v1/sign-in/config")).json();
    if (!state.config.disabled) {
      if (state.config.problem) { say(state.config.problem, "error"); return; }
      const params = new URLSearchParams(location.search);
      if (params.get("code")) await finishSignIn(params);
      else if (params.get("error")) throw new Error("Sign-in failed: " + (params.get("error_description") || params.get("error")));
      if (!token()) { await signIn(); return; }
    }
    await loadNames();
    if (dev()) {
      $("#devbar").hidden = false;
      state.steward = true;
      const sel = $("#actas");
      const people = Object.keys(state.names).filter((k) => k.startsWith("people:")).map((k) => k.slice(7));
      sel.replaceChildren(...people.map((p) => new Option(nameOf("people", p), p)));
      const kept = store.kept("vm.actas");
      sel.value = people.includes(kept) ? kept : people[0] || "";
      sel.addEventListener("change", async () => { await choosePerson(sel.value); openTab(document.querySelector('.tabs [aria-selected="true"]').dataset.tab); });
      if (sel.value) await choosePerson(sel.value);
    } else {
      state.me = await api("/api/v1/me");
      state.steward = state.me.roles.includes("steward") || state.me.roles.includes("admin");
      if (!state.me.person) { say(state.me.problem || "Your sign-in does not match a person in the model.", "error"); }
      state.person = state.me.person && state.me.person.id;
      state.roles = (state.me.person && state.me.person.rolesFilled) || [];
      fillRoles();
      $("#who").textContent = (state.me.person && state.me.person.name) || state.me.name || state.me.subject;
      const so = $("#signout");
      so.hidden = false;
      so.addEventListener("click", () => { store.del("vm.token"); store.del("vm.expires"); location.assign("/steward/"); });
    }
    document.querySelectorAll("[data-steward]").forEach((b) => { b.hidden = !state.steward; });
    state.admin = dev() || (state.me && state.me.roles.includes("admin"));
    document.querySelectorAll("[data-admin]").forEach((b) => { b.hidden = !state.admin; });
    licenceBanner();
    document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => openTab(b.dataset.tab)));
    $("#facts-type").addEventListener("change", showFacts);
    $("#cov-product").addEventListener("change", showCoverage);
    $("#cov-critical").addEventListener("change", showCoverage);
    $("#mtg-pick").addEventListener("change", () => { $("#mtg-waiting").replaceChildren(); $("#mtg-record").hidden = true; showMeeting(); });
    $("#mtg-new").addEventListener("submit", createMeeting);
    $("#mtg-preread").addEventListener("click", preread);
    $("#mtg-record").addEventListener("click", recordMeeting);
    // A link to a saved aspect (#aspect=…) opens the Model map on it.
    openTab(location.hash.startsWith("#aspect=") ? "map" : "inbox");
    if (state.steward) api("/api/v1/attestations?limit=500").then((r) => { $("#facts-count").textContent = r.length || ""; }).catch(() => {});
  } catch (e) {
    say(e.message, "error");
  }
}

start();
