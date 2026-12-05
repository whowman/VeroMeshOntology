/* VeroMesh steward screen: the Model map. galaxy.js (three.js) draws every entity as a planet: in
   the solar view (the default) round the organization, closer the more confident; in the galaxy,
   flat or to fly around in 3D. Cytoscape.js draws the model view (the entity types and how they
   refer to each other) and the entity view (one entity and its neighbours, opened a step at a
   time). Every view has type filters, Reset (back to the start), right-click to centre on what
   is clicked, and fades what is not connected to the selection. The libraries are bundled with the service
   (/common/vendor/graph.min.js), nothing is fetched from the internet. Colours and how
   importance is worked out come from Administration > Model map. */

const VMMap = (() => {
  const G = window.VMGraph;
  const m = { cy: null, palette: null, model: null, rules: null, view: "solar", focus: null, ready: false, types: null, fields: null };
  const isPlanets = (v) => v.startsWith("solar") || v.startsWith("galaxy") || v === "groups";
  const isSolar = (v) => v.startsWith("solar");
  const typeLabel = (t) => { const n = m.model && m.model.elements.nodes.find((x) => x.data.id === t); return n ? n.data.label : t; };

  const color = (type) => (m.palette.types[type] || m.palette.text);
  const ring = (status) => (m.palette.attestation[status] || m.palette.edge);
  const shape = (type) => (m.palette.shapes[type] || "ellipse");

  function clear() {
    if (m.cy) { m.cy.destroy(); m.cy = null; }
    if (typeof VMGalaxy !== "undefined") VMGalaxy.stop();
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
    add("Entity type", d.typeLabel);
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
      { selector: ".faded", style: { opacity: 0.15 } },
      { selector: ".filtered", style: { display: "none" } },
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
    m.cy.on("tap", "node", (e) => { detail(e.target.data()); fade(e.target); });
    m.cy.on("tap", (e) => { if (e.target === m.cy) fade(null); });
    m.cy.on("cxttap", "node", (e) => centreOn(e.target.data()).catch((er) => say(er.message, "error")));
    m.cy.on("dbltap", "node", (e) => { const d = e.target.data(); if (d.count !== undefined) return; if (d.more) expand(d.id); });
    m.cy.on("mouseover", "edge", (e) => e.target.addClass("hover"));
    m.cy.on("mouseout", "edge", (e) => e.target.removeClass("hover"));
    filterCy();
    m.cy.layout(layout || { name: "fcose", quality: "default", animate: false, nodeRepulsion: 9000, idealEdgeLength: 110, padding: 30 }).run();
  }

  // What is not connected to the selected node fades; tapping the background brings it back.
  function fade(node) {
    if (!m.cy) return;
    m.cy.elements().removeClass("faded");
    if (!node) return;
    const keep = node.closedNeighborhood();
    m.cy.elements().not(keep).addClass("faded");
  }

  // Type filters in the Cytoscape views: other types are hidden (the entity in focus stays).
  function filterCy() {
    if (!m.cy) return;
    m.cy.nodes().forEach((n) => {
      const t = m.view === "model" ? n.id() : n.data("type");
      const off = m.types && !m.types.includes(t) && !n.data("focus");
      n.toggleClass("filtered", !!off);
    });
  }

  // Right-click in the Cytoscape views: an entity becomes the centre of the entity view; a type
  // becomes the solar view showing only that type.
  async function centreOn(d) {
    if (d.count !== undefined) {
      setTypesUI([d.id]);
      $("#map-view").value = "solar";
      setView("solar");
      return;
    }
    await openEntity(d.type, d.entityId);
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
    if (f) { f.select(); detail(f.data()); fade(f); }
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
    filterCy();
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
    const add = (k, v, help) => {
      if (v === undefined || v === null || v === "") return;
      const dt = el("dt", null, k);
      if (help) dt.title = help;
      dl.append(dt, el("dd", null, Array.isArray(v) ? v.join(", ") : String(v)));
    };
    add("Entity type", n.typeLabel);
    add("ID", n.entityId);
    add("Solar system", n.system);
    add("Importance", `${Math.round((n.importance || 0) * 100)} of 100`);
    add("Attestation", n.attestation);
    add("Findings", n.findings || 0);
    for (const [k, v] of Object.entries(n.attributes || {})) add(fieldLabel(n.type, k), v, fieldHelp(n.type, k));
    if (n.withheld && n.withheld.length) add("Withheld", n.withheld);
    const parts = [h, dl];
    if (n.confidence) parts.splice(1, 0, confidenceBox(n.confidence));
    const go = el("button", "primary", "Put at the centre");
    go.title = "Make this entity the sun of the solar view, with what it is related to in orbit (only the chosen types when type filters are on). Right-click a planet does the same.";
    go.addEventListener("click", () => act.center(n.index).catch((e) => say(e.message, "error")));
    const open = el("button", "secondary", "Open in the entity view");
    open.style.marginLeft = "8px";
    open.addEventListener("click", () => openEntity(n.type, n.entityId).catch((e) => say(e.message, "error")));
    parts.push(go, open);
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
    if (n.type === "people") accessBox(n.entityId, box).catch(() => {});
    inferredBox(n.type, n.entityId, box, act).catch(() => {});
  }

  // What VeroMesh infers about the entity (issue #143, #146): a KPI's department and capability,
  // the systems that hold a data element by the catalog. Marked inferred, with how; never
  // written to the model or counted as attested.
  async function inferredBox(type, id, box, act) {
    const rows = await api(`/api/v1/inferred/${encodeURIComponent(type)}/${encodeURIComponent(id)}`);
    if (!rows.length || !box.isConnected) return;
    const h = el("h3", null, "Inferred");
    h.title = "Relationships VeroMesh works out from what is stated. They are shown, not written into the model, and never count as attested.";
    const ul = el("ul", "map-refs");
    for (const r of rows) {
      const li = el("li");
      li.append(el("span", "meta", `${r.relation}: `));
      if (r.type && r.id && VMGalaxy.header) {
        const b = el("button", "link", r.value);
        b.addEventListener("click", async () => {
          try {
            const got = await api(`/api/v1/graph/galaxy/${encodeURIComponent(VMGalaxy.header.version)}/index?id=${encodeURIComponent(`${r.type}/${r.id}`)}`);
            act.flyTo(got.index, true);
          } catch (e) { say(e.message, "error"); }
        });
        li.append(b);
      } else li.append(el("b", null, r.value));
      li.append(el("span", "meta", ` (inferred: ${r.via})`));
      ul.append(li);
    }
    box.append(h, ul);
  }

  // A person's access to systems (issue #150): what comes with the roles they fill, and what
  // goes beyond them, each with its reason or flagged when it has none.
  async function accessBox(pid, box) {
    const a = await api(`/api/v1/people/${encodeURIComponent(pid)}/access`);
    if (!a.known && !a.fromRoles.length && !a.beyondRoles.length) return;
    const sec = el("div");
    const h = el("h3", null, "Access to systems");
    h.title = "From the identity system. A person in a role has everything the role needs; access beyond the roles they fill needs a reason (an access exception).";
    sec.append(h);
    const list = (title, items, line, help) => {
      if (!items.length) return;
      const p = el("p", "meta", title);
      p.title = help;
      const ul = el("ul", "map-refs");
      for (const it of items) ul.append(line(it));
      sec.append(p, ul);
    };
    const roleNames = (ids) => ids.map((r) => (a.roles.find((x) => x.role === r) || { name: r }).name).join(", ");
    list("From the roles they fill", a.fromRoles, (it) => el("li", null, `${it.name} (${roleNames(it.roles)})`), "Systems the person's roles need, so their access comes with the role.");
    list("Beyond their roles", a.beyondRoles, (it) => {
      const li = el("li");
      const x = it.exception;
      if (it.status === "explained") li.append(el("span", null, `${it.name}: ${x.reason}${x.until ? ` (until ${x.until})` : ""}`));
      else {
        const bad = el("span", "chip bad", it.status === "expired" ? `${it.name}: exception ended ${x.until}` : `${it.name}: no reason recorded`);
        bad.title = "A finding for the system's business owner: record an access exception (a reason) or remove the access.";
        li.append(bad);
      }
      return li;
    }, "Systems the person can access that none of their roles needs. Each needs a reason, an access exception.");
    list("Needed by their roles, not given", a.notGranted, (it) => el("li", null, `${it.name} (${roleNames(it.roles)})`), "Systems the person's roles need that the identity system does not show them having.");
    box.append(sec);
  }

  function fieldLabel(t, k) {
    const f = m.fields && m.fields[t] && m.fields[t].fields.find((x) => x.field === k);
    return f ? f.label : k;
  }

  function fieldHelp(t, k) {
    const f = m.fields && m.fields[t] && m.fields[t].fields.find((x) => x.field === k);
    return f ? f.help : "";
  }

  // Attestation confidence, explained: what it is made of, in words a business reader follows.
  function confidenceBox(c) {
    const box = el("div");
    const pct = Math.round(c.value * 100);
    const head = el("p", null, `Confidence: ${pct} of 100, ${c.words}`);
    head.title = "Attestation confidence: how much of what is held about this entity is attested by its owner, from sources of good fidelity, less a step for each finding. It sets how close the planet orbits in the solar view. Administrators set how it is worked out (Administration > Model map).";
    head.style.margin = "8px 0 2px";
    const bar = el("div", "conf-bar");
    const fill = el("span");
    fill.style.width = `${pct}%`;
    bar.append(fill);
    const facts = Object.entries(c.facts || {}).map(([k, v]) => `${num(v)} ${k}`).join(", ");
    const why = [facts && `Facts: ${facts}`, c.sources && c.sources.length && `from ${c.sources.join(", ")}`, c.findings ? count(c.findings, "finding", "findings") : ""].filter(Boolean).join("; ");
    box.append(head, bar);
    if (why) box.append(el("p", "meta", why + "."));
    return box;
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
    rows.push(el("p", "meta", isSolar(m.view)
      ? "Size: importance (hover a type for how it is worked out). Distance from the sun: attestation confidence, closer is more confident. Each type has its own sector. A moon: findings name the entity. Faded: not connected to what is selected."
      : "Size: importance (hover a type for how it is worked out; set on Administration > Model map). Ringed planets are the stars of their solar systems. A moon: findings name the entity. Faded: not connected to what is selected."));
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
    await VMGalaxy.show($("#map"), mode, m.palette, {
      detail: galaxyDetail, note, openEntity, typeLabels: types, trail: showTrail, aspect: aspectDetail, group: groupDetail,
      depth: () => Number($("#map-steps").value || 1),
      mode: (v) => { $("#map-view").value = v; m.view = v; galaxyLegend(); },
      filtersCleared: () => setTypesUI(null),
    });
    await VMGalaxy.setTypes(m.types);
  }

  // The centres visited, as a trail to step back along.
  function showTrail(items) {
    const nav = $("#map-trail");
    if (!items.length) { nav.hidden = true; nav.replaceChildren(); return; }
    const kids = [];
    const home = el("button", "link", "The organization");
    home.addEventListener("click", () => reset());
    kids.push(home);
    items.forEach((it, k) => {
      kids.push(el("span", null, "›"));
      if (k === items.length - 1) kids.push(el("span", "here", it.name));
      else {
        const b = el("button", "link", it.name);
        b.addEventListener("click", () => VMGalaxy.back(k).catch((e) => say(e.message, "error")));
        kids.push(b);
      }
    });
    nav.replaceChildren(...kids);
    nav.hidden = false;
  }

  // ---------------------------------------------------------------- type filters, query, reset

  function typeList() { return (m.model && m.model.elements.nodes.map((n) => n.data)) || []; }

  function buildTypeFilter() {
    const list = $("#map-types-list");
    const kids = typeList().map((t) => {
      const l = el("label");
      const cb = el("input");
      cb.type = "checkbox";
      cb.value = t.id;
      cb.checked = true;
      cb.addEventListener("change", typesChanged);
      const sw = el("span", "swatch");
      sw.style.cssText = `width:10px;height:10px;border-radius:50%;background:${color(t.id)}`;
      l.title = t.help || "";
      l.append(cb, sw, el("span", null, `${t.label} (${num(t.count)})`));
      return l;
    });
    const row = el("div", "row-actions");
    const all = el("button", "link", "All");
    all.type = "button";
    all.addEventListener("click", () => { setTypesUI(null); typesChanged(); });
    const none = el("button", "link", "None");
    none.type = "button";
    none.addEventListener("click", () => { for (const cb of list.querySelectorAll("input")) cb.checked = false; });
    row.append(all, none);
    list.replaceChildren(...kids, row);
  }

  function setTypesUI(types) {
    for (const cb of $("#map-types-list").querySelectorAll("input")) cb.checked = !types || types.includes(cb.value);
    m.types = types && types.length ? types.slice() : null;
    $("#map-types-label").textContent = m.types ? `Types: ${m.types.length} of ${typeList().length}` : "Types: all";
  }

  function typesChanged() {
    const on = [...$("#map-types-list").querySelectorAll("input")].filter((cb) => cb.checked).map((cb) => cb.value);
    const types = on.length === typeList().length ? null : on;
    setTypesUI(types);
    if (m.types && !m.types.length) return;
    if (isPlanets(m.view)) VMGalaxy.setTypes(m.types).catch((e) => say(e.message, "error"));
    else filterCy();
    fillQueryFields();
  }

  // The query: conditions on name, field values, attestation, confidence and findings, with the
  // type filters; the map then shows only what matches. Only fields the caller may see are offered.
  function fillQueryFields() {
    for (const sel of $("#mq-where").querySelectorAll("select")) fieldOptions(sel);
  }

  function fieldOptions(sel) {
    const was = sel.value;
    const types = m.types || Object.keys(m.fields || {});
    const seen = new Map();
    for (const t of types) for (const f of (m.fields[t] || { fields: [] }).fields) {
      if (f.field === "name" || f.kind === "label") continue;
      if (!seen.has(f.field)) seen.set(f.field, f);
    }
    sel.replaceChildren(...[...seen.values()].sort((a, b) => a.label.localeCompare(b.label)).map((f) => {
      const o = new Option(f.label, f.field);
      o.title = f.help;
      return o;
    }));
    if ([...sel.options].some((o) => o.value === was)) sel.value = was;
    sel.title = (seen.get(sel.value) || {}).help || "";
  }

  function addCondition() {
    const span = el("span", "cond");
    const sel = el("select");
    fieldOptions(sel);
    sel.addEventListener("change", () => { sel.title = ((m.fields && Object.values(m.fields).flatMap((t) => t.fields).find((f) => f.field === sel.value)) || {}).help || ""; });
    const val = el("input");
    val.size = 14;
    val.placeholder = "contains";
    const x = el("button", "link", "×");
    x.type = "button";
    x.title = "Remove this condition";
    x.addEventListener("click", () => span.remove());
    span.append(sel, val, x);
    $("#mq-where").append(span);
  }

  // The query's conditions as API parameters.
  function queryParams() {
    const q = new URLSearchParams();
    if (m.types) q.set("type", m.types.join(","));
    const name = $("#mq-name").value.trim();
    if (name) q.set("name", name);
    for (const c of $("#mq-where").querySelectorAll(".cond")) {
      const [sel, val] = c.querySelectorAll("select, input");
      if (val.value.trim()) q.append("where", `${sel.value}:${val.value.trim()}`);
    }
    const st = [...document.querySelectorAll('input[name="mq-status"]:checked')].map((x) => x.value);
    if (st.length) q.set("status", st.join(","));
    const lo = Number($("#mq-min").value || 0), hi = Number($("#mq-max").value || 100);
    if (lo > 0) q.set("minConfidence", String(lo / 100));
    if (hi < 100) q.set("maxConfidence", String(hi / 100));
    if ($("#mq-findings").value) q.set("findings", $("#mq-findings").value);
    return q;
  }

  // The query in words, to name the aspect at the centre: "Systems · Criticality: critical".
  function describeQuery() {
    const parts = [];
    const types = m.types ? m.types.map((t) => typeLabel(t)) : [];
    parts.push(types.length ? types.join(", ") : "Entities");
    const name = $("#mq-name").value.trim();
    if (name) parts.push(`named like “${name}”`);
    for (const c of $("#mq-where").querySelectorAll(".cond")) {
      const [sel, val] = c.querySelectorAll("select, input");
      if (val.value.trim()) parts.push(`${sel.selectedOptions[0] ? sel.selectedOptions[0].textContent : sel.value}: ${val.value.trim()}`);
    }
    const st = [...document.querySelectorAll('input[name="mq-status"]:checked')].map((x) => x.value);
    if (st.length) parts.push(st.join(" or "));
    const lo = Number($("#mq-min").value || 0), hi = Number($("#mq-max").value || 100);
    if (lo > 0 || hi < 100) parts.push(`confidence ${lo}–${hi}`);
    if ($("#mq-findings").value) parts.push($("#mq-findings").value === "true" ? "with findings" : "without findings");
    return parts.join(" · ");
  }

  async function ensurePlanets() {
    if (!isPlanets(m.view)) { $("#map-view").value = "solar"; setView("solar", true); await showGalaxy("solar"); }
    return VMGalaxy.header;
  }

  async function runQuery(ev) {
    if (ev) ev.preventDefault();
    const h = await ensurePlanets();
    if (!h) return;
    const q = queryParams();
    if ($("#mq-near").checked && VMGalaxy.centre >= 0) { q.set("center", VMGalaxy.centre); q.set("depth", $("#map-steps").value); }
    const r = await api(`/api/v1/graph/galaxy/${encodeURIComponent(h.version)}/query?${q}`);
    VMGalaxy.setQuery(r.indexes);
    note(`${count(r.total, "entity matches", "entities match")} the query${r.truncated ? `; the first ${num(r.indexes.length)} are shown` : ""}. Clear query (or Reset) shows everything again.`);
  }

  // Put the query's matches at the centre of the solar view (an aspect): the sun takes the
  // query's name, the matches ring it, and what they relate to orbits outside. The type filters
  // chose the matches; afterwards they choose which related entities show.
  async function centreQuery() {
    const h = await ensurePlanets();
    if (!h) return;
    const q = queryParams();
    q.set("limit", "50000");
    const r = await api(`/api/v1/graph/galaxy/${encodeURIComponent(h.version)}/query?${q}`);
    if (!r.total) { note("Nothing matches the query, so there is nothing to put at the centre."); return; }
    if (r.truncated) { say(`${num(r.total)} entities match: narrow the query to 50,000 or fewer to put them at the centre.`, "error"); return; }
    const label = describeQuery();
    VMGalaxy.setQuery(null);
    setTypesUI(null);
    await VMGalaxy.setTypes(null);
    if (!isSolar(m.view)) { $("#map-view").value = "solar"; m.view = "solar"; }
    await VMGalaxy.centerSet(r.indexes, label);
  }

  // The side panel for an aspect at the centre: what it is, and its members to fly to.
  function aspectDetail(a, act) {
    if (m.savedAspect && m.savedAspect.name === a.label) a.saved = m.savedAspect;
    m.savedAspect = null;
    const box = $("#map-detail");
    const h = el("h3", null, a.label);
    h.style.textTransform = "none";
    h.style.fontSize = "16px";
    h.style.color = "var(--text)";
    const lead = el("p", null, `${count(a.members.length, "entity", "entities")} at the centre; ${count(a.related, "related entity", "related entities")} in orbit.`);
    const tip = el("p", "meta", "Click a member to fly to it; right-click any planet to put it at the centre (the trail above the map comes back here).");
    const ul = el("ul", "map-refs");
    for (const i of a.members.slice(0, 300)) {
      const li = el("li");
      const b = el("button", "link", a.names[i] || `#${i}`);
      b.addEventListener("click", () => act.flyTo(i, true));
      li.append(b);
      ul.append(li);
    }
    const parts = [h, lead, tip];
    if (a.saved) {
      const row = el("p");
      const link = el("button", "secondary", "Copy link");
      link.title = "A link that opens the Model map centred on this aspect, to put in a message or a document.";
      link.addEventListener("click", () => {
        const url = `${location.origin}/steward/#aspect=${encodeURIComponent(a.saved.id)}`;
        (navigator.clipboard ? navigator.clipboard.writeText(url) : Promise.reject(new Error("no clipboard"))).then(() => say("Link copied.", "ok"), () => say(url, "ok"));
      });
      row.append(link);
      if (a.saved.mayChange) {
        const del = el("button", "secondary", "Remove this aspect");
        del.style.marginLeft = "8px";
        del.title = a.saved.shared ? "Remove this shared aspect for everyone (administrators only; on the decision log)." : "Remove this aspect of yours.";
        del.addEventListener("click", async () => {
          try { await api(`/api/v1/graph/aspects/${encodeURIComponent(a.saved.id)}`, { method: "DELETE" }); say(`Removed “${a.saved.name}”.`, "ok"); loadAspects(); }
          catch (e) { say(e.message, "error"); }
        });
        row.append(del);
      }
      parts.push(row);
    }
    parts.push(el("h3", null, "Members"), ul);
    if (a.members.length > 300) parts.push(el("p", "meta", `…and ${num(a.members.length - 300)} more.`));
    box.replaceChildren(...parts);
  }

  // ---------------------------------------------------------------- group by

  async function loadGroupings() {
    if (m.groupings) return m.groupings;
    m.groupings = await api("/api/v1/graph/groupings");
    const tsel = $("#map-group-type");
    tsel.replaceChildren(...Object.keys(m.groupings).map((t) => {
      const o = new Option(typeLabel(t), t);
      o.title = (m.fields && m.fields[t] && m.fields[t].help) || "";
      return o;
    }));
    if (m.groupings.systems) tsel.value = "systems";
    fillGroupFields();
    return m.groupings;
  }

  function fillGroupFields() {
    const t = $("#map-group-type").value;
    const fsel = $("#map-group-field");
    const was = fsel.value;
    fsel.replaceChildren(...(m.groupings[t] || []).map((f) => {
      const o = new Option(f.label, f.field);
      o.title = f.help || "";
      return o;
    }));
    const prefer = ["criticality", "status", "ownerRole", "businessOwner", "department"];
    const opts = [...fsel.options].map((o) => o.value);
    fsel.value = opts.includes(was) ? was : prefer.find((p) => opts.includes(p)) || opts[0] || "";
  }

  async function groupNow() {
    await loadGroupings();
    const t = $("#map-group-type").value, f = $("#map-group-field").value;
    if (t && f) await VMGalaxy.groupBy(t, f);
  }

  // The side panel for a group: what it is, put it at the centre, its members to fly to.
  function groupDetail(g, act) {
    const box = $("#map-detail");
    const h = el("h3", null, g.label);
    h.style.textTransform = "none";
    h.style.fontSize = "16px";
    h.style.color = "var(--text)";
    const fieldLabel = ((m.groupings[g.of] || []).find((f) => f.field === g.field) || { label: g.field }).label;
    const lead = el("p", null, `${count(g.count, "entity", "entities")} (${typeLabel(g.of).toLowerCase()}) with ${fieldLabel.toLowerCase()} ${g.key === "(unassigned)" ? "not given" : `“${g.label}”`}.`);
    const go = el("button", "primary", "Put at the centre");
    go.title = "Make this group an aspect at the centre of the solar view, with what its members relate to in orbit (right-clicking the sun does the same).";
    go.addEventListener("click", () => act.centerSet(g.indexes, `${typeLabel(g.of)} · ${fieldLabel}: ${g.label}`).catch((e) => say(e.message, "error")));
    const ul = el("ul", "map-refs");
    const v = VMGalaxy.header.version;
    for (const i of g.indexes.slice(0, 300)) {
      const li = el("li");
      const b = el("button", "link", "…");
      b.addEventListener("click", () => act.flyTo(i, true));
      li.append(b);
      ul.append(li);
      api(`/api/v1/graph/galaxy/${encodeURIComponent(v)}/labels?start=${i}&count=1`).then((r) => { b.textContent = r.labels[0]; }).catch(() => { b.textContent = `#${i}`; });
    }
    const parts = [h, lead, go, el("h3", null, "Members"), ul];
    if (g.indexes.length > 300) parts.push(el("p", "meta", `…and ${num(g.indexes.length - 300)} more.`));
    box.replaceChildren(...parts);
  }

  // ---------------------------------------------------------------- saved aspects

  async function loadAspects() {
    try { m.aspects = await api("/api/v1/graph/aspects"); } catch (_) { m.aspects = []; }
    const sel = $("#map-aspects");
    const opts = [new Option("…", "")];
    for (const a of m.aspects) {
      const o = new Option(`${a.shared ? "Shared · " : ""}${a.name}${a.usable ? "" : " (not for you)"}`, a.id);
      o.title = a.usable ? a.description || "" : a.refused;
      o.disabled = !a.usable;
      opts.push(o);
    }
    sel.replaceChildren(...opts);
  }

  async function openAspect(id) {
    const h = await ensurePlanets();
    if (!h) return;
    const r = await api(`/api/v1/graph/galaxy/${encodeURIComponent(h.version)}/aspects/${encodeURIComponent(id)}`);
    if (!r.total) { note(`Nothing matches “${r.aspect.name}” now.`); return; }
    if (!isSolar(m.view)) { $("#map-view").value = "solar"; setView("solar", true); await showGalaxy("solar"); }
    m.savedAspect = r.aspect;
    await VMGalaxy.centerSet(r.indexes, r.aspect.name, { depth: r.aspect.depth });
  }

  async function saveAspect() {
    const name = $("#mq-save-name").value.trim();
    if (!name) { say("Give the aspect a name.", "error"); return; }
    const query = {};
    for (const [k, v] of queryParams().entries()) {
      if (k === "where") (query.where = query.where || []).push(v);
      else if (k === "minConfidence" || k === "maxConfidence") query[k] = Number(v);
      else if (k === "findings") query[k] = v === "true";
      else query[k] = v;
    }
    try {
      const a = await api("/api/v1/graph/aspects", { method: "POST", body: { name, query, depth: Number($("#map-steps").value || 1), shared: $("#mq-share").checked } });
      say(`Saved “${a.name}”${a.shared ? ", shared with everyone" : ""}. Open it from Aspects.`, "ok");
      $("#mq-save-name").value = "";
      await loadAspects();
    } catch (e) { say(e.message, "error"); }
  }

  function clearQuery() {
    $("#map-query").reset();
    $("#mq-where").replaceChildren();
    if (isPlanets(m.view)) VMGalaxy.setQuery(null);
  }

  // Back to the start: the whole organization in the solar view, no filters, nothing selected.
  function reset() {
    setTypesUI(null);
    $("#map-query").reset();
    $("#mq-where").replaceChildren();
    $("#map-find").value = "";
    $("#map-trail").hidden = true;
    m.focus = null;
    if (isSolar(m.view) && (typeof VMGalaxy !== "undefined") && VMGalaxy.header) {
      VMGalaxy.reset();
      $("#map-detail").replaceChildren(el("p", "meta", "Click a planet to see it here."));
      note("Back to the start: the types round the organization. Click one to see all of its entities.");
      return;
    }
    if (typeof VMGalaxy !== "undefined" && VMGalaxy.header) VMGalaxy.reset();
    $("#map-view").value = "solar";
    setView("solar");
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
    $("#map-galaxy-pick").hidden = !isPlanets(v);
    $("#map-group-pick").hidden = v !== "groups";
    $("#map-aspects-label").hidden = !isPlanets(v);
    $("#map-query").hidden = $("#map-query").hidden || !isPlanets(v);
    $("#mq-near-label").hidden = !isSolar(v);
    if (quiet) return;
    if (v === "model") showModel().catch((e) => say(e.message, "error"));
    else if (v === "entity") { if (m.focus) openEntity(m.focus.type, m.focus.id).catch((e) => say(e.message, "error")); else { clear(); note("Choose a type and an entity, then Show."); } }
    else if (v === "groups") showGalaxy("groups").then(groupNow).catch((e) => say(e.message, "error"));
    else showGalaxy(v === "galaxy3d" ? "3d" : isSolar(v) ? v : "2d").catch((e) => say(e.message, "error"));
  }

  async function download(fmt) {
    let url;
    const std = { "owl-turtle": ["model", "turtle", "ttl"], "owl-jsonld": ["model", "jsonld", "jsonld"], "owl-xml": ["model", "xml", "rdf"], skos: ["vocabulary", "turtle", "ttl"] }[fmt];
    if (std) {
      url = `/api/v1/export/${std[0]}?format=${std[1]}`;
      const headers = {};
      const t = token();
      if (t) headers.Authorization = "Bearer " + t;
      const r = await fetch(url, { headers });
      if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
      const a = el("a");
      a.href = URL.createObjectURL(await r.blob());
      a.download = `veromesh-${std[0]}.${std[2]}`;
      document.body.append(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 5000);
      return;
    }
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
    m.fields = await api("/api/v1/graph/fields").catch(() => ({}));
    for (const t of types) if (m.fields[t.id]) t.help = m.fields[t.id].help;
    buildTypeFilter();
    // The type list closes on a click anywhere else, or Esc, like any drop-down.
    document.addEventListener("click", (e) => { const d = $("#map-types"); if (d.open && !d.contains(e.target)) d.open = false; });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") $("#map-types").open = false; });
    $("#map-reset").addEventListener("click", reset);
    $("#map-query-open").addEventListener("click", () => {
      $("#map-query").hidden = !$("#map-query").hidden;
      if (!$("#map-query").hidden && !$("#mq-where").children.length) fillQueryFields();
    });
    $("#mq-add").addEventListener("click", addCondition);
    $("#map-query").addEventListener("submit", (e) => runQuery(e).catch((er) => say(er.message, "error")));
    $("#mq-clear").addEventListener("click", clearQuery);
    $("#mq-centre").addEventListener("click", () => centreQuery().catch((e) => say(e.message, "error")));
    $("#mq-save").addEventListener("click", () => saveAspect());
    $("#mq-share-label").hidden = !(typeof state !== "undefined" && state.admin);
    $("#map-aspects").addEventListener("change", (e) => {
      const id = e.target.value;
      e.target.value = "";
      if (id) openAspect(id).catch((er) => say(er.message, "error"));
    });
    $("#map-group-type").addEventListener("change", () => { fillGroupFields(); groupNow().catch((e) => say(e.message, "error")); });
    $("#map-group-field").addEventListener("change", () => groupNow().catch((e) => say(e.message, "error")));
    loadAspects();
    $("#map-steps").addEventListener("change", () => {
      if (VMGalaxy.centre >= 0) VMGalaxy.center(VMGalaxy.centre, { back: true, depth: Number($("#map-steps").value) }).catch((e) => say(e.message, "error"));
    });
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
        // A link to a saved aspect (#aspect=critical-systems) opens the map centred on it, once.
        const hash = location.hash.match(/^#aspect=(.+)$/);
        if (hash && !m.linked) {
          m.linked = true;
          $("#map-view").value = "solar";
          setView("solar", true);
          await showGalaxy("solar");
          await openAspect(decodeURIComponent(hash[1]));
          return;
        }
        setView($("#map-view").value);
      } catch (e) { say(e.message, "error"); }
    },
    openEntity,
  };
})();
