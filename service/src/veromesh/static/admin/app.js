/* VeroMesh Administration: the install's licence, its usage reports, notices to owners, the
   MCP gateway's systems, the roll-up of DataHub's lineage to system flows and the governance
   settings. Administrators only.
   Plain JavaScript, no build step; sign-in, the API helper and the licence banner are in
   /common/vm.js. Every value from the API is written with textContent, never as HTML. */
"use strict";

Object.assign(state, { me: null });

const STAGE = {
  unlicensed: ["No licence", "warn"],
  licensed: ["Licensed", "ok"],
  warning: ["Ending soon", "warn"],
  grace: ["In grace", "warn"],
  "read-only": ["Read-only", "bad"],
};
const TIER = { small: ["Small", "5,000"], medium: ["Medium", "25,000"], large: ["Large", "100,000"], "extra-large": ["Extra large", "500,000 and up"] };
const tierText = (t) => (TIER[t] ? `${TIER[t][0]}, ${TIER[t][1]}` : t || "");
const day = (iso) => (iso ? String(iso).slice(0, 10) : "–");

// ------------------------------------------------------------------ licence

async function showLicence() {
  const tiles = $("#licence-tiles");
  try {
    const o = await api("/api/v1/licence");
    const st = o.status;
    const lic = st.licence;
    const tile = (label, value, detail, cls) => { const t = el("div", "tile"); const v = el("div", "value " + (cls || ""), value); t.append(el("div", "label", label), v, el("div", "detail", detail)); return t; };
    const [stageName, cls] = STAGE[st.stage] || [st.stage, ""];
    tiles.replaceChildren(
      tile("Stage", stageName, st.message || (lic ? `Until ${lic.validUntil}` : ""), cls),
      tile("Customer", lic ? lic.customer : o.install.customer || "–", lic ? `Licence ${lic.id} · ${lic.environment}` : "No licence loaded"),
      tile("Tier", lic ? (TIER[lic.tier] || [lic.tier])[0] : "–", lic ? `${(TIER[lic.tier] || ["", ""])[1]} identities in scope; never a limit` : "From the licence"),
      tile("Read-only from", st.readOnlyFrom ? day(st.readOnlyFrom) : "–", lic ? `Ends ${lic.validUntil}, then ${lic.graceDays} days of grace` : "30 days after the first start, without a licence"),
    );
    showIds(o.install);
    showLicences(o.licences);
  } catch (e) { tiles.replaceChildren(el("div", "empty", e.message)); }
}

function showIds(inst) {
  const box = $("#install-ids");
  const row = (label, value) => {
    const r = el("div", "id-row");
    const code = el("code", "mono", value);
    const copy = el("button", "secondary", "Copy");
    copy.type = "button";
    copy.addEventListener("click", async () => {
      try { await navigator.clipboard.writeText(value); say(`${label} copied.`, "ok"); } catch { say("Copy it by hand: the browser refused.", "error"); }
    });
    r.append(el("span", "label", label), code, copy);
    return r;
  };
  box.replaceChildren(row("Install ID", inst.id), row("Public key", inst.usageKey));
}

function showLicences(list) {
  const box = $("#licences");
  if (!list.length) { box.replaceChildren(el("div", "empty", "No licence held yet.")); return; }
  const table = el("table");
  const hr = el("tr");
  for (const h of ["Licence", "From", "Until", "Tier", "Where from", ""]) hr.append(el("th", null, h));
  table.append(hr);
  for (const x of list) {
    const l = x.licence || {};
    const tr = el("tr");
    tr.append(el("td", "nowrap", l.id || "?"), el("td", "nowrap", l.validFrom || ""), el("td", "nowrap", l.validUntil || ""), el("td", null, tierText(l.tier)), el("td", null, x.origin === "secret" ? "Install setting" : "Loaded here"));
    const s = el("td");
    if (x.problem) s.append(el("span", "chip bad", "Not used"), el("div", "meta", x.problem));
    else s.append(el("span", "chip ok", "Genuine"));
    tr.append(s);
    table.append(tr);
  }
  box.replaceChildren(table);
}

async function loadLicence(ev) {
  ev.preventDefault();
  const f = $("#licence-file").files[0];
  if (!f) { say("Choose the licence file first.", "error"); return; }
  try {
    const doc = JSON.parse(await f.text());
    const st = await api("/api/v1/licence", { method: "PUT", body: doc });
    say(`Licence loaded. ${st.message || "This install is licensed."}`, "ok");
    showLicence();
    licenceBanner();
  } catch (e) { say(e.message, "error"); }
}

// ------------------------------------------------------------------ usage (administrators)


async function showUsage() {
  const tiles = $("#usage-tiles");
  try {
    const o = await api("/api/v1/usage");
    const cur = o.current;
    const ids = cur.identities;
    const peak = ids.peak;
    const tile = (label, value, detail) => { const t = el("div", "tile"); t.append(el("div", "label", label), el("div", "value", value), el("div", "detail", detail)); return t; };
    const share = ids.shareOfTier === null ? "–" : `${(Number(ids.shareOfTier) * 100).toFixed(1)}%`;
    tiles.replaceChildren(
      tile("Identities in scope", num(peak && peak.total), peak ? `${count(peak.people, "person", "people")} · ${count(peak.agents, "agent", "agents")} · ${count(peak.serviceAccounts, "service account", "service accounts")} · peak of ${cur.month} so far` : "Not counted yet"),
      tile("Share of tier", share, o.tier ? `${o.tier.name}, ${num(o.tier.identities)} identities` : "No tier set (VEROMESH_LICENSED_TIER)"),
      tile("Decision checks", num(cur.shown.decisionLog.decision || 0), `${count(cur.shown.decisionLog.override || 0, "override", "overrides")} · ${count(cur.shown.decisionLog.outcome || 0, "outcome", "outcomes")} in ${cur.month}`),
      tile("Install", o.install.customer || o.install.id, `${o.install.hosting} · version ${o.install.version} · ${o.install.id}`),
    );
    showUsageReports(o.reports);
    fillUsageForm(o.settings);
  } catch (e) { tiles.replaceChildren(el("div", "empty", e.message)); }
}

function showUsageReports(reports) {
  const box = $("#usage-reports");
  if (!reports.length) { box.replaceChildren(el("div", "empty", "No report yet: a month gets its report once it has ended.")); return; }
  const table = el("table");
  const hr = el("tr");
  for (const h of ["Month", "Made", "Hash", "Sent", ""]) hr.append(el("th", null, h));
  table.append(hr);
  for (const r of reports.slice().reverse()) {
    const tr = el("tr");
    tr.append(el("td", "nowrap", r.month), el("td", null, when(r.createdAt)), el("td", "mono", r.hash.slice(0, 16) + "…"));
    const sent = el("td");
    if (r.delivery && r.delivery.ok) sent.append(el("span", "chip ok", `Sent ${when(r.delivery.attemptedAt)}`));
    else if (r.delivery) sent.append(el("span", "chip bad", "Not sent, will retry"), el("div", "meta", `${when(r.delivery.attemptedAt)}: ${r.delivery.detail}`));
    else sent.append(el("span", "chip", "Not sent"));
    tr.append(sent);
    const act = el("td");
    const dl = el("button", "link", "Download");
    dl.type = "button";
    dl.addEventListener("click", () => downloadReport(r.month));
    const send = el("button", "link", "Send now");
    send.type = "button";
    send.addEventListener("click", async () => {
      try { const s = await api(`/api/v1/usage/reports/${r.month}/send`, { method: "POST" }); say(s.ok ? `${r.month} sent: ${s.detail}` : `${r.month} not sent: ${s.detail}`, s.ok ? "ok" : "error"); showUsage(); }
      catch (e) { say(e.message, "error"); }
    });
    act.append(dl, send);
    tr.append(act);
    table.append(tr);
  }
  box.replaceChildren(table);
}

async function downloadReport(month) {
  try {
    const doc = await api(`/api/v1/usage/reports/${month}`);
    const blob = new Blob([JSON.stringify(doc, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `veromesh-usage-${doc.report.install.id}-${month}.json`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  } catch (e) { say(e.message, "error"); }
}

function fillUsageForm(s) {
  const m = s.mail;
  $("#u-customer").value = s.customerName || "";
  $("#u-tz").textContent = `Months end at midnight in the install's time zone, ${s.timeZone} (set on Governance).`;
  $("#u-adapter").value = m.adapter;
  $("#u-to").value = m.to;
  $("#u-from").value = m.from;
  $("#u-host").value = m.smtp.host;
  $("#u-port").value = String(m.smtp.port);
  $("#u-security").value = m.smtp.security;
  $("#u-user").value = m.smtp.username;
  $("#u-path").value = m.sendmail.path;
  $("#u-tenant").value = m.m365.tenantId;
  $("#u-client").value = m.m365.clientId;
  $("#u-mailbox").value = m.m365.mailbox;
  const set = (b) => (b ? "set" : "not set");
  $("#u-secrets").textContent = `Secrets come from the install's environment, never this page: SMTP password ${set(s.secrets.smtpPassword)} (VEROMESH_USAGE_SMTP_PASSWORD), Microsoft 365 client secret ${set(s.secrets.m365ClientSecret)} (VEROMESH_USAGE_M365_CLIENT_SECRET).`;
  showAdapterFields();
}

function showAdapterFields() {
  const a = $("#u-adapter").value;
  document.querySelectorAll("#usage-form [data-adapters]").forEach((l) => { l.hidden = !l.dataset.adapters.split(" ").includes(a); });
}

async function saveUsage(ev) {
  ev.preventDefault();
  const body = {
    customerName: $("#u-customer").value.trim(),
    mail: {
      adapter: $("#u-adapter").value,
      to: $("#u-to").value.trim(),
      from: $("#u-from").value.trim(),
      smtp: { host: $("#u-host").value.trim(), port: $("#u-port").value.trim(), security: $("#u-security").value, username: $("#u-user").value.trim() },
      sendmail: { path: $("#u-path").value.trim() },
      m365: { tenantId: $("#u-tenant").value.trim(), clientId: $("#u-client").value.trim(), mailbox: $("#u-mailbox").value.trim() },
    },
  };
  try { fillUsageForm(await api("/api/v1/usage/settings", { method: "PUT", body })); say("Usage settings saved.", "ok"); }
  catch (e) { say(e.message, "error"); }
}

function wireUsage() {
  $("#usage-form").addEventListener("submit", saveUsage);
  $("#u-adapter").addEventListener("change", showAdapterFields);
  $("#u-test").addEventListener("click", async () => {
    try { const r = await api("/api/v1/usage/settings/test", { method: "POST" }); say(r.ok ? `Test sent: ${r.detail}` : `Test not sent: ${r.detail}`, r.ok ? "ok" : "error"); }
    catch (e) { say(e.message, "error"); }
  });
  $("#u-run").addEventListener("click", async () => {
    try { const r = await api("/api/v1/usage/run", { method: "POST" }); say(r.skipped || `Counted${r.made.length ? "; made " + r.made.join(", ") : ""}${r.sent.length ? "; sent " + r.sent.length : ""}.`, "ok"); showUsage(); }
    catch (e) { say(e.message, "error"); }
  });
}

// ------------------------------------------------------------------ notices

function fillNotify(n) {
  $("#n-channels").value = n.channels.join(",");
  $("#n-show").value = n.show;
  $("#n-reminder").value = String(n.reminderBusinessDays);
  $("#n-decisions").value = String(n.decisions);
}

async function showNotices() {
  try { fillNotify(await api("/api/v1/notify/settings")); } catch (e) { say(e.message, "error"); }
}

function wireNotices() {
  $("#notify-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const ch = $("#n-channels").value;
    const body = { channels: ch ? ch.split(",") : [], show: $("#n-show").value, reminderBusinessDays: Number($("#n-reminder").value), decisions: $("#n-decisions").value === "true" };
    try { fillNotify(await api("/api/v1/notify/settings", { method: "PUT", body })); say("Notice settings saved.", "ok"); }
    catch (e) { say(e.message, "error"); }
  });
  $("#n-run").addEventListener("click", async () => {
    try {
      const r = await api("/api/v1/notify/run", { method: "POST" });
      if (r.skipped) { say(r.skipped, "ok"); return; }
      const problems = r.notSent.map((x) => `${x.person}: ${x.problem}`).join("; ");
      say(`Sent ${r.sent.length}.` + (problems ? ` Not sent: ${problems}` : ""), problems ? "error" : "ok");
    } catch (e) { say(e.message, "error"); }
  });
}

// ------------------------------------------------------------------ gateway

const gw = { targets: [], tools: {}, actions: [] };
const ARGS = [["amount", "Amount"], ["currency", "Currency"], ["about", "Person it is about"], ["value", "Value (%, steps)"], ["note", "Note for the log"]];
const ARG_HELP = {
  amount: "The tool argument that holds the amount, checked against the agent's limits.",
  currency: "The tool argument that holds the amount's currency.",
  about: "The tool argument that names the person the action is about (for example the employee whose pay changes).",
  value: "The tool argument that holds a percentage or number of steps, checked against the agent's limits.",
  note: "The tool argument whose text goes on the decision log with the decision.",
};

function option(value, text, selected) {
  const o = el("option", null, text);
  o.value = value;
  if (selected) o.selected = true;
  return o;
}

function argSelect(args, chosen) {
  const sel = el("select");
  sel.append(option("", "–", !chosen));
  const names = args.includes(chosen) || !chosen ? args : [...args, chosen];
  for (const a of names) sel.append(option(a, a, a === chosen));
  return sel;
}

function labelled(text, control) {
  const l = el("label", null, text);
  l.append(control);
  return l;
}

function toolRow(t, tool) {
  const row = el("div", "gw-tool");
  row.dataset.tool = tool.name;
  const name = el("div", "tool");
  name.append(el("div", "mono", tool.name));
  if (tool.description) name.append(el("div", "meta", tool.description));
  if (!tool.listed && gw.tools[t.name] && !gw.tools[t.name].problem) name.append(el("span", "chip bad", "No longer offered by the server"));
  const offered = el("select");
  offered.className = "gw-offered";
  offered.setAttribute("aria-label", `How ${tool.name} is offered`);
  offered.title = "Not offered: agents never see the tool. Read-only: it passes through unchecked. Checked: it reaches the system only once the decision check allows it, or an owner approves.";
  offered.append(option("", "Not offered to agents", !tool.offered), option("read", "Read-only: passes through unchecked", tool.offered === "read"), option("checked", "Checked by VeroMesh first", tool.offered === "checked"));
  row.append(name, offered);
  const m = tool.mapping || {};
  const map = el("div", "gw-map settings");
  const action = el("select");
  action.className = "gw-action";
  action.append(option("", "Choose the action…", !m.action));
  const known = gw.actions.some((a) => a.id === m.action);
  for (const a of gw.actions) action.append(option(a.id, a.name ? `${a.name} (${a.id})` : a.id, a.id === m.action));
  if (m.action && !known) action.append(option(m.action, `${m.action} (not in the model)`, true));
  action.title = "The action in the model this tool performs: the decision check judges the call as this action.";
  const wide = labelled("The VeroMesh action it takes", action);
  wide.className = "wide";
  map.append(wide);
  for (const [k, label] of ARGS) {
    const sel = argSelect(tool.arguments, m[k]);
    sel.dataset.arg = k;
    sel.title = ARG_HELP[k];
    map.append(labelled(`${label}: from the argument`, sel));
    if (k === "currency") {
      const fixed = el("input");
      fixed.type = "text";
      fixed.placeholder = "e.g. USD";
      fixed.dataset.fixed = "currencyValue";
      fixed.title = "The currency to use when the tool has no currency argument, for example USD.";
      fixed.value = m.currencyValue || "";
      map.append(labelled("…or always this currency", fixed));
    }
  }
  row.append(map);
  const sync = () => { map.hidden = offered.value !== "checked"; };
  offered.addEventListener("change", sync);
  sync();
  return row;
}

function targetBlock(t) {
  const box = el("div", "gw-target");
  box.dataset.target = t.name;
  const head = el("div", "gw-head");
  head.append(el("span", "name", t.name), el("span", "url", t.url), el("span", "spacer"));
  const remove = el("button", "secondary", "Remove");
  remove.title = "Stop offering this system's tools to agents (applies when you save).";
  remove.type = "button";
  remove.addEventListener("click", () => { gw.targets = gw.targets.filter((x) => x.name !== t.name); drawGateway(); say(`${t.name} removed; save to apply.`, "ok"); });
  head.append(remove);
  box.append(head);
  box.append(el("div", "meta", t.header ? `Sends ${t.header} from the environment variable ${t.secretEnv}. Agents see its tools as ${t.name}__<tool>.` : `No header is sent. Agents see its tools as ${t.name}__<tool>.`));
  const listed = gw.tools[t.name];
  if (!listed) {
    box.append(el("div", "empty", "Save the settings, then its tools are listed here."));
    return box;
  }
  if (listed.problem) box.append(el("div", "message error", listed.problem));
  if (!listed.tools.length) { box.append(el("div", "empty", "No tools listed.")); return box; }
  for (const tool of listed.tools) box.append(toolRow(t, tool));
  return box;
}

function drawGateway() {
  const box = $("#gw-targets");
  if (!gw.targets.length) { box.replaceChildren(el("div", "empty", "No systems yet: add one below.")); return; }
  box.replaceChildren(...gw.targets.map(targetBlock));
}

function collectGateway() {
  const targets = gw.targets.map((t) => {
    const out = { name: t.name, url: t.url, tools: {}, passThrough: [] };
    if (t.header) Object.assign(out, { header: t.header, secretEnv: t.secretEnv });
    const block = document.querySelector(`.gw-target[data-target="${CSS.escape(t.name)}"]`);
    const rows = block ? block.querySelectorAll("[data-tool]") : [];
    if (!rows.length) return Object.assign(out, { tools: t.tools || {}, passThrough: t.passThrough || [] });
    for (const tr of rows) {
      const offered = tr.querySelector(".gw-offered").value;
      if (offered === "read") out.passThrough.push(tr.dataset.tool);
      if (offered !== "checked") continue;
      const action = tr.querySelector(".gw-action").value;
      if (!action) throw new Error(`${t.name}: choose the VeroMesh action ${tr.dataset.tool} takes.`);
      const m = { action };
      tr.querySelectorAll("[data-arg]").forEach((x) => { if (x.value) m[x.dataset.arg] = x.value; });
      const fixed = tr.querySelector("[data-fixed]").value.trim();
      if (fixed && !m.currency) m.currencyValue = fixed;
      out.tools[tr.dataset.tool] = m;
    }
    return out;
  });
  return { targets };
}

async function loadTools() {
  gw.tools = {};
  await Promise.all(gw.targets.map(async (t) => {
    try { gw.tools[t.name] = await api(`/api/v1/gateway/targets/${encodeURIComponent(t.name)}/tools`); }
    catch (e) { gw.tools[t.name] = { tools: [], problem: e.message }; }
  }));
}

async function showGateway() {
  try {
    const [settings, actions] = await Promise.all([api("/api/v1/gateway/settings"), api("/api/v1/actions").catch(() => [])]);
    gw.targets = settings.targets;
    gw.actions = (actions || []).map((a) => ({ id: a.id, name: a.name })).sort((a, b) => (a.name || a.id).localeCompare(b.name || b.id));
    await loadTools();
    drawGateway();
  } catch (e) { say(e.message, "error"); }
}

function wireGateway() {
  $("#gw-add").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const t = { name: $("#gw-name").value.trim(), url: $("#gw-url").value.trim(), tools: {}, passThrough: [] };
    const header = $("#gw-header").value.trim();
    const secret = $("#gw-secret").value.trim();
    if (header || secret) {
      if (!header || !secret) { say("Give both the header and the environment variable, or neither.", "error"); return; }
      Object.assign(t, { header, secretEnv: secret });
    }
    if (gw.targets.some((x) => x.name === t.name)) { say(`There is already a system called ${t.name}.`, "error"); return; }
    gw.targets.push(t);
    ev.target.reset();
    drawGateway();
    say(`${t.name} added; save to list its tools.`, "ok");
  });
  $("#gw-save").addEventListener("click", async () => {
    try {
      const saved = await api("/api/v1/gateway/settings", { method: "PUT", body: collectGateway() });
      gw.targets = saved.targets;
      await loadTools();
      drawGateway();
      say("Gateway settings saved.", "ok");
    } catch (e) { say(e.message, "error"); }
  });
  $("#gw-run").addEventListener("click", async () => {
    try { const r = await api("/api/v1/gateway/run", { method: "POST" }); say(`Sent ${r.released} held call(s).`, "ok"); }
    catch (e) { say(e.message, "error"); }
  });
}

// ------------------------------------------------------------------ governance

const CADENCE = [
  ["default", "Any other fact"],
  ["ownershipFields", "Who owns or stewards something"],
  ["authorities", "Authorities and their limits"],
  ["co-approvals", "Co-approvals"],
  ["access-exceptions", "Access exceptions"],
  ["people", "People"],
  ["roles", "Roles"],
  ["ai-use-cases", "AI use cases"],
];
const gov = { builtIn: null };

function checks(box, fields, chosen, name, labels) {
  box.replaceChildren(...fields.map((f) => {
    const l = el("label", "inline");
    const c = el("input");
    c.type = "checkbox";
    c.name = name;
    c.value = f;
    c.checked = chosen.includes(f);
    l.title = VMHelp.fieldHelp("people", f) || `The people field ${(labels && labels[f]) || f}.`;
    l.append(c, document.createTextNode(" " + ((labels && labels[f]) || f)));
    return l;
  }));
}

const checked = (box) => Array.from(box.querySelectorAll("input:checked")).map((c) => c.value);

function fillGovernance(g) {
  gov.builtIn = g.builtIn;
  $("#g-usecase").value = String(g.requireUseCase);
  $("#g-impact").value = g.unmappedImpact;
  $("#g-attested").textContent = g.requireAttested
    ? "The facts behind an agent's authority must be attested and current. This is not set here."
    : "Attested facts are NOT required: this install is for demonstrations on unreviewed data (VEROMESH_DECISION_REQUIRES_ATTESTED). This is not set here.";
  $("#g-attested").className = g.requireAttested ? "meta" : "message error";
  checks($("#g-people"), g.peopleFields, g.personalFields, "people", g.peopleFieldLabels);
  const same = g.agentPersonalFields === null;
  $("#g-agents-same").checked = same;
  checks($("#g-agents"), g.peopleFields, same ? g.personalFields : g.agentPersonalFields, "agents", g.peopleFieldLabels);
  $("#g-agents").hidden = same;
  $("#g-agents-lead").hidden = same;
  $("#g-querylog").value = g.queryLog;
  $("#g-tz").value = g.timeZone;
  $("#g-objection").value = String(g.objectionBusinessDays);
  $("#g-notice").value = String(g.decisionNoticeDays);
  $("#g-cadence").replaceChildren(...CADENCE.map(([k, label]) => {
    const l = el("label", null, label);
    l.title = k === "default"
      ? "Days before any other kind of fact must be attested again."
      : `Days before ${label.toLowerCase()} must be attested again. ${VMHelp.typeHelp(k)}`.trim();
    const i = el("input");
    i.type = "number";
    i.min = "7";
    i.max = "1825";
    i.step = "1";
    i.required = true;
    i.dataset.key = k;
    i.value = String(g.cadenceDays[k]);
    l.append(i);
    return l;
  }));
}

async function showGovernance() {
  try { await VMHelp.load(); fillGovernance(await api("/api/v1/governance/settings")); } catch (e) { say(e.message, "error"); }
}

function wireGovernance() {
  $("#g-agents-same").addEventListener("change", () => {
    const same = $("#g-agents-same").checked;
    $("#g-agents").hidden = same;
    $("#g-agents-lead").hidden = same;
  });
  $("#g-defaults").addEventListener("click", () => {
    if (!gov.builtIn) return;
    $("#g-objection").value = String(gov.builtIn.objectionBusinessDays);
    $("#g-notice").value = String(gov.builtIn.decisionNoticeDays);
    document.querySelectorAll("#g-cadence input").forEach((i) => { i.value = String(gov.builtIn.cadenceDays[i.dataset.key]); });
    say("The owners' rules as shipped are filled in: save to use them.", "ok");
  });
  $("#governance-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const cadence = {};
    document.querySelectorAll("#g-cadence input").forEach((i) => { cadence[i.dataset.key] = Number(i.value); });
    const body = {
      requireUseCase: $("#g-usecase").value === "true",
      unmappedImpact: $("#g-impact").value,
      personalFields: checked($("#g-people")),
      agentPersonalFields: $("#g-agents-same").checked ? null : checked($("#g-agents")),
      queryLog: $("#g-querylog").value,
      timeZone: $("#g-tz").value.trim(),
      objectionBusinessDays: Number($("#g-objection").value),
      decisionNoticeDays: Number($("#g-notice").value),
      cadenceDays: cadence,
    };
    try { fillGovernance(await api("/api/v1/governance/settings", { method: "PUT", body })); say("Governance settings saved; they are on the decision log.", "ok"); }
    catch (e) { say(e.message, "error"); }
  });
}

// ------------------------------------------------------------------ lineage

const REASON = { nightly: "Nightly", "lineage changed": "After DataHub reported lineage changes", requested: "Run from here" };

function lineageLast(o) {
  const box = $("#lineage-last");
  const last = o.last;
  if (!last) { box.replaceChildren(el("div", "empty", "Not run yet.")); return; }
  const parts = [];
  const head = el("p", "meta", `${when(last.at)} · ${REASON[last.reason] || last.reason}`);
  parts.push(head);
  if (last.error) {
    parts.push(el("p", null, "DataHub's lineage could not be read: " + last.error));
    parts.push(el("p", "meta", "Check VeroMesh's DataHub connection (VEROMESH_DATAHUB_GMS_URL and its token). Where VeroMesh cannot reach DataHub, run the datahub-lineage connector instead (docs/connectors.md)."));
    box.replaceChildren(...parts);
    return;
  }
  const flows = Object.entries(last.flows || {}).flatMap(([from, to]) => Object.entries(to).map(([t, n]) => [from, t, n]));
  const tiles = el("div", "tiles");
  const tile = (label, value, detail) => { const t = el("div", "tile"); t.append(el("div", "label", label), el("div", "value", value), el("div", "detail", detail)); return t; };
  tiles.append(
    tile("Datasets read", num(last.datasets || 0), `${num(last.placed || 0)} placed on systems`),
    tile("Flows between systems", num(flows.length), last.written ? "Written as source datahub-lineage" : "Not written"),
    tile("Lineage changes reported", num(o.changesSeen || 0), "Since this copy of VeroMesh started"),
  );
  parts.push(tiles);
  for (const p of last.problems || []) parts.push(el("div", "message error", p));
  if (flows.length) {
    parts.push(el("h3", null, "Flows"));
    const table = el("table");
    const hr = el("tr");
    for (const h of ["From system", "To system", "Datasets"]) hr.append(el("th", null, h));
    table.append(hr);
    for (const [from, to, n] of flows) { const tr = el("tr"); tr.append(el("td", null, from), el("td", null, to), el("td", null, num(n))); table.append(tr); }
    parts.push(table);
  }
  const unplaced = Object.entries(last.unplaced || {});
  if (unplaced.length) {
    parts.push(el("h3", null, "Platforms no system claims"));
    parts.push(el("p", "meta", "Datasets on these platforms are not on any system. Add the platform to a system's catalog platforms if its data matters to the flows."));
    const table = el("table");
    const hr = el("tr");
    for (const h of ["Platform", "Datasets"]) hr.append(el("th", null, h));
    table.append(hr);
    for (const [p, n] of unplaced) { const tr = el("tr"); tr.append(el("td", "mono", p), el("td", null, num(n))); table.append(tr); }
    parts.push(table);
  }
  box.replaceChildren(...parts);
}

async function showLineage() {
  try {
    const o = await api("/api/v1/catalog/lineage");
    $("#l-enabled").value = String(o.enabled);
    $("#l-at").value = o.nightlyAt;
    $("#l-settle").value = String(Math.round(o.settleSeconds));
    $("#l-zone").textContent = `(${o.timeZone})`;
    $("#l-next").textContent = o.nextNightly ? `Next nightly run: ${when(o.nextNightly)}.` : "Off: it runs only when you run it from here.";
    lineageLast(o);
  } catch (e) { say(e.message, "error"); }
}

function wireLineage() {
  $("#lineage-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      const body = { enabled: $("#l-enabled").value === "true", nightlyAt: $("#l-at").value, settleSeconds: Number($("#l-settle").value) };
      const s = await api("/api/v1/catalog/lineage/settings", { method: "PUT", body });
      say(s.enabled ? `Saved. The lineage roll-up is on: nightly at ${s.nightlyAt} and after changes.` : "Saved. The lineage roll-up is off.", "ok");
      showLineage();
    } catch (e) { say(e.message, "error"); }
  });
  $("#l-run").addEventListener("click", async () => {
    try {
      const r = await api("/api/v1/catalog/lineage/run", { method: "POST" });
      const n = Object.values(r.flows || {}).reduce((a, to) => a + Object.keys(to).length, 0);
      say(r.written ? `Rolled up ${num(r.datasets)} datasets: ${count(n, "flow", "flows")} between systems.` : `Nothing written: ${(r.problems || []).join("; ")}`, r.written ? "ok" : "error");
    } catch (e) { say(e.message, "error"); }
    showLineage();
  });
}

// ------------------------------------------------------------------ Model map colours

const PALETTE_MAP = [["background", "Background"], ["edge", "Arrows"], ["text", "Text"]];

function swatch(group, key, label, value) {
  const l = el("label", "swatch-field");
  const i = el("input");
  i.type = "color";
  i.value = value;
  i.dataset.group = group;
  i.dataset.key = key;
  const hex = el("code", null, value.toUpperCase());
  i.addEventListener("input", () => { hex.textContent = i.value.toUpperCase(); });
  l.title = group === "types"
    ? `The colour of ${label} on the Model map. ${VMHelp.typeHelp(key)}`.trim()
    : group === "attestation" ? `The halo colour of entities whose facts are ${key}.` : `The map's ${label.toLowerCase()} colour.`;
  l.append(i, el("span", null, label), hex);
  return l;
}

async function showPalette() {
  try {
    await VMHelp.load();
    const [p, model] = await Promise.all([api("/api/v1/graph/palette"), api("/api/v1/graph/model?format=json")]);
    const names = Object.fromEntries(model.nodes.map((n) => [n.id, n.label]));
    $("#p-types").replaceChildren(...Object.entries(p.types).map(([t, c]) => swatch("types", t, `${names[t] || t} (${p.shapes[t] || "ellipse"})`, c)));
    $("#p-attestation").replaceChildren(...Object.entries(p.attestation).map(([s, c]) => swatch("attestation", s, s, c)));
    $("#p-map").replaceChildren(...PALETTE_MAP.map(([k, label]) => swatch("map", k, label, p[k])));
  } catch (e) { say(e.message, "error"); }
}

// Importance: each type's rule, as a choice of "what depends on it", one kind of reference to
// it, or one of its fields; a slider mixes the rule with what depends on it.

function importanceRow(t, opt, rule) {
  const tr = el("tr");
  const sel = el("select");
  sel.dataset.type = t;
  sel.append(new Option("What depends on it", "dependents"));
  for (const o of opt.inbound) sel.append(new Option(`References: ${o.label}`, `inbound|${o.from}|${o.field}`));
  for (const o of opt.value) sel.append(new Option(`${o.label}${o.kind === "ranked" ? ` (${o.values.join(" < ")})` : ""}`, `value|${o.field}`));
  sel.value = rule.rule === "inbound" ? `inbound|${rule.from}|${rule.field}` : rule.rule === "value" ? `value|${rule.field}` : "dependents";
  const mix = el("input");
  mix.type = "range";
  mix.min = "0";
  mix.max = "100";
  mix.step = "5";
  mix.value = String(Math.round((rule.rule === "dependents" ? 1 : rule.weight) * 100));
  const out = el("span", "meta");
  const show = () => {
    mix.disabled = sel.value === "dependents";
    out.textContent = mix.disabled ? "" : `${mix.value}% the rule, ${100 - Number(mix.value)}% what depends on it`;
  };
  mix.addEventListener("input", show);
  sel.addEventListener("change", show);
  show();
  const cell = el("td");
  cell.append(mix, out);
  sel.title = "What sets this type's planet size: what depends on it, references of one kind, or one of its fields.";
  mix.title = "How much the chosen rule counts against what depends on it.";
  const name = el("td", null, opt.label);
  name.title = VMHelp.typeHelp(t);
  tr.append(name, el("td"), cell);
  tr.children[1].append(sel);
  tr.dataset.type = t;
  return tr;
}

async function showImportance() {
  try {
    await VMHelp.load();
    const r = await api("/api/v1/graph/importance");
    $("#imp-rows").replaceChildren(...Object.entries(r.options).map(([t, opt]) => importanceRow(t, opt, r.types[t])));
    $("#imp-system").value = r.systemSize;
  } catch (e) { say(e.message, "error"); }
}

function wireImportance() {
  $("#importance-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const types = {};
    document.querySelectorAll("#imp-rows tr").forEach((tr) => {
      const v = tr.querySelector("select").value.split("|");
      const w = Number(tr.querySelector("input[type=range]").value) / 100;
      if (v[0] === "dependents") types[tr.dataset.type] = { rule: "dependents" };
      else if (v[0] === "inbound") types[tr.dataset.type] = { rule: "inbound", from: v[1], field: v[2], weight: w };
      else types[tr.dataset.type] = { rule: "value", field: v[1], weight: w };
    });
    try {
      await api("/api/v1/graph/importance", { method: "PUT", body: { types, systemSize: Number($("#imp-system").value) } });
      say("Importance saved; the galaxy is laid out again the next time it is opened. On the decision log.", "ok");
      showImportance();
    } catch (e) { say(e.message, "error"); }
  });
  $("#imp-reset").addEventListener("click", async () => {
    try { await api("/api/v1/graph/importance", { method: "PUT", body: { reset: true } }); say("Every type's size follows what depends on it again.", "ok"); showImportance(); }
    catch (e) { say(e.message, "error"); }
  });
}

async function showConfidence() {
  try {
    const r = await api("/api/v1/graph/confidence");
    document.querySelectorAll("#confidence-form input[data-k]").forEach((i) => {
      const [a, b] = i.dataset.k.split(".");
      i.value = b ? r[a][b] : r[a];
    });
  } catch (e) { say(e.message, "error"); }
}

// Import: an ontology, vocabulary or capability map in OWL 2 / RDF or SKOS, previewed, loaded as a
// changeset, checked, then committed. Uploads are for administrators.

const imp = { changeset: null };
const FORMAT_OF = { ttl: "turtle", jsonld: "jsonld", json: "jsonld", rdf: "xml", owl: "xml", xml: "xml", nt: "nt" };

function importFormat(file) {
  if ($("#imp-format").value) return $("#imp-format").value;
  const ext = (file.name.split(".").pop() || "").toLowerCase();
  return FORMAT_OF[ext] || "turtle";
}

async function importSend(preview) {
  const file = $("#imp-file").files[0];
  if (!file) throw new Error("Choose a file.");
  const source = $("#imp-source").value.trim();
  if (!/^[a-z0-9][a-z0-9-]{0,62}$/.test(source)) throw new Error("The source name is lowercase letters, digits and hyphens.");
  const q = new URLSearchParams({ source, format: importFormat(file) });
  if ($("#imp-skos").value) q.set("skosAs", $("#imp-skos").value);
  if (preview) q.set("preview", "true");
  const headers = { "Content-Type": "text/plain" };
  const t = token();
  if (t) headers.Authorization = "Bearer " + t;
  const r = await fetch(`/api/v1/import/standards?${q}`, { method: "POST", headers, body: await file.text() });
  const data = await r.json().catch(() => null);
  if (!r.ok) throw new Error((data && typeof data.detail === "string" && data.detail) || `${r.status} ${r.statusText}`);
  return data;
}

function importReport(got, check) {
  const box = $("#imp-report");
  const parts = [];
  const tiles = el("div", "tiles");
  const tile = (label, value, detail, help) => {
    const t = el("div", "tile");
    t.title = help;
    t.append(el("div", "label", label), el("div", "value", value), el("div", "detail", detail));
    return t;
  };
  const mapped = Object.entries(got.mapped || {});
  tiles.append(
    tile("Read", num(got.triples), "statements in the file", "How many RDF statements (triples) the file holds."),
    tile("Fit the model", num(got.items), mapped.map(([t, n]) => `${num(n)} ${t}`).join(" · ") || "nothing", "Entities that fit the model's types, by type."),
    tile("Do not fit", num((got.unmapped.classes || []).length + (got.unmapped.properties || []).length), `${num((got.unmapped.classes || []).length)} classes · ${num((got.unmapped.properties || []).length)} properties · ${num(got.unmapped.concepts || 0)} concepts`, "Not loaded: listed below for a steward to place."),
  );
  parts.push(tiles);
  const theirs = Object.entries(got.classesMapped || {});
  if (theirs.length) {
    parts.push(el("h2", "section", "The organization's classes, read as the model's types"));
    const ul = el("ul");
    for (const [iri, t] of theirs) ul.append(el("li", null, `${iri} → ${t}`));
    parts.push(ul);
  }
  if (check) {
    parts.push(el("h2", "section", "Checked against the whole model"));
    const s = check.summary || {};
    parts.push(el("p", check.valid ? "meta" : "message error",
      check.valid
        ? `Ready to commit: ${num(s.upserts)} to add or update; ${num(s.warnings)} warnings (shown below), no errors.`
        : `Not ready: ${num(s.errors)} errors and ${num(s.violations)} rule violations to put right in the file first.`));
    const rows = [...(check.errors || []), ...(check.violations || []), ...(check.warnings || [])].slice(0, 200);
    if (rows.length) {
      const table = el("table");
      const head = el("tr");
      for (const h of ["Type", "ID", "Severity", "What"]) head.append(el("th", null, h));
      table.append(head);
      for (const w of rows) {
        const tr = el("tr");
        tr.append(el("td", null, w.type || ""), el("td", null, w.id || ""), el("td", null, w.severity || "Error"), el("td", null, w.message || w.detail || ""));
        table.append(tr);
      }
      parts.push(table);
    }
  } else if (got.preview && got.preview.length) {
    parts.push(el("h2", "section", `What would come in${got.items > got.preview.length ? ` (the first ${got.preview.length} of ${num(got.items)})` : ""}`));
    const table = el("table");
    const head = el("tr");
    for (const h of ["Type", "ID", "Name"]) head.append(el("th", null, h));
    table.append(head);
    for (const it of got.preview) {
      const tr = el("tr");
      tr.append(el("td", null, it.type), el("td", null, it.entity.id || "(generated)"), el("td", null, it.entity.name || ""));
      table.append(tr);
    }
    parts.push(table);
  }
  const un = got.unmapped || {};
  if ((un.classes || []).length || (un.properties || []).length || un.concepts) {
    parts.push(el("h2", "section", "Not loaded: for a steward to place"));
    if (un.concepts) parts.push(el("p", "meta", `${num(un.concepts)} SKOS concepts${(un.schemes || []).length ? ` in ${un.schemes.join(", ")}` : ""}: choose what they are under "SKOS concepts are" to load them.`));
    const table = el("table");
    const head = el("tr");
    for (const h of ["Kind", "IRI", "Count"]) head.append(el("th", null, h));
    table.append(head);
    for (const c of un.classes || []) {
      const tr = el("tr");
      tr.append(el("td", null, "Class"), el("td", null, c.label ? `${c.label} (${c.iri})` : c.iri), el("td", null, `${num(c.individuals)} individuals`));
      table.append(tr);
    }
    for (const p of un.properties || []) {
      const tr = el("tr");
      tr.append(el("td", null, "Property"), el("td", null, p.iri), el("td", null, `${num(p.uses)} uses`));
      table.append(tr);
    }
    if (table.children.length > 1) parts.push(table);
  }
  box.replaceChildren(...parts);
}

// Documents: read for candidate facts, each with its fit; the ticked ones are proposed as the
// document source's claims (issue #147).

const doc = { changeset: null, candidates: [] };

async function documentSend(params) {
  const file = $("#doc-file").files[0];
  if (!file) throw new Error("Choose a file.");
  const source = $("#doc-source").value.trim();
  if (!/^[a-z0-9][a-z0-9-]{0,62}$/.test(source)) throw new Error("The source name is lowercase letters, digits and hyphens.");
  const q = new URLSearchParams({ source, filename: file.name, ...params });
  const headers = { "Content-Type": "application/octet-stream" };
  const t = token();
  if (t) headers.Authorization = "Bearer " + t;
  const r = await fetch(`/api/v1/import/documents?${q}`, { method: "POST", headers, body: await file.arrayBuffer() });
  const data = await r.json().catch(() => null);
  if (!r.ok) throw new Error((data && typeof data.detail === "string" && data.detail) || `${r.status} ${r.statusText}`);
  return data;
}

function documentReport(got) {
  const box = $("#doc-report");
  doc.candidates = got.candidates;
  const parts = [el("p", "meta", `${count(got.candidates.length, "candidate fact", "candidate facts")} in ${count(got.blocks, "block", "blocks")} (tables and "Field: value" groups). Those with a fit of 50 or more are ticked.`)];
  if (got.candidates.length) {
    const table = el("table");
    const head = el("tr");
    for (const [h, help] of [["", "Tick to propose it"], ["Type", "The model's type it was read as"], ["Name", "Its name, from the document"], ["Fit", "0 to 100: how surely it is that type, and how much of it the model recognized"], ["In the model", "New, or the entity it updates (matched by name or ID)"], ["Where", "Where in the document it was found"], ["Notes", "What did not match: unknown headings, names that are nothing in the model, values outside a field's list"]]) {
      const th = el("th", null, h);
      th.title = help;
      head.append(th);
    }
    table.append(head);
    got.candidates.forEach((c, i) => {
      const tr = el("tr");
      const cb = el("input");
      cb.type = "checkbox";
      cb.checked = c.fit >= 0.5;
      cb.dataset.i = String(i);
      const td = el("td");
      td.append(cb);
      tr.append(td, el("td", null, c.type), el("td", null, c.entity.name), el("td", null, String(Math.round(c.fit * 100))), el("td", null, c.status), el("td", null, c.where), el("td", null, c.notes.join("; ")));
      table.append(tr);
    });
    parts.push(table);
  }
  if ((got.unplaced || []).length) {
    parts.push(el("h2", "section", "Not placed: no type fits"));
    const ul = el("ul");
    for (const u of got.unplaced) ul.append(el("li", null, `${u.where}${u.title ? ` (${u.title})` : ""}: ${u.headings.join(", ")}`));
    parts.push(ul);
  }
  box.replaceChildren(...parts);
  $("#doc-load").hidden = !got.candidates.length;
  $("#doc-commit").hidden = true;
}

function wireDocuments() {
  $("#doc-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try { documentReport(await documentSend({ preview: "true" })); say("Read only: nothing was loaded.", "ok"); }
    catch (e) { say(e.message, "error"); }
  });
  $("#doc-load").addEventListener("click", async () => {
    const picks = [...document.querySelectorAll("#doc-report input[type=checkbox]:checked")].map((x) => x.dataset.i);
    if (!picks.length) { say("Tick at least one candidate.", "error"); return; }
    try {
      const got = await documentSend({ only: picks.join(",") });
      doc.changeset = got.changeset;
      const check = await api(`/api/v1/changesets/${encodeURIComponent(got.changeset)}/validate`, { method: "POST" });
      const s = check.summary || {};
      $("#doc-commit").hidden = !check.valid;
      say(check.valid
        ? `Loaded ${num(got.loaded)} and checked: ${num(s.warnings)} warnings, no errors. Commit to propose them.`
        : `Loaded, but the check found ${num(s.errors + s.violations)} errors: ${[...(check.errors || []), ...(check.violations || [])].slice(0, 3).map((x) => x.message).join("; ")}`, check.valid ? "ok" : "error");
    } catch (e) { say(e.message, "error"); }
  });
  $("#doc-commit").addEventListener("click", async () => {
    if (!doc.changeset) return;
    try {
      const r = await api(`/api/v1/changesets/${encodeURIComponent(doc.changeset)}/commit`, { method: "POST" });
      $("#doc-commit").hidden = true;
      doc.changeset = null;
      say(`Proposed: ${num((r.summary || {}).upserts)} facts from ${r.source}. They wait for their owners' attestation (steward screen, Facts to confirm).`, "ok");
    } catch (e) { say(e.message, "error"); }
  });
}

// ------------------------------------------------------------------ the AI model

const AI_STATUS = {
  reference: ["VeroMesh reference", "ok", "What VeroMesh is built and tested on, and would deploy."],
  allowed: ["Allowed", "ok", "Known, of acceptable origin; its licence fits, or it is a service you contract for."],
  review: ["Read its licence", "warn", "Of acceptable origin, under terms of its own: read them before use."],
  caution: ["Developer based in China", "warn", "Allowed after a warning; VeroMesh does not build on it or deploy it."],
  unknown: ["Origin unknown", "warn", "Its origin cannot be told from its name: check its model card."],
};

function aiBadge(c) {
  const [label, kind, help] = AI_STATUS[c.status] || [c.status, "", ""];
  const b = el("span", `value ${kind}`, label);
  b.title = help;
  return b;
}

function aiRow(c, extra) {
  const tr = el("tr");
  const who = c.developer ? `${c.developer} (${c.country})` : "…";
  for (const v of [c.model, c.family || "…", who, c.licence || "…"]) tr.append(el("td", null, v));
  const td = el("td");
  td.append(aiBadge(c));
  if (c.warning) td.title = c.warning;
  tr.append(td);
  if (extra !== undefined) tr.append(el("td", "meta", extra));
  return tr;
}

function aiTable(rows, extraHead) {
  const t = el("table", "importance-table");
  const head = el("tr");
  for (const h of ["Model", "Family", "Developer", "Licence", "VeroMesh regards it as"].concat(extraHead ? [extraHead] : [])) head.append(el("th", null, h));
  t.append(head, ...rows);
  return t;
}

function aiShow(v) {
  $("#ai-endpoint").value = v.endpoint || "";
  $("#ai-model").value = v.model || "";
  $("#ai-enabled").checked = !!v.enabled;
  const box = $("#ai-current");
  const parts = [];
  if (v.classification) {
    const c = v.classification;
    const p = el("p");
    p.append(el("b", null, `${c.model}: `), aiBadge(c), document.createTextNode(c.developer ? `  ${c.family}, from ${c.developer} (${c.country}); ${c.licence}.` : ""));
    parts.push(p);
    if (c.warning) parts.push(el("p", "meta", c.warning));
    if (v.confirmedBy) parts.push(el("p", "meta", `Chosen after the warning by ${v.confirmedBy} on ${(v.confirmedAt || "").slice(0, 10)}.`));
  }
  parts.push(el("p", "meta", `${v.enabled ? "On" : "Off"}. ${v.keySet ? "A key is set in the install's secrets." : "No key is set: the endpoint is called without one (api.ai.existingSecret in the Helm chart sets one)."}`));
  box.replaceChildren(...parts);
  $("#ai-reference").replaceChildren(aiTable(v.reference.map((r) => aiRow(r, r.use)), "Use"));
}

async function showAi() {
  try { aiShow(await api("/api/v1/ai/model")); } catch (e) { say(e.message, "error"); }
}

async function aiSave(confirm) {
  const body = { endpoint: $("#ai-endpoint").value.trim(), model: $("#ai-model").value.trim(), enabled: $("#ai-enabled").checked };
  if (confirm) body.confirm = true;
  try {
    aiShow(await api("/api/v1/ai/model", { method: "PUT", body }));
    $("#ai-confirm").hidden = true;
    say("Saved. On the decision log.", "ok");
  } catch (e) {
    if (e.status === 409 && e.detail && e.detail.needsConfirm) {
      $("#ai-confirm-text").textContent = e.detail.warning;
      $("#ai-confirm").hidden = false;
      return;
    }
    say(e.message, "error");
  }
}

function wireAi() {
  $("#ai-form").addEventListener("submit", (ev) => { ev.preventDefault(); aiSave(false); });
  $("#ai-confirm-yes").addEventListener("click", () => aiSave(true));
  $("#ai-confirm-no").addEventListener("click", () => { $("#ai-confirm").hidden = true; $("#ai-model").focus(); });
  $("#ai-check").addEventListener("click", async () => {
    try {
      const r = await api("/api/v1/ai/model/check", { method: "POST" });
      const parts = [];
      if (!r.reachable) parts.push(el("p", "value bad", `Could not reach ${r.endpoint}: ${r.error}`));
      else {
        const a = r.answer;
        parts.push(el("p", a ? (a.ok ? "value ok" : "value bad") : "meta", a ? (a.ok ? `The model answered: “${a.reply}”${a.reportedModel ? ` (as ${a.reportedModel})` : ""}.` : `The model did not answer: ${a.error}`) : "Set a model to have it answer a question."));
        if (a && a.reportedClassification) parts.push(el("p", "meta", `The endpoint says the answer came from ${a.reportedModel}: ${a.reportedClassification.warning || (AI_STATUS[a.reportedClassification.status] || [""])[0]}.`));
        parts.push(el("h2", "section", `What ${r.endpoint} offers (${r.models.length})`), aiTable(r.models.map((c) => aiRow(c))));
        $("#ai-models").replaceChildren(...r.models.map((c) => new Option(c.model)));
      }
      $("#ai-checked").replaceChildren(...parts);
    } catch (e) { say(e.message, "error"); }
  });
}

// ------------------------------------------------------------------ data contracts (ODCS)

const odcs = { changeset: null };

async function odcsSend(preview) {
  const file = $("#odcs-file").files[0];
  if (!file) throw new Error("Choose a contract file.");
  const source = $("#odcs-source").value.trim();
  if (!/^[a-z0-9][a-z0-9-]{0,62}$/.test(source)) throw new Error("The source name is lowercase letters, digits and hyphens.");
  const q = new URLSearchParams({ source });
  if (preview) q.set("preview", "true");
  const dp = $("#odcs-product").value.trim();
  if (dp) q.set("dataProduct", dp);
  const headers = { "Content-Type": "application/yaml" };
  const t = token();
  if (t) headers.Authorization = "Bearer " + t;
  const r = await fetch(`/api/v1/import/contracts?${q}`, { method: "POST", headers, body: await file.arrayBuffer() });
  const data = await r.json().catch(() => null);
  if (!r.ok) throw new Error((data && typeof data.detail === "string" && data.detail) || `${r.status} ${r.statusText}`);
  return data;
}

function odcsReport(got) {
  const c = got.contract;
  const head = el("p", null, `${c.name}${c.version ? ` ${c.version}` : ""}${c.status ? ` (${c.status})` : ""}, for data product ${c.dataProduct}: ${num(got.fields.length)} fields, ${num(got.bound)} bound to a data element, ${num(got.unbound)} not.`);
  const t = el("table", "importance-table");
  const hr = el("tr");
  for (const h of ["Field", "Data element", "Bound by", "Problems"]) hr.append(el("th", null, h));
  t.append(hr);
  for (const f of got.fields) {
    const tr = el("tr");
    tr.append(el("td", null, f.field), el("td", null, f.dataElement || "…"), el("td", "meta", f.boundBy || ""));
    const p = el("td", f.problems.length ? "value warn" : "value ok", f.problems.length ? f.problems.join("; ") : "none");
    tr.append(p);
    t.append(tr);
  }
  const parts = [head, t];
  for (const n of got.notes || []) parts.push(el("p", "meta", n));
  $("#odcs-report").replaceChildren(...parts);
}

function wireContracts() {
  $("#odcs-file").addEventListener("change", () => { odcs.changeset = null; $("#odcs-commit").hidden = true; });
  $("#odcs-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try { odcsReport(await odcsSend(true)); $("#odcs-commit").hidden = true; say("Preview only: nothing was loaded.", "ok"); }
    catch (e) { say(e.message, "error"); }
  });
  $("#odcs-load").addEventListener("click", async () => {
    try {
      const got = await odcsSend(false);
      odcsReport(got);
      odcs.changeset = got.changeset;
      const check = await api(`/api/v1/changesets/${encodeURIComponent(got.changeset)}/validate`, { method: "POST" });
      $("#odcs-commit").hidden = !check.valid;
      say(check.valid ? "Loaded and checked. Commit to put it in the model." : `Loaded, but the check found errors: ${[...(check.errors || []), ...(check.violations || [])].slice(0, 3).map((x) => x.message).join("; ")}`, check.valid ? "ok" : "error");
    } catch (e) { say(e.message, "error"); }
  });
  $("#odcs-commit").addEventListener("click", async () => {
    if (!odcs.changeset) return;
    try {
      const r = await api(`/api/v1/changesets/${encodeURIComponent(odcs.changeset)}/commit`, { method: "POST" });
      $("#odcs-commit").hidden = true;
      odcs.changeset = null;
      say(`Committed: ${num((r.summary || {}).upserts)} entities from ${r.source}. Problems are findings for the data product's owner.`, "ok");
    } catch (e) { say(e.message, "error"); }
  });
}

function wireImport() {
  $("#imp-file").addEventListener("change", () => {
    const f = $("#imp-file").files[0];
    if (f && !$("#imp-source").value) $("#imp-source").value = f.name.replace(/\.[^.]+$/, "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 63);
    imp.changeset = null;
    $("#imp-commit").hidden = true;
  });
  $("#imp-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try { importReport(await importSend(true)); $("#imp-commit").hidden = true; say("Preview only: nothing was loaded.", "ok"); }
    catch (e) { say(e.message, "error"); }
  });
  $("#imp-load").addEventListener("click", async () => {
    try {
      const got = await importSend(false);
      if (!got.changeset) { importReport(got); say("Nothing in the file fits the model's types, so nothing was loaded.", "error"); return; }
      imp.changeset = got.changeset;
      const check = await api(`/api/v1/changesets/${encodeURIComponent(got.changeset)}/validate`, { method: "POST" });
      importReport(got, check);
      $("#imp-commit").hidden = !check.valid;
      say(check.valid ? "Loaded and checked. Commit to put it in the model." : "Loaded, but the check found errors: nothing will be committed.", check.valid ? "ok" : "error");
    } catch (e) { say(e.message, "error"); }
  });
  $("#imp-commit").addEventListener("click", async () => {
    if (!imp.changeset) return;
    try {
      const r = await api(`/api/v1/changesets/${encodeURIComponent(imp.changeset)}/commit`, { method: "POST" });
      $("#imp-commit").hidden = true;
      imp.changeset = null;
      say(`Committed: ${num((r.summary || {}).upserts)} entities from ${r.source}. Their facts wait for their owners' attestation (steward screen, Facts to confirm).`, "ok");
    } catch (e) { say(e.message, "error"); }
  });
}

function wireConfidence() {
  $("#confidence-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const body = {};
    document.querySelectorAll("#confidence-form input[data-k]").forEach((i) => {
      const [a, b] = i.dataset.k.split(".");
      if (b) (body[a] = body[a] || {})[b] = Number(i.value);
      else body[a] = Number(i.value);
    });
    try {
      await api("/api/v1/graph/confidence", { method: "PUT", body });
      say("Confidence saved; the solar view is laid out again the next time it is opened. On the decision log.", "ok");
      showConfidence();
    } catch (e) { say(e.message, "error"); }
  });
  $("#conf-reset").addEventListener("click", async () => {
    try { await api("/api/v1/graph/confidence", { method: "PUT", body: { reset: true } }); say("Confidence is worked out as VeroMesh's defaults again.", "ok"); showConfidence(); }
    catch (e) { say(e.message, "error"); }
  });
}

function wirePalette() {
  $("#palette-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const body = { types: {}, attestation: {} };
    document.querySelectorAll("#palette-form input[type=color]").forEach((i) => {
      const v = i.value.toUpperCase();
      if (i.dataset.group === "map") body[i.dataset.key] = v;
      else body[i.dataset.group][i.dataset.key] = v;
    });
    try { await api("/api/v1/graph/palette", { method: "PUT", body }); say("Model map colours saved; they are on the decision log.", "ok"); showPalette(); }
    catch (e) { say(e.message, "error"); }
  });
  $("#p-reset").addEventListener("click", async () => {
    try { await api("/api/v1/graph/palette", { method: "PUT", body: { reset: true } }); say("The Model map is back to VeroMesh's palette.", "ok"); showPalette(); }
    catch (e) { say(e.message, "error"); }
  });
}

// ------------------------------------------------------------------ tabs and start

const SHOW = { ai: showAi, licence: showLicence, usage: showUsage, notices: showNotices, gateway: showGateway, lineage: showLineage, governance: showGovernance, import: () => {}, mapcolours: () => { showPalette(); showImportance(); showConfidence(); } };

function openTab(name) {
  document.querySelectorAll(".tabs button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === name)));
  document.querySelectorAll(".tab").forEach((s) => { s.hidden = s.id !== "tab-" + name; });
  SHOW[name]();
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
      state.me = await api("/api/v1/me");
      if (!state.me.roles.includes("admin")) { say("Administration is for administrators.", "error"); return; }
      $("#who").textContent = (state.me.person && state.me.person.name) || state.me.name || state.me.subject;
      const so = $("#signout");
      so.hidden = false;
      so.addEventListener("click", () => { store.del("vm.token"); store.del("vm.expires"); location.assign("/admin/"); });
    } else {
      $("#who").textContent = "Sign-in is off (development)";
    }
    document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => openTab(b.dataset.tab)));
    $("#licence-form").addEventListener("submit", loadLicence);
    wireUsage();
    wireNotices();
    wireGateway();
    wireLineage();
    wireGovernance();
    wirePalette();
    wireImportance();
    wireConfidence();
    wireImport();
    wireDocuments();
    wireAi();
    wireContracts();
    licenceBanner();
    openTab(SHOW[location.hash.slice(1)] ? location.hash.slice(1) : "licence");
  } catch (e) {
    say(e.message, "error");
  }
}

start();
