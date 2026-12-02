/* VeroMesh steward screen: the Model map. The galaxy (galaxy.js, three.js) draws every entity
   as a planet, flat (2D, the default) or to fly around (3D); Cytoscape.js draws the model view
   (the entity types and how they refer to each other) and the entity view (one entity and its
   neighbours, opened a step at a time). The libraries are bundled with the service
   (/common/vendor/graph.min.js), nothing is fetched from the internet. Colours and how
   importance is worked out come from Administration > Model map. */

const VMMap = (() => {
  const G = window.VMGraph;
  const m = { cy: null, palette: null, model: null, rules: null, view: "galaxy", focus: null, ready: false };
  const typeLabel = (t) => { const n = m.model && m.model.elements.nodes.find((x) => x.data.id === t); return n ? n.data.label : t; };

  const color = (type) => (m.palette.types[type] || m.palette.text);
  const ring = (status) => (m.palette.attestation[status] || m.palette.edge);
  const shape = (type) => (m.palette.shapes[type] || "ellipse");

  function clear() {
    if (m.cy) { m.cy.destroy(); m.cy = null; }
    if (window.VMGalaxy) VMGalaxy.stop();
    $("#map").replaceChildren();
    $("#map").style.background = m.palette.background;
  }

  function note(text) { $("#map-note").textContent = text || ""; }

  // ---------------------------------------------------------------- side panel

  function detail(d) {
    const box = $("#map-detail");
    const parts = [];
    const h = el("h3", null, d.typeLabel || d.label);
    h.style.textTransform = "none";
    h.style.fontSize = "16px";
    h.style.color = "var(--text)";
    parts.push(h);
    if (d.count !== undefined) {
      parts.push(el("p", null, `${count(d.count, "held", "held")} in the model.`));
      if (d.help) parts.push(el("p", "meta", d.help));
      const b = el("button", "link", "Show one of these and its neighbours");
      b.addEventListener("click", () => { $("#map-view").value = "entity"; $("#map-type").value = d.id; fillIds(); setView("entity"); });
      parts.push(b);
      box.replaceChildren(...parts);
      return;
    }
    parts[0].textContent = d.label;
    const dl = el("dl");
    const add = (k, v) => { if (v === undefined || v === null || v === "") return; dl.append(el("dt", null, k), el("dd", null, Array.isArray(v) ? v.join(", ") : String(v))); };
    add("Type", d.typeLabel);
    add("ID", d.entityId);
    add("Attestation", d.attestation);
    add("Findings", d.findings || 0);
    for (const [k, v] of Object.entries(d)) if (k.startsWith("attr_")) add(k.slice(5), v);
    if (d.withheld && d.withheld.length) add("Withheld", d.withheld);
    parts.push(dl);
    const go = el("button", "primary", "Centre the map here");
    go.addEventListener("click", () => openEntity(d.type, d.entityId));
    parts.push(go);
    if (d.more) {
      const ex = el("button", "secondary", `Open ${count(d.more, "more neighbour", "more neighbours")}`);
      ex.style.marginLeft = "8px";
      ex.addEventListener("click", () => expand(d.id));
      parts.push(ex);
    }
    box.replaceChildren(...parts);
  }

  function legend() {
    const box = $("#map-legend");
    const rows = [];
    const types = (m.model && m.model.elements.nodes.map((n) => n.data)) || [];
    for (const t of types) {
      const r = el("div", "row");
      const sw = el("span", "swatch");
      sw.style.background = color(t.id);
      r.append(sw, el("span", null, `${t.label} (${shape(t.id)})`));
      rows.push(r);
    }
    rows.push(el("h3", null, "Border: attestation"));
    for (const s of ["attested", "unconfirmed", "disputed", "expired"]) {
      const r = el("div", "row");
      const rg = el("span", "ring");
      rg.style.borderColor = ring(s);
      r.append(rg, el("span", null, s));
      rows.push(r);
    }
    rows.push(el("p", "meta", "⚠ n: findings that name the entity. +n: neighbours not shown yet (double-click to open)."));
    box.replaceChildren(...rows);
  }

  // ---------------------------------------------------------------- Cytoscape

  function style() {
    const p = m.palette;
    return [
      { selector: "node", style: {
        "background-color": (n) => color(n.data("type")),
        shape: (n) => shape(n.data("type")),
        label: "data(display)", color: p.text, "font-size": 11, "text-valign": "bottom", "text-margin-y": 4,
        "text-wrap": "wrap", "text-max-width": 140, "text-outline-color": p.background, "text-outline-width": 2,
        width: 26, height: 26, "border-width": 0,
      } },
      { selector: "node[attestation]", style: { "border-width": 3, "border-color": (n) => ring(n.data("attestation")) } },
      { selector: "node[?focus]", style: { width: 40, height: 40, "font-size": 13, "font-weight": "bold" } },
      { selector: "node[count]", style: { width: "data(size)", height: "data(size)", "font-size": 12 } },
      { selector: "node:selected", style: { "overlay-color": p.text, "overlay-opacity": 0.15, "overlay-padding": 6 } },
      { selector: "edge", style: {
        width: 1.2, "line-color": p.edge, "target-arrow-color": p.edge, "target-arrow-shape": "triangle",
        "curve-style": "bezier", "arrow-scale": 0.8, label: "", "font-size": 9, color: p.text,
        "text-outline-color": p.background, "text-outline-width": 2, "text-rotation": "autorotate",
      } },
      { selector: "edge[count]", style: { width: "data(weight)" } },
      { selector: "edge:selected, edge.hover", style: { label: "data(label)", "line-color": p.text, "target-arrow-color": p.text } },
      { selector: "edge[count]:selected, edge[count].hover", style: { label: "data(display)" } },
    ];
  }

  function display(d) {
    let s = d.label;
    if (d.findings) s += `  ⚠ ${d.findings}`;
    if (d.more) s += `  +${d.more}`;
    return s;
  }

  function cytoscape(elements, layout) {
    clear();
    m.cy = G.cytoscape({ container: $("#map"), elements, style: style(), wheelSensitivity: 0.3, minZoom: 0.05, maxZoom: 4 });
    m.cy.on("tap", "node", (e) => detail(e.target.data()));
    m.cy.on("dbltap", "node", (e) => { const d = e.target.data(); if (d.count !== undefined) return; if (d.more) expand(d.id); });
    m.cy.on("mouseover", "edge", (e) => e.target.addClass("hover"));
    m.cy.on("mouseout", "edge", (e) => e.target.removeClass("hover"));
    m.cy.layout(layout || { name: "fcose", quality: "default", animate: false, nodeRepulsion: 9000, idealEdgeLength: 110, padding: 30 }).run();
  }

  async function showModel() {
    m.model = await api("/api/v1/graph/model");
    const nodes = m.model.elements.nodes.map((n) => ({ data: { ...n.data, display: `${n.data.label} (${num(n.data.count)})`, size: 24 + Math.min(46, 7 * Math.log2(1 + n.data.count)) } }));
    const edges = m.model.elements.edges.filter((e) => e.data.source !== e.data.target || e.data.count).map((e) => ({ data: { ...e.data, display: e.data.count ? `${e.data.label} (${num(e.data.count)})` : "", weight: e.data.count ? 1 + Math.min(5, Math.log10(1 + e.data.count) * 1.6) : 0.6 } }));
    cytoscape({ nodes, edges });
    legend();
    note("Each entity type, with how many are held; each arrow is a kind of reference between types, with how many there are. Hover an arrow for its name.");
  }

  function entityElements(g, focusId) {
    const nodes = g.elements.nodes.map((n) => ({ data: { ...n.data, display: display(n.data), focus: n.data.id === focusId || undefined } }));
    const edges = g.elements.edges.map((e) => ({ data: e.data }));
    return { nodes, edges };
  }

  async function openEntity(type, id) {
    const depth = Number($("#map-depth").value || 2);
    m.focus = { type, id, depth };
    if ($("#map-view").value !== "entity") { $("#map-view").value = "entity"; setView("entity", true); }
    $("#map-type").value = type;
    $("#map-id").value = nameOf(type, id) && nameOf(type, id) !== id ? `${nameOf(type, id)} (${id})` : id;
    const g = await api(`/api/v1/graph?focus=${encodeURIComponent(type + "/" + id)}&depth=${depth}&limit=400`);
    cytoscape(entityElements(g, `${type}/${id}`));
    const f = m.cy.getElementById(`${type}/${id}`);
    if (f) { f.select(); detail(f.data()); }
    note(g.data.truncated ? "More neighbours than the map shows at once: open them from a node." : `${count(g.elements.nodes.length, "entity", "entities")} within ${depth} ${depth === 1 ? "step" : "steps"}.`);
  }

  async function expand(nodeId) {
    const [type, ...rest] = nodeId.split("/");
    const id = rest.join("/");
    const g = await api(`/api/v1/graph?focus=${encodeURIComponent(type + "/" + id)}&depth=1&limit=200`);
    const have = new Set(m.cy.nodes().map((n) => n.id()));
    const add = entityElements(g, m.focus && `${m.focus.type}/${m.focus.id}`);
    const fresh = add.nodes.filter((n) => !have.has(n.data.id));
    m.cy.add(fresh);
    m.cy.add(add.edges.filter((e) => !m.cy.getElementById(e.data.id).length));
    const opened = m.cy.getElementById(nodeId);
    opened.data("more", 0);
    opened.data("display", display(opened.data()));
    const pos = opened.position();
    fresh.forEach((n) => m.cy.getElementById(n.data.id).position({ x: pos.x + (Math.random() - 0.5) * 80, y: pos.y + (Math.random() - 0.5) * 80 }));
    m.cy.layout({ name: "fcose", quality: "default", randomize: false, animate: true, animationDuration: 400, nodeRepulsion: 9000, idealEdgeLength: 110, fit: false }).run();
    note(`Opened ${count(fresh.length, "neighbour", "neighbours")} of ${opened.data("label")}.`);
  }

  // ---------------------------------------------------------------- the galaxy

  function galaxyDetail(d, act) {
    const n = d.node;
    const box = $("#map-detail");
    const h = el("h3", null, n.label);
    h.style.textTransform = "none";
    h.style.fontSize = "16px";
    h.style.color = "var(--text)";
    const dl = el("dl");
    const add = (k, v) => { if (v === undefined || v === null || v === "") return; dl.append(el("dt", null, k), el("dd", null, Array.isArray(v) ? v.join(", ") : String(v))); };
    add("Type", n.typeLabel);
    add("ID", n.entityId);
    add("Solar system", n.system);
    add("Importance", `${Math.round((n.importance || 0) * 100)} of 100`);
    add("Attestation", n.attestation);
    add("Findings", n.findings || 0);
    for (const [k, v] of Object.entries(n.attributes || {})) add(k, v);
    if (n.withheld && n.withheld.length) add("Withheld", n.withheld);
    const go = el("button", "primary", "Open in the entity view");
    go.addEventListener("click", () => openEntity(n.type, n.entityId).catch((e) => say(e.message, "error")));
    const parts = [h, dl, go];
    if (d.references.length) {
      parts.push(el("h3", null, d.total > d.references.length ? `References (${num(d.references.length)} of ${num(d.total)})` : `References (${num(d.total)})`));
      const ul = el("ul", "map-refs");
      for (const r of d.references.slice(0, 300)) {
        const li = el("li");
        const b = el("button", "link", r.name);
        b.addEventListener("click", () => act.flyTo(r.index, true));
        li.append(el("span", "meta", r.direction === "out" ? `${r.label} → ` : `← ${r.label} `), b, el("span", "meta", ` ${typeLabel(r.type)}`));
        ul.append(li);
      }
      parts.push(ul);
    }
    box.replaceChildren(...parts);
  }

  function ruleText(t) {
    const r = m.rules && m.rules.types[t];
    if (!r || r.rule === "dependents") return "what depends on it";
    const opts = m.rules.options[t] || {};
    let what;
    if (r.rule === "inbound") what = ((opts.inbound || []).find((o) => o.from === r.from && o.field === r.field) || {}).label || r.field;
    else what = ((opts.value || []).find((o) => o.field === r.field) || {}).label || r.field;
    return r.weight >= 1 ? what : `${what}, ${Math.round(r.weight * 100)}%; what depends on it, ${Math.round((1 - r.weight) * 100)}%`;
  }

  function galaxyLegend() {
    const box = $("#map-legend");
    const rows = [];
    const types = (m.model && m.model.elements.nodes.map((n) => n.data)) || [];
    for (const t of types) {
      const r = el("div", "row");
      const sw = el("span", "planet-swatch");
      sw.style.setProperty("--c", color(t.id));
      const label = el("span", null, t.label);
      label.title = `Size: ${ruleText(t.id)}`;
      r.append(sw, label);
      rows.push(r);
    }
    rows.push(el("h3", null, "Halo: attestation"));
    for (const st of ["attested", "unconfirmed", "disputed", "expired"]) {
      const r = el("div", "row");
      const rg = el("span", "ring");
      rg.style.borderColor = ring(st);
      r.append(rg, el("span", null, st));
      rows.push(r);
    }
    rows.push(el("p", "meta", "Size: importance (hover a type for how it is worked out; set on Administration > Model map). Ringed planets are the stars of their solar systems. A moon: findings name the entity."));
    box.replaceChildren(...rows);
  }

  async function showGalaxy(mode) {
    clear();
    $("#map-detail").replaceChildren(el("p", "meta", "Click a planet to see it here."));
    if (!VMGalaxy.available()) { note("The map's graph libraries did not load."); return; }
    note("Loading the galaxy…");
    galaxyLegend();
    const types = {};
    for (const n of m.model.elements.nodes) types[n.data.id] = n.data.label;
    await VMGalaxy.show($("#map"), mode, m.palette, { detail: galaxyDetail, note, openEntity, typeLabels: types });
  }

  async function findInGalaxy() {
    const q = $("#map-find").value.trim();
    const m1 = q.match(/#(\d+)$/);
    if (m1) { VMGalaxy.flyTo(Number(m1[1]), true); return; }
    const hits = await VMGalaxy.find(q);
    $("#map-finds").replaceChildren(...hits.map((h) => new Option(`${h.name} (${typeLabel(h.type)}) #${h.index}`)));
    if (hits.length === 1) VMGalaxy.flyTo(hits[0].index, true);
    else if (!hits.length) note(`Nothing named like "${q}".`);
  }

  // ---------------------------------------------------------------- (no organization view: the galaxy shows everything)

  // ---------------------------------------------------------------- controls

  // Names of one type's entities, fetched once per type for the picker.
  const listed = {};
  async function names(t) {
    if (!listed[t]) {
      const rows = await api(`/api/v1/${t}`).catch(() => []);
      listed[t] = rows.map((e) => [e.id, e.name || e.label || e.id]);
      for (const [id, n] of listed[t]) state.names[`${t}:${id}`] = n;
    }
    return listed[t];
  }

  async function fillIds() {
    const t = $("#map-type").value;
    const rows = await names(t);
    if ($("#map-type").value !== t) return;
    $("#map-ids").replaceChildren(...rows.slice(0, 5000).map(([id, n]) => new Option(n === id ? id : `${n} (${id})`)));
    if (!$("#map-id").value && rows.length) $("#map-id").placeholder = `e.g. ${rows[0][1]}`;
  }

  function pickedId() {
    const v = $("#map-id").value.trim();
    const m1 = v.match(/\(([^()]+)\)\s*$/);
    if (m1) return m1[1];
    const t = $("#map-type").value;
    const hit = (listed[t] || []).find(([id, n]) => n.toLowerCase() === v.toLowerCase() || id.toLowerCase() === v.toLowerCase());
    return hit ? hit[0] : v;
  }

  function setView(v, quiet) {
    m.view = v;
    $("#map-entity-pick").hidden = v !== "entity";
    $("#map-galaxy-pick").hidden = !v.startsWith("galaxy");
    if (quiet) return;
    if (v === "model") showModel().catch((e) => say(e.message, "error"));
    else if (v === "entity") { if (m.focus) openEntity(m.focus.type, m.focus.id).catch((e) => say(e.message, "error")); else { clear(); note("Choose a type and an entity, then Show."); } }
    else showGalaxy(v === "galaxy3d" ? "3d" : "2d").catch((e) => say(e.message, "error"));
  }

  async function download(fmt) {
    let url;
    if (m.view === "model") url = `/api/v1/graph/model?format=${fmt}`;
    else if (m.view === "entity" && m.focus) url = `/api/v1/graph?focus=${encodeURIComponent(m.focus.type + "/" + m.focus.id)}&depth=${m.focus.depth}&limit=2000&format=${fmt}`;
    else url = `/api/v1/graph?limit=50000&format=${fmt}`;
    const headers = {};
    const t = token();
    if (t) headers.Authorization = "Bearer " + t;
    const r = await fetch(url, { headers });
    if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
    const blob = fmt === "cytoscape" ? new Blob([JSON.stringify(await r.json(), null, 1)], { type: "application/json" }) : await r.blob();
    const a = el("a");
    a.href = URL.createObjectURL(blob);
    a.download = `veromesh-${m.view}.${fmt === "cytoscape" ? "cyjs" : fmt}`;
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  }

  async function init() {
    m.palette = await api("/api/v1/graph/palette");
    m.model = await api("/api/v1/graph/model");
    const types = m.model.elements.nodes.map((n) => n.data);
    $("#map-type").replaceChildren(...types.map((t) => new Option(`${t.label} (${num(t.count)})`, t.id)));
    m.rules = await api("/api/v1/graph/importance");
    $("#map-view").addEventListener("change", () => setView($("#map-view").value));
    $("#map-type").addEventListener("change", () => { $("#map-id").value = ""; fillIds(); });
    $("#map-go").addEventListener("click", () => openEntity($("#map-type").value, pickedId()).catch((e) => say(e.message, "error")));
    $("#map-id").addEventListener("keydown", (e) => { if (e.key === "Enter") $("#map-go").click(); });
    let typing = 0;
    $("#map-find").addEventListener("input", () => { clearTimeout(typing); typing = setTimeout(() => findInGalaxy().catch((e) => say(e.message, "error")), 300); });
    $("#map-find").addEventListener("keydown", (e) => { if (e.key === "Enter") { clearTimeout(typing); findInGalaxy().catch((er) => say(er.message, "error")); } });
    $("#map-download").addEventListener("change", () => {
      const f = $("#map-download").value;
      $("#map-download").value = "";
      if (f) download(f).catch((e) => say(e.message, "error"));
    });
    const sys = types.find((t) => t.id === "systems");
    if (sys) $("#map-type").value = "systems";
    await fillIds();
    m.ready = true;
  }

  return {
    async show() {
      try {
        if (!G) { say("The map's graph libraries did not load.", "error"); return; }
        if (!m.ready) await init();
        setView($("#map-view").value);
      } catch (e) { say(e.message, "error"); }
    },
    openEntity,
  };
})();
