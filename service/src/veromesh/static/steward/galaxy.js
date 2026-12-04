/* VeroMesh steward screen: the solar view (the Model map's default) and the galaxy. Every entity
   of the model is a planet, its colour its type and its size its importance.

   Solar view: it opens on the types, each a planet round the organization sized by its count;
   clicking one shows all of that type's entities, and clicking one of those puts it at the centre.
   Clicking the organization shows every entity at once: the organization is the sun and every entity orbits it; the closer a planet, the
   higher its attestation confidence (how much of what is held about it is attested, from sources
   of good fidelity, with no findings). Each type has its own sector of the sky. Right-click a
   planet to make it the sun: its relationships orbit it (only those of the chosen types when type
   filters are on). The galaxy: the server's layout (GET /api/v1/graph/galaxy) of solar systems
   around the most important entities, flat (2D) or to fly around (3D).

   three.js draws it on the graphics card. Each planet is one point: a small shader paints a banded
   gas giant on it, a halo in its attestation colour, a moon when findings name it, and a ring when
   it is a galaxy system's star. A planet can be shown, dimmed (not connected to what is selected)
   or hidden (filtered out). Names are fetched only for what is zoomed into. */

const VMGalaxy = (() => {
  const G = window.VMGraph;
  const T = G && G.THREE;
  const SPRITE = 1.7; // a point's square is this many planet radii across (room for halo, ring, moon)
  const s = {
    host: null, hooks: null, palette: null, header: null, mode: "2d", renderer: null, scene: null,
    camera: null, controls: null, points: null, lines: null, stars: null, overlay: null, tip: null,
    n: 0, pos2: null, pos3: null, size: null, type: null, status: null, finds: null, star: null,
    names: new Map(), loading: new Set(), selected: -1, frame: 0, poll: null, ro: null, rules: null,
    conf: null, posS: null, base: null, vis: null, center: -1, trail: [], types: null, query: null,
    shown: null, depth: 1, sun: null, orbits: null, R: null, down: null, near: null,
    aspect: null, parent: null, focusOf: null,
    grouping: null, posG: null, gObjects: null,
    // The solar view opens on the types (drill "types": one planet per type round the
    // organization); clicking one shows its entities (drill = that type's index); clicking one of
    // those puts it at the centre (drill null, crumb = the type it came from, for the trail).
    drill: "types", crumb: null, tPlanets: null, tObjects: null,
  };
  // The solar view comes flat (solar) or as a sphere to fly around (solar3d); the galaxy flat (2d) or in 3D.
  const solar = () => s.mode === "solar" || s.mode === "solar3d";
  // Group by: one small solar system per value of a field (systems by criticality, KPIs by owner
  // role, anything by department), each holding only its own entities.
  const grouped = () => s.mode === "groups";
  const deep = () => s.mode === "3d" || s.mode === "solar3d";
  // The two first steps of the solar view: the types, then one type's entities.
  const atTypes = () => solar() && s.drill === "types" && !s.focusOf;
  const atType = () => solar() && typeof s.drill === "number" && !s.focusOf;
  const DIM = 0.16; // how much of a planet shows when it is not connected to what is selected

  // ---------------------------------------------------------------- shaders

  const VERT = `
    attribute float aSize; attribute float aType; attribute float aStatus; attribute float aFind;
    attribute float aStar; attribute float aSeed; attribute float aVis;
    uniform float uScale; uniform float uOrtho; uniform float uSel; uniform float uK; uniform vec3 uColors[16];
    uniform vec3 uStatus[5];
    varying vec3 vColor; varying vec3 vHalo; varying float vHasHalo; varying float vRing;
    varying float vFind; varying float vSeed; varying float vPx; varying float vSel; varying float vVis;
    void main() {
      vVis = aVis;
      if (aVis < 0.01) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); gl_PointSize = 0.0; return; }
      vec4 mv = modelViewMatrix * vec4(position, 1.0);
      gl_Position = projectionMatrix * mv;
      float sel = abs(float(gl_VertexID) - uSel) < 0.5 ? 1.0 : 0.0;
      float r = aSize * uK * (1.0 + 0.6 * sel);
      float px = uOrtho > 0.5 ? r * 2.0 * uScale : r * 2.0 * uScale / max(-mv.z, 0.001);
      if (aStar > 0.5) px = max(px, 7.0);  // a system's star stays visible from afar
      vPx = px;
      gl_PointSize = clamp(px * ${SPRITE.toFixed(2)}, 1.5, 1024.0);
      vColor = uColors[int(aType)];
      int st = int(aStatus);
      vHalo = uStatus[st];
      vHasHalo = st > 0 ? 1.0 : 0.0;
      vRing = aStar; vFind = aFind; vSeed = aSeed; vSel = sel;
    }`;

  const FRAG = `
    uniform vec3 uMoon; uniform vec3 uSelColor;
    varying vec3 vColor; varying vec3 vHalo; varying float vHasHalo; varying float vRing;
    varying float vFind; varying float vSeed; varying float vPx; varying float vSel; varying float vVis;
    void main() {
      vec2 p = gl_PointCoord * 2.0 - 1.0;
      p.y = -p.y;
      float R = 1.0 / ${SPRITE.toFixed(2)};
      float r = length(p);
      float aa = 2.0 / max(vPx * ${SPRITE.toFixed(2)}, 2.0);
      vec4 col = vec4(0.0);
      // A system's star wears a ring, tilted: behind the planet above it, in front below.
      float e = length(vec2(p.x, p.y * 3.4 + p.x * 0.5));
      float ring = vRing * (smoothstep(R * 1.22, R * 1.28, e) - smoothstep(R * 1.58, R * 1.64, e));
      vec3 ringCol = mix(vColor, vec3(1.0), 0.35) * (0.75 + 0.25 * sin(e * 60.0));
      if (ring > 0.0 && (p.y > 0.0 || r > R)) col = vec4(ringCol, ring * 0.85);
      // The planet: a banded gas giant lit from the upper left, darker at its edge.
      if (r < R + aa) {
        vec2 q = p / R;
        float z = sqrt(max(0.0, 1.0 - dot(q, q)));
        vec3 n = vec3(q, z);
        float swirl = 0.35 * sin(n.x * 3.0 + vSeed * 25.0);
        float band = sin(n.y * (8.0 + vSeed * 7.0) + swirl + vSeed * 31.0);
        float fine = sin(n.y * (21.0 + vSeed * 9.0) + vSeed * 13.0);
        vec3 base = vColor * (0.84 + 0.16 * band + 0.06 * fine);
        vec3 L = normalize(vec3(-0.45, 0.55, 0.7));
        float diff = max(dot(n, L), 0.0);
        float spec = pow(max(dot(reflect(-L, n), vec3(0.0, 0.0, 1.0)), 0.0), 20.0) * 0.18;
        vec3 c = base * (0.22 + 0.9 * diff) + spec;
        c *= mix(0.55, 1.0, pow(z, 0.45));
        if (vPx < 5.0) c = vColor;
        float a = 1.0 - smoothstep(R - aa, R + aa, r);
        col = vec4(mix(col.rgb, c, a), max(col.a, a));
        if (ring > 0.0 && p.y <= 0.0) col = vec4(mix(col.rgb, ringCol, ring * 0.85), max(col.a, ring));
      }
      // The attestation halo, hugging the planet.
      float halo = vHasHalo * (smoothstep(R + 0.005, R + 0.02, r) - smoothstep(R + 0.045, R + 0.06, r));
      if (vPx >= 5.0 && halo > 0.0) col = vec4(mix(col.rgb, vHalo, halo), max(col.a, halo * 0.95));
      // Selected: a bright circle round it.
      float sel = vSel * (smoothstep(R + 0.12, R + 0.14, r) - smoothstep(R + 0.17, R + 0.19, r));
      if (sel > 0.0) col = vec4(uSelColor, max(col.a, sel));
      // A moon when findings name it.
      if (vFind > 0.5 && vPx >= 5.0) {
        vec2 mc = vec2(R * 1.25, R * 0.95);
        float mr = R * 0.24;
        float md = length(p - mc);
        if (md < mr + aa) {
          vec2 mq = (p - mc) / mr;
          float mz = sqrt(max(0.0, 1.0 - dot(mq, mq)));
          float ml = max(dot(vec3(mq, mz), normalize(vec3(-0.45, 0.55, 0.7))), 0.0);
          float ma = 1.0 - smoothstep(mr - aa, mr + aa, md);
          col = vec4(mix(col.rgb, uMoon * (0.3 + 0.8 * ml), ma), max(col.a, ma));
        }
      }
      col.a *= vVis;
      if (col.a < 0.03) discard;
      gl_FragColor = col;
    }`;

  // ---------------------------------------------------------------- data

  function hex(c) { return new T.Color(c); }

  function token_headers() {
    const h = {};
    const t = token();
    if (t) h.Authorization = "Bearer " + t;
    return h;
  }

  async function load() {
    const h = await api("/api/v1/graph/galaxy");
    if (s.header && s.header.version === h.version && s.pos2) { s.header = h; return false; }
    const r = await fetch(`/api/v1/graph/galaxy/${encodeURIComponent(h.version)}/nodes.bin`, { headers: token_headers() });
    if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
    decode(h, await r.arrayBuffer());
    return true;
  }

  function decode(h, buf) {
    const n = h.count;
    const q2 = new Uint16Array(buf, 0, 2 * n);
    const q3 = new Uint16Array(buf, 4 * n, 3 * n);
    const bytes = new Uint8Array(buf, 10 * n, 6 * n);
    const b2 = h.bounds2, b3 = h.bounds3;
    const pos2 = new Float32Array(3 * n), pos3 = new Float32Array(3 * n);
    const k2 = b2.span / 65535, k3 = b3.span / 65535;
    for (let i = 0; i < n; i++) {
      pos2[3 * i] = q2[2 * i] * k2 + b2.min;
      pos2[3 * i + 1] = q2[2 * i + 1] * k2 + b2.min;
      pos3[3 * i] = q3[3 * i] * k3 + b3.min;
      pos3[3 * i + 1] = q3[3 * i + 1] * k3 + b3.min;
      pos3[3 * i + 2] = q3[3 * i + 2] * k3 + b3.min;
    }
    const size = new Float32Array(n), seed = new Float32Array(n);
    const type = new Float32Array(n), status = new Float32Array(n), finds = new Float32Array(n), star = new Float32Array(n);
    const conf = new Float32Array(n);
    for (let i = 0; i < n; i++) {
      const imp = bytes[i] / 255;
      star[i] = bytes[4 * n + i];
      size[i] = (0.3 + 0.7 * Math.sqrt(imp)) * (star[i] ? 1.5 : 1);
      type[i] = bytes[n + i];
      status[i] = bytes[2 * n + i];
      finds[i] = bytes[3 * n + i] > 0 ? 1 : 0;
      seed[i] = ((i * 2654435761) % 4294967296) / 4294967296;
      conf[i] = bytes[5 * n + i] / 255;
    }
    const base = new Float32Array(n).fill(1);
    Object.assign(s, {
      header: h, n, pos2, pos3, size, seed, type, status, finds, star, conf, base, vis: base.slice(),
      posS: new Float32Array(3 * n), names: new Map(), selected: -1, center: -1, trail: [], shown: null, near: null,
      aspect: null, parent: null, focusOf: null,
    });
  }

  async function names(start, count) {
    const key = `${start}`;
    if (s.names.has(key) || s.loading.has(key)) return;
    s.loading.add(key);
    try {
      const v = s.header.version;
      for (let a = start; a < start + count; a += 50000) {
        const r = await api(`/api/v1/graph/galaxy/${encodeURIComponent(v)}/labels?start=${a}&count=${Math.min(50000, start + count - a)}`);
        if (s.header.version !== v) return;
        const prev = s.names.get(key) || [];
        s.names.set(key, prev.concat(r.labels));
      }
    } finally { s.loading.delete(key); }
    labels();
  }

  function nameOf(i) {
    const sy = systemOf(i);
    const got = s.names.get(`${sy.start}`);
    if (got) return got[i - sy.start];
    const one = s.names.get(`#${i}`);
    return one ? one[0] : null;
  }

  // A planet's name, fetching it (with its galaxy system's, when that is small) if need be.
  function want(i) {
    const n = nameOf(i);
    if (n != null) return n;
    const sy = systemOf(i);
    if (sy.count <= 50000) names(sy.start, sy.count);
    else one(i);
    return null;
  }

  async function one(i) {
    const key = `#${i}`;
    if (s.names.has(key) || s.loading.has(key)) return;
    s.loading.add(key);
    try {
      const r = await api(`/api/v1/graph/galaxy/${encodeURIComponent(s.header.version)}/labels?start=${i}&count=1`);
      s.names.set(key, r.labels);
    } finally { s.loading.delete(key); }
    labels();
  }

  // ---------------------------------------------------------------- the solar view

  // Distance from the sun: the confidence bands (high nearest, then good, moderate, low), each
  // given room in proportion to how many planets are in it, so planets stay evenly spaced even
  // when most of them share one band (as when little is attested yet). Within its band a planet
  // sits by its confidence, spread across the band's width. Each type gets a slice of the sky in
  // proportion to how many of it are shown, never less than a sliver.
  // A number from 0 to 1 for planet i, independent of its seed (which sets its angle): the
  // 32-bit finaliser of MurmurHash3. Two simple multiplicative hashes of i are correlated and lay
  // planets out on a spiral.
  function mix(i) {
    let h = (i + 0x9e3779b9) | 0;
    h = Math.imul(h ^ (h >>> 16), 0x85ebca6b);
    h = Math.imul(h ^ (h >>> 13), 0xc2b2ae35);
    h ^= h >>> 16;
    return (h >>> 0) / 4294967296;
  }

  function bandOf(c) {
    for (let b = 0; b < BANDS.length; b++) if (c >= BANDS[b][0]) return b;
    return BANDS.length - 1;
  }

  function solarLayout() {
    const n = s.n, pos = s.posS, vis = s.base;
    const counts = new Float64Array(16), inBand = new Float64Array(BANDS.length);
    // An aspect's members (when drawn) ring the sun; they take no part in the sectors and bands.
    const member = s.aspect && !s.aspect.folded ? new Uint8Array(n) : null;
    if (member) for (const i of s.aspect.members) member[i] = 1;
    let shown = 0, inner = 0;
    for (let i = 0; i < n; i++) {
      if (vis[i] <= 0) continue;
      if (member && member[i]) { inner++; continue; }
      counts[s.type[i]]++; inBand[bandOf(s.conf[i])]++; shown++;
    }
    const R1 = Math.max(40, Math.sqrt((14 * Math.max(shown + inner, 1)) / Math.PI) * 1.15);
    // How large planets are drawn here (as sizeK), so rings and names leave room for them.
    const k = Math.min(4, Math.max(1, Math.sqrt((Math.PI * R1 * R1) / Math.max(shown + inner, 1)) / 4));
    let R0 = 0.16 * R1;
    let zoneIn = 0, zoneOut = 0;
    if (inner) {
      zoneIn = 0.17 * R1;
      zoneOut = Math.max(zoneIn + 4 * k, Math.sqrt(zoneIn * zoneIn + (inner * 9 * k * k) / Math.PI));
      R0 = zoneOut + 0.04 * R1;
    }
    // Band edges by area: an empty band keeps a thin ring of its own, so the order still reads.
    const floor = Math.max(1, shown * 0.04);
    const weights = Array.from(inBand, (c) => c + floor);
    const all = weights.reduce((a, b) => a + b, 0);
    const edges = [R0];
    let cum = 0;
    for (const w of weights) { cum += w; edges.push(Math.sqrt(R0 * R0 + (R1 * R1 - R0 * R0) * (cum / all))); }
    s.R = { R0, R1, sun: 0.11 * R1, edges, inBand, inner: inner ? [zoneIn, zoneOut] : null };
    const minShare = 0.035;
    const typeShare = Array.from(counts, (c) => (c ? Math.max(c / Math.max(shown, 1), minShare) : 0));
    const total = typeShare.reduce((a, b) => a + b, 0) || 1;
    const start = new Float64Array(16), width = new Float64Array(16);
    let a = Math.PI / 2;
    for (let t = 0; t < 16; t++) { width[t] = (typeShare[t] / total) * Math.PI * 2; start[t] = a; a += width[t]; }
    const reach = new Float64Array(16);
    for (let i = 0; i < n; i++) {
      if (member && member[i]) continue;
      const t = s.type[i], sd = s.seed[i];
      // A sliver between types (at most about a degree), so the circle closes even when one
      // type has nearly all of it.
      const gap = Math.min(0.03 * width[t], 0.009);
      const ang = start[t] + gap + (width[t] - 2 * gap) * sd;
      const c0 = s.conf[i], b = bandOf(c0);
      const hi = b === 0 ? 1 : BANDS[b - 1][0], lo = BANDS[b][0];
      const along = (hi - c0) / Math.max(hi - lo, 1e-6); // 0: top of its band, 1: bottom
      const spread = mix(i);
      const u = Math.min(0.97, Math.max(0.03, 0.4 * along + 0.6 * spread));
      const rIn = edges[b], rOut = edges[b + 1];
      const r = Math.sqrt(rIn * rIn + (rOut * rOut - rIn * rIn) * u);
      // In 3D the planets lie on spheres round the sun: a type's slice of the sky is a band of
      // longitude, and the latitude spreads them from pole to pole (evenly over the sphere's area).
      const lat = s.mode === "solar3d" ? Math.asin(2 * mix(i + 104729) - 1) * 0.88 : 0;
      pos[3 * i] = r * Math.cos(lat) * Math.cos(ang);
      pos[3 * i + 1] = r * Math.cos(lat) * Math.sin(ang);
      pos[3 * i + 2] = r * Math.sin(lat);
      const edge = r + s.size[i] * k * 1.3;
      if (vis[i] > 0 && edge > reach[t]) reach[t] = edge;
    }
    if (s.center >= 0) { pos[3 * s.center] = 0; pos[3 * s.center + 1] = 0; pos[3 * s.center + 2] = 0; }
    if (member) {
      // Members evenly round the sun, grouped by type; a few sit on one ring, many fill the zone.
      const list = s.aspect.members.filter((i) => vis[i] > 0).sort((x, y) => s.type[x] - s.type[y] || s.seed[x] - s.seed[y]);
      list.forEach((i, j) => {
        const ang = Math.PI / 2 + (2 * Math.PI * j) / list.length;
        const r = list.length <= 24 ? (zoneIn + zoneOut) / 2 : Math.sqrt(zoneIn * zoneIn + (zoneOut * zoneOut - zoneIn * zoneIn) * mix(i));
        const lat = s.mode === "solar3d" ? Math.asin(2 * mix(i + 104729) - 1) * 0.88 : 0;
        pos[3 * i] = r * Math.cos(lat) * Math.cos(ang);
        pos[3 * i + 1] = r * Math.cos(lat) * Math.sin(ang);
        pos[3 * i + 2] = r * Math.sin(lat);
      });
    }
    s.sectors = Array.from(counts, (c, t) => (c ? { t, from: start[t], width: width[t], count: c, reach: reach[t] } : null)).filter(Boolean);
  }

  // The first step of the solar view: one planet per type on a ring round the organization, its
  // size by how many entities it has (only the chosen types when type filters are on).
  function typesLayout() {
    const counts = new Float64Array(s.header.types.length);
    const only = s.types ? new Set(s.types.map((t) => s.header.types.indexOf(t))) : null;
    for (let i = 0; i < s.n; i++) if (!only || only.has(s.type[i])) counts[s.type[i]]++;
    const list = [];
    counts.forEach((c, t) => { if (c) list.push({ t, count: c }); });
    const most = Math.max(1, ...list.map((x) => x.count));
    const ring = Math.max(100, list.length * 16);
    const step = (2 * Math.PI) / Math.max(list.length, 1);
    list.forEach((x, k) => {
      const a = Math.PI / 2 - k * step;
      x.x = ring * Math.cos(a);
      x.y = ring * Math.sin(a);
      x.r = Math.min(ring * Math.sin(step / 2) * 0.8, ring * (0.045 + 0.09 * Math.sqrt(x.count / most)));
    });
    s.tPlanets = list;
    s.R = { R0: 0, R1: ring * 1.25, sun: ring * 0.2, edges: [0, ring], inBand: [0, 0, 0, 0], inner: null };
    s.sectors = [];
  }

  function planetTexture(colour, seed) {
    const cv = document.createElement("canvas");
    cv.width = cv.height = 256;
    const g = cv.getContext("2d");
    const c = new T.Color(colour);
    const rgb = (k) => `rgb(${Math.round(Math.min(1, c.r * k) * 255)},${Math.round(Math.min(1, c.g * k) * 255)},${Math.round(Math.min(1, c.b * k) * 255)})`;
    g.save();
    g.beginPath();
    g.arc(128, 128, 120, 0, Math.PI * 2);
    g.clip();
    for (let y = 0; y < 256; y += 4) {
      const band = Math.sin(y * (0.05 + seed * 0.03) + seed * 31) * 0.5 + Math.sin(y * 0.17 + seed * 13) * 0.15;
      g.fillStyle = rgb(0.85 + 0.15 * band);
      g.fillRect(0, y, 256, 4);
    }
    const light = g.createRadialGradient(80, 76, 10, 128, 128, 128);
    light.addColorStop(0, "rgba(255,255,255,0.28)");
    light.addColorStop(0.55, "rgba(0,0,0,0)");
    light.addColorStop(1, "rgba(0,0,0,0.55)");
    g.fillStyle = light;
    g.fillRect(0, 0, 256, 256);
    g.restore();
    // A faint rim, so a dark type still stands out against the sky.
    g.beginPath();
    g.arc(128, 128, 120, 0, Math.PI * 2);
    g.strokeStyle = "rgba(232,234,240,0.35)";
    g.lineWidth = 3;
    g.stroke();
    const tex = new T.CanvasTexture(cv);
    tex.colorSpace = T.SRGBColorSpace;
    return tex;
  }

  function drawTypes() {
    if (s.tObjects) { s.scene.remove(s.tObjects); s.tObjects.traverse((x) => { if (x.material) { if (x.material.map) x.material.map.dispose(); x.material.dispose(); } }); }
    s.tObjects = null;
    if (!atTypes() || !s.tPlanets) return;
    const g = new T.Group();
    for (const x of s.tPlanets) {
      const sp = new T.Sprite(new T.SpriteMaterial({ map: planetTexture(s.palette.types[s.header.types[x.t]] || s.palette.text, (x.t * 0.137) % 1), transparent: true, depthWrite: false }));
      sp.position.set(x.x, x.y, 0);
      sp.scale.set(x.r * 2, x.r * 2, 1);
      g.add(sp);
    }
    s.tObjects = g;
    s.scene.add(g);
  }

  // The type planet under the pointer (its index in s.tPlanets), or -1; -2 for the sun.
  function typeAt(ev) {
    if (!atTypes() || !s.tPlanets || !s.renderer) return -1;
    const rect = s.renderer.domElement.getBoundingClientRect();
    const mx = ev.clientX - rect.left, my = ev.clientY - rect.top;
    const P = projector();
    for (let k = 0; k < s.tPlanets.length; k++) {
      const x = s.tPlanets[k];
      const q = P(x.x, x.y, 0, x.r);
      if (q && Math.hypot(q[0] - mx, q[1] - my) <= Math.max(q[2], 8)) return k;
    }
    const q = P(0, 0, 0, s.R.sun);
    if (q && Math.hypot(q[0] - mx, q[1] - my) <= Math.max(q[2], 10)) return -2;
    return -1;
  }

  // The types again (the first step), every entity at once, or one type's entities.
  function drillTypes() {
    Object.assign(s, { drill: "types", crumb: null, center: -1, near: null, trail: [], aspect: null, parent: null, focusOf: null });
    afterDrill();
    const k = s.tPlanets ? s.tPlanets.length : 0;
    s.hooks.note(`${num(s.n)} entities of ${count(k, "type", "types")} round the organization, each type a planet sized by how many it has. Click a type to see all of its entities; click the organization to see every entity at once.`);
  }

  function drillAll() {
    Object.assign(s, { drill: null, crumb: null });
    afterDrill();
    s.hooks.note(`${num(s.n)} entities in orbit round the organization: the closer, the more confident. Click a planet for its details; right-click to put it at the centre. Reset returns to the types.`);
  }

  function drillType(t) {
    Object.assign(s, { drill: t, crumb: null, center: -1, near: null, trail: [], aspect: null, parent: null, focusOf: null });
    afterDrill();
    const n = s.shown ? s.shown.length : 0;
    s.hooks.note(`${count(n, typeLabel(s.header.types[t]).replace(/s$/, "").toLowerCase(), typeLabel(s.header.types[t]).toLowerCase())}: the closer, the more confident. Click one to put it at the centre with what it relates to around it.`);
  }

  function afterDrill() {
    unselect();
    applyVisibility();
    relayout();
    if (s.hooks.trail) s.hooks.trail(trail());
    if (s.hooks.detail && s.hooks.cleared) s.hooks.cleared();
  }

  function sizeK() {
    if (grouped()) return s.grouping ? s.grouping.k : 1;
    if (!solar() || !s.R) return 1;
    const shown = s.shown ? s.shown.length : s.n;
    return Math.min(4, Math.max(1, Math.sqrt((Math.PI * s.R.R1 * s.R.R1) / Math.max(shown, 1)) / 4));
  }


  function sunTexture(colour) {
    const cv = document.createElement("canvas");
    cv.width = cv.height = 256;
    const g = cv.getContext("2d");
    const c = new T.Color(colour);
    const rgb = (k, a) => `rgba(${Math.round(Math.min(1, c.r * k) * 255)},${Math.round(Math.min(1, c.g * k) * 255)},${Math.round(Math.min(1, c.b * k) * 255)},${a})`;
    const grad = g.createRadialGradient(118, 112, 4, 128, 128, 128);
    grad.addColorStop(0, rgb(1.5, 1));
    grad.addColorStop(0.38, rgb(1.1, 1));
    grad.addColorStop(0.5, rgb(0.9, 0.9));
    grad.addColorStop(0.62, rgb(0.8, 0.25));
    grad.addColorStop(1, rgb(0.6, 0));
    g.fillStyle = grad;
    g.fillRect(0, 0, 256, 256);
    const tex = new T.CanvasTexture(cv);
    tex.colorSpace = T.SRGBColorSpace;
    return tex;
  }

  // The sun (the organization, or the entity the view is centred on), the orbits that mark the
  // confidence bands, and lines from the sun to what refers to it directly.
  function drawSolar() {
    for (const o of [s.sun, s.orbits]) if (o) { s.scene.remove(o); o.traverse((x) => { if (x.geometry) x.geometry.dispose(); if (x.material) { if (x.material.map) x.material.map.dispose(); x.material.dispose(); } }); }
    s.sun = s.orbits = null;
    if (!solar()) return;
    let colour = s.palette.sun || "#E8A84A";
    if (s.center >= 0) colour = s.palette.types[s.header.types[s.type[s.center]]] || s.palette.text;
    else if (atType()) colour = s.palette.types[s.header.types[s.drill]] || colour;
    else if (s.aspect) {
      const kinds = new Set(s.aspect.members.map((i) => s.type[i]));
      if (kinds.size === 1) colour = s.palette.types[s.header.types[[...kinds][0]]] || colour;
    }
    const sun = new T.Sprite(new T.SpriteMaterial({ map: sunTexture(colour), transparent: true, depthWrite: false }));
    sun.scale.set(s.R.sun * 4, s.R.sun * 4, 1);
    sun.renderOrder = -2;
    s.sun = sun;
    s.scene.add(sun);
    const g = new T.Group();
    const mat = new T.LineBasicMaterial({ color: hex(s.palette.edge), transparent: true, opacity: 0.55 });
    for (const r of s.R.edges.slice(1)) {
      const pts = [];
      for (let k = 0; k <= 256; k++) { const a = (k / 256) * Math.PI * 2; pts.push(r * Math.cos(a), r * Math.sin(a), -1); }
      const geo = new T.BufferGeometry();
      geo.setAttribute("position", new T.BufferAttribute(new Float32Array(pts), 3));
      g.add(new T.Line(geo, mat));
    }
    if (s.focusOf && s.near) {
      // Each related planet joined to what it hangs from: a member of the aspect, the entity at
      // the centre (the sun), or a related planet nearer the centre.
      const segs = [];
      const flat = s.mode === "solar";
      const z = (gi) => (flat ? -0.5 : s.posS[3 * gi + 2]);
      for (const [gi, d] of s.near) {
        if (d < 1 || s.base[gi] <= 0) continue;
        const p = s.parent && s.parent.get(gi);
        const toSun = p === undefined || p === s.center || s.base[p] <= 0;
        segs.push(s.posS[3 * gi], s.posS[3 * gi + 1], z(gi));
        if (toSun) segs.push(0, 0, flat ? -0.5 : 0);
        else segs.push(s.posS[3 * p], s.posS[3 * p + 1], z(p));
        if (segs.length >= 6 * 5000) break;
      }
      if (segs.length) {
        const geo = new T.BufferGeometry();
        geo.setAttribute("position", new T.BufferAttribute(new Float32Array(segs), 3));
        const opacity = 0.3 * Math.min(1, Math.sqrt(40 / (segs.length / 6)));
        g.add(new T.LineSegments(geo, new T.LineBasicMaterial({ color: hex(colour), transparent: true, opacity })));
      }
    }
    g.renderOrder = -3;
    s.orbits = g;
    s.scene.add(g);
    drawTypes();
  }

  // Where the confidence bands start (the words are the server's: GET /api/v1/graph/confidence).
  const BANDS = [[0.85, "high confidence"], [0.65, "good confidence"], [0.45, "moderate confidence"], [0, "low confidence"]];

  function systemOf(i) {
    const sys = s.header.systems;
    let lo = 0, hi = sys.length - 1;
    while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (sys[mid].start <= i) lo = mid; else hi = mid - 1; }
    return sys[lo];
  }

  // ---------------------------------------------------------------- scene

  function colours() {
    const types = s.header.types.map((t) => hex(s.palette.types[t] || s.palette.text));
    while (types.length < 16) types.push(hex(s.palette.text));
    const st = s.header.statuses.map((x) => hex(x ? s.palette.attestation[x] : s.palette.background));
    return { types, st };
  }

  function build() {
    const host = s.host;
    host.replaceChildren();
    const w = host.clientWidth || 800, h = host.clientHeight || 600;
    s.renderer = new T.WebGLRenderer({ antialias: true, powerPreference: "high-performance" });
    s.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    s.renderer.setSize(w, h);
    s.renderer.setClearColor(hex(s.palette.background), 1);
    host.append(s.renderer.domElement);
    s.overlay = el("div", "galaxy-labels");
    s.tip = el("div", "galaxy-tip");
    s.tip.hidden = true;
    host.append(s.overlay, s.tip);
    s.scene = new T.Scene();

    const g = new T.BufferGeometry();
    if (solar()) solarLayout();
    if (atTypes()) typesLayout();
    if (grouped()) groupLayout();
    g.setAttribute("position", new T.BufferAttribute(positions(), 3));
    g.setAttribute("aVis", new T.BufferAttribute(s.vis, 1));
    g.setAttribute("aSize", new T.BufferAttribute(s.size, 1));
    g.setAttribute("aType", new T.BufferAttribute(s.type, 1));
    g.setAttribute("aStatus", new T.BufferAttribute(s.status, 1));
    g.setAttribute("aFind", new T.BufferAttribute(s.finds, 1));
    g.setAttribute("aStar", new T.BufferAttribute(s.star, 1));
    g.setAttribute("aSeed", new T.BufferAttribute(s.seed, 1));
    const c = colours();
    const mat = new T.ShaderMaterial({
      vertexShader: VERT,
      fragmentShader: FRAG,
      transparent: true,
      depthWrite: true,
      uniforms: {
        uScale: { value: 1 }, uOrtho: { value: deep() ? 0 : 1 }, uSel: { value: -1 }, uK: { value: sizeK() },
        uColors: { value: c.types }, uStatus: { value: c.st },
        uMoon: { value: hex(s.palette.text) }, uSelColor: { value: hex(s.palette.text) },
      },
    });
    s.points = new T.Points(g, mat);
    s.points.frustumCulled = false;
    s.scene.add(s.points);

    drawSolar();
    drawGroups();
    const extent = galaxyExtent();
    if (deep()) {
      s.camera = new T.PerspectiveCamera(50, w / h, extent / 5000, extent * 20);
      s.camera.position.set(0, -extent * 1.7, extent * 1.5);
      s.camera.up.set(0, 0, 1);
      s.controls = new G.OrbitControls(s.camera, s.renderer.domElement);
      s.controls.zoomToCursor = true;
      s.scene.add(starfield(extent));
    } else {
      s.camera = new T.OrthographicCamera(-w / 2, w / 2, h / 2, -h / 2, -extent * 4, extent * 4);
      s.camera.position.set(0, 0, extent * 2);
      s.camera.zoom = Math.min(w, h) / ((w < 700 ? 2.35 : 2.1) * extent);
      s.camera.updateProjectionMatrix();
      s.controls = new G.MapControls(s.camera, s.renderer.domElement);
      s.controls.enableRotate = false;
      s.controls.zoomToCursor = true;
      s.controls.screenSpacePanning = true;
    }
    s.controls.enableDamping = false;
    s.controls.addEventListener("change", redraw);
    s.camera.lookAt(0, 0, 0);
    s.controls.update();

    const el_ = s.renderer.domElement;
    el_.addEventListener("click", (ev) => {
      const tk = typeAt(ev);
      if (tk >= 0) { drillType(s.tPlanets[tk].t); return; }
      if (tk === -2) { drillAll(); return; }
      if (atType()) { const i = pick(ev); if (i >= 0) center(i).catch((e) => say(e.message, "error")); return; }
      const gk = groupAt(ev);
      if (gk >= 0) { unselect(); if (s.hooks.group) s.hooks.group(groupInfo(gk), { flyTo, select, center, centerSet }); return; }
      const i = pick(ev);
      if (i >= 0) select(i); else unselect();
    });
    // Right-click (not a right-drag, which moves the 3D view) makes a planet the centre.
    el_.addEventListener("pointerdown", (ev) => { if (ev.button === 2) s.down = [ev.clientX, ev.clientY]; });
    el_.addEventListener("pointerup", (ev) => {
      if (ev.button !== 2 || !s.down) return;
      const moved = Math.hypot(ev.clientX - s.down[0], ev.clientY - s.down[1]);
      s.down = null;
      if (moved > 5) return;
      const gk = groupAt(ev);
      if (gk >= 0) { const gr = s.grouping.groups[gk]; centerSet(gr.indexes, groupName(gr)).catch((e) => say(e.message, "error")); return; }
      const i = pick(ev);
      if (i >= 0) center(i).catch((e) => say(e.message, "error"));
    });
    el_.addEventListener("contextmenu", (ev) => ev.preventDefault());
    el_.addEventListener("dblclick", (ev) => { const i = pick(ev); if (i >= 0) flyTo(i); });
    let last = 0;
    el_.addEventListener("pointermove", (ev) => {
      const now = performance.now();
      if (now - last < 90) return;
      last = now;
      hover(ev);
    });
    el_.addEventListener("pointerleave", () => { s.tip.hidden = true; });
    s.ro = new ResizeObserver(() => resize());
    s.ro.observe(host);
    redraw();
  }

  function starfield(extent) {
    const n = 4000, p = new Float32Array(3 * n);
    for (let i = 0; i < n; i++) {
      const u = Math.random() * 2 - 1, a = Math.random() * Math.PI * 2, r = extent * (4 + Math.random() * 4);
      const k = Math.sqrt(1 - u * u);
      p[3 * i] = r * k * Math.cos(a); p[3 * i + 1] = r * k * Math.sin(a); p[3 * i + 2] = r * u;
    }
    const g = new T.BufferGeometry();
    g.setAttribute("position", new T.BufferAttribute(p, 3));
    return new T.Points(g, new T.PointsMaterial({ color: hex(s.palette.edge), size: 1.2, sizeAttenuation: false }));
  }

  function positions() { return s.mode === "3d" ? s.pos3 : solar() ? s.posS : grouped() ? s.posG : s.pos2; }

  function galaxyExtent() {
    if (grouped()) return s.grouping && s.grouping.extent ? s.grouping.extent : 50;
    if (solar()) {
      let reach = s.R.edges[1];
      for (const sec of s.sectors || []) reach = Math.max(reach, sec.reach || 0);
      return reach * 1.38; // room outside the planets for the types' names
    }
    let e = 10;
    for (const sy of s.header.systems) e = Math.max(e, Math.hypot(sy.x, sy.y) + sy.radius);
    return e;
  }

  function resize() {
    if (!s.renderer) return;
    const w = s.host.clientWidth, h = s.host.clientHeight;
    if (!w || !h) return;
    s.renderer.setSize(w, h);
    if (deep()) s.camera.aspect = w / h;
    else Object.assign(s.camera, { left: -w / 2, right: w / 2, top: h / 2, bottom: -h / 2 });
    s.camera.updateProjectionMatrix();
    redraw();
  }

  function scale() {
    const h = s.renderer.domElement.height;
    if (deep()) return h / (2 * Math.tan((s.camera.fov * Math.PI) / 360));
    return (h / (s.camera.top - s.camera.bottom)) * s.camera.zoom;
  }

  function redraw() {
    if (s.frame) return;
    s.frame = requestAnimationFrame(() => {
      s.frame = 0;
      if (!s.renderer) return;
      s.points.material.uniforms.uScale.value = scale();
      s.renderer.render(s.scene, s.camera);
      labels();
    });
  }

  // ---------------------------------------------------------------- screen space

  function projector() {
    s.camera.updateMatrixWorld();
    const m = new T.Matrix4().multiplyMatrices(s.camera.projectionMatrix, s.camera.matrixWorldInverse).elements;
    const W = s.renderer.domElement.clientWidth, H = s.renderer.domElement.clientHeight;
    const k = scale() / (s.renderer.getPixelRatio() || 1);
    const ortho = !deep();
    return (x, y, z, r) => {
      const cw = m[3] * x + m[7] * y + m[11] * z + m[15];
      if (cw <= 0) return null;
      const sx = ((m[0] * x + m[4] * y + m[8] * z + m[12]) / cw + 1) * 0.5 * W;
      const sy = (1 - (m[1] * x + m[5] * y + m[9] * z + m[13]) / cw) * 0.5 * H;
      return [sx, sy, ortho ? r * k : (r * k) / cw, cw];
    };
  }

  function pick(ev) {
    const rect = s.renderer.domElement.getBoundingClientRect();
    const mx = ev.clientX - rect.left, my = ev.clientY - rect.top;
    const P = projector();
    const pos = positions();
    let best = -1, bestD = Infinity;
    const k = sizeK();
    for (let i = 0; i < s.n; i++) {
      if (s.vis[i] < 0.01) continue;
      const q = P(pos[3 * i], pos[3 * i + 1], pos[3 * i + 2], s.size[i] * k);
      if (!q) continue;
      const dx = q[0] - mx, dy = q[1] - my;
      const reach = Math.max(q[2], 5);
      const d2 = dx * dx + dy * dy;
      if (d2 > reach * reach) continue;
      const d = deep() ? q[3] : d2;
      if (d < bestD) { bestD = d; best = i; }
    }
    return best;
  }

  async function hover(ev) {
    const tk = typeAt(ev);
    if (tk !== -1) {
      const rect = s.renderer.domElement.getBoundingClientRect();
      if (tk === -2) s.tip.textContent = "The organization: click to see every entity at once";
      else {
        const x = s.tPlanets[tk];
        s.tip.textContent = `${typeLabel(s.header.types[x.t])} · ${num(x.count)}: click to see them all`;
      }
      s.tip.style.left = `${ev.clientX - rect.left + 14}px`;
      s.tip.style.top = `${ev.clientY - rect.top + 10}px`;
      s.tip.hidden = false;
      return;
    }
    const gk = groupAt(ev);
    if (gk >= 0) {
      const gr = s.grouping.groups[gk];
      const rect = s.renderer.domElement.getBoundingClientRect();
      s.tip.textContent = `${groupName(gr)} · ${num(gr.count)}: click for its members, right-click to put it at the centre`;
      s.tip.style.left = `${ev.clientX - rect.left + 14}px`;
      s.tip.style.top = `${ev.clientY - rect.top + 10}px`;
      s.tip.hidden = false;
      return;
    }
    const i = pick(ev);
    if (i < 0) { s.tip.hidden = true; return; }
    const name = want(i);
    const rect = s.renderer.domElement.getBoundingClientRect();
    s.tip.textContent = `${name || "…"} · ${typeLabel(s.header.types[s.type[i]])} · ${words(s.conf[i])}${atType() ? ": click to put it at the centre" : ""}`;
    s.tip.style.left = `${ev.clientX - rect.left + 14}px`;
    s.tip.style.top = `${ev.clientY - rect.top + 10}px`;
    s.tip.hidden = false;
  }

  function words(c) { for (const [at, w] of BANDS) if (c >= at) return w; return BANDS[BANDS.length - 1][1]; }

  function typeLabel(t) {
    return (s.hooks.typeLabels && s.hooks.typeLabels[t]) || t;
  }

  // Names on the map: each system's, then each planet's once it is big enough to read.
  function labels() {
    if (!s.overlay || !s.header) return;
    if (solar()) { solarLabels(); return; }
    if (grouped()) { groupLabels(); return; }
    const P = projector();
    const W = s.renderer.domElement.clientWidth, H = s.renderer.domElement.clientHeight;
    const shown = [];
    const sysOn = [];
    for (const sy of s.header.systems) {
      const q = P(sy.x, sy.y, s.mode === "3d" ? sy.z : 0, sy.radius);
      if (!q || q[0] < -q[2] || q[0] > W + q[2] || q[1] < -q[2] || q[1] > H + q[2]) continue;
      sysOn.push([sy, q]);
    }
    sysOn.sort((a, b) => b[1][2] - a[1][2]);
    for (const [sy, q] of sysOn.slice(0, 60)) {
      if (q[2] < 16) break;
      shown.push(["sys", sy.name, q[0], q[1] - q[2] - 4, sy.count]);
    }
    const pos = positions();
    const planets = [];
    for (const [sy, q] of sysOn) {
      if (q[2] < 220) break;
      if (sy.count > 50000) continue;
      const got = s.names.get(`${sy.start}`);
      if (!got) { names(sy.start, sy.count); continue; }
      for (let i = sy.start; i < sy.start + sy.count; i++) {
        const p = P(pos[3 * i], pos[3 * i + 1], pos[3 * i + 2], s.size[i]);
        if (!p || p[2] < 5 || p[0] < 0 || p[0] > W || p[1] < 0 || p[1] > H) continue;
        planets.push([p[2], got[i - sy.start], p[0], p[1] + p[2] + 2]);
      }
    }
    planets.sort((a, b) => b[0] - a[0]);
    // Place names largest first; a name that would overlap one already placed is left out.
    const taken = [];
    const free = (x0, y0, x1, y1) => {
      for (const b of taken) if (x0 < b[2] && x1 > b[0] && y0 < b[3] && y1 > b[1]) return false;
      taken.push([x0, y0, x1, y1]);
      return true;
    };
    const kids = [];
    for (const [, text, x, y, n] of shown) {
      const t = n > 1 ? `${text} · ${num(n)}` : text;
      const w = t.length * 7.4;
      if (!free(x - w / 2, y - 18, x + w / 2, y)) continue;
      const d = el("div", "sys", t);
      d.style.transform = `translate(${Math.round(x)}px, ${Math.round(y)}px) translate(-50%, -100%)`;
      kids.push(d);
    }
    let placed = 0;
    for (const [, text, x, y] of planets) {
      if (placed >= 180) break;
      const w = text.length * 6.2;
      if (!free(x - w / 2, y, x + w / 2, y + 14)) continue;
      const d = el("div", "planet", text);
      d.style.transform = `translate(${Math.round(x)}px, ${Math.round(y)}px) translate(-50%, 0)`;
      kids.push(d);
      placed++;
    }
    s.overlay.replaceChildren(...kids);
  }

  // In the solar view: the sun's name, the confidence bands, each type's sector, and the names of
  // the largest planets on screen that have room for one.
  function solarLabels() {
    const P = projector();
    const W = s.renderer.domElement.clientWidth, H = s.renderer.domElement.clientHeight;
    const taken = [];
    const free = (x0, y0, x1, y1) => {
      for (const b of taken) if (x0 < b[2] && x1 > b[0] && y0 < b[3] && y1 > b[1]) return false;
      taken.push([x0, y0, x1, y1]);
      return true;
    };
    const kids = [];
    const put = (cls, text, x, y, w, h, tx) => {
      if (x + w / 2 < 0 || x - w / 2 > W || y < -h || y > H + h) return;
      if (!free(x - w / 2, y - h, x + w / 2, y)) return;
      const d = el("div", cls, text);
      d.style.transform = `translate(${Math.round(x)}px, ${Math.round(y)}px) ${tx || "translate(-50%, -100%)"}`;
      kids.push(d);
    };
    const sun = P(0, 0, 0, s.R.sun);
    if (atTypes()) {
      if (sun) put("sun", "The organization", sun[0], sun[1] + sun[2] * 1.3 + 18, 16 * 8, 18);
      for (const x of s.tPlanets || []) {
        const q = P(x.x, x.y, 0, x.r);
        if (!q) continue;
        const t = `${typeLabel(s.header.types[x.t])} · ${num(x.count)}`;
        put("sys", t, q[0], q[1] + q[2] + 20, t.length * 7.4, 18);
      }
      s.overlay.replaceChildren(...kids);
      return;
    }
    if (sun) {
      const t = s.center >= 0 ? (want(s.center) || "…") : atType() ? `${typeLabel(s.header.types[s.drill])} · ${num(s.shown ? s.shown.length : 0)}` : s.aspect ? `${s.aspect.label} · ${num(s.aspect.members.length)}` : "The organization";
      put("sun", t, sun[0], sun[1] + sun[2] * 1.3 + 18, t.length * 8, 18);
    }
    // Each band's name on its ring, at the top (where it is not hidden by the sun's name).
    BANDS.forEach(([, w], b) => {
      if (!s.R.inBand[b]) return;
      const q = P(0, s.R.edges[b + 1], 0, 1);
      if (q) put("band", w, q[0], q[1] - 2, w.length * 6.6, 14);
    });
    for (const sec of atType() ? [] : s.sectors || []) {
      const a = sec.from + sec.width / 2;
      const r = (sec.reach || s.R.R1) + 0.03 * s.R.R1;
      const q = P(Math.cos(a) * r, Math.sin(a) * r, 0, 1);
      if (!q || sec.width < 0.06) continue;
      const t = `${typeLabel(s.header.types[sec.t])} · ${num(sec.count)}`;
      // Anchored by its inner edge, so the name runs outward from the circle, clear of the planets.
      const w = t.length * 7.4, h = 18;
      let cx = q[0] + (w / 2) * Math.cos(a), cy = q[1] - (h / 2) * Math.sin(a);
      // In a narrow window, slide the name along the edge rather than off it.
      if (cx - w / 2 < 4) cx = w / 2 + 4;
      if (cx + w / 2 > W - 4) cx = W - w / 2 - 4;
      if (cy - h / 2 < 4) cy = h / 2 + 4;
      if (cy + h / 2 > H - 4) cy = H - h / 2 - 4;
      put("sys", t, cx, cy + h / 2, w, h);
    }
    const pos = s.posS;
    const list = s.shown || null;
    const n = list ? list.length : s.n;
    const k = P(0, 0, 0, 1);
    const k1 = sizeK();
    const big = [];
    if (k && (n <= 300000 || k[2] >= 5)) {
      for (let j = 0; j < n; j++) {
        const i = list ? list[j] : j;
        if (s.vis[i] < 0.5 || i === s.center) continue;
        const p = P(pos[3 * i], pos[3 * i + 1], pos[3 * i + 2], s.size[i] * k1);
        if (!p || p[2] < 4 || p[0] < 0 || p[0] > W || p[1] < 0 || p[1] > H) continue;
        big.push([p[2], i, p[0], p[1] + p[2] + 2]);
      }
    }
    big.sort((a, b) => b[0] - a[0]);
    let placed = 0;
    for (const [, i, x, y] of big.slice(0, 600)) {
      if (placed >= 160) break;
      const text = want(i);
      if (text == null) continue;
      const w = text.length * 6.2;
      if (!free(x - w / 2, y, x + w / 2, y + 14)) continue;
      const d = el("div", "planet", text);
      d.style.transform = `translate(${Math.round(x)}px, ${Math.round(y)}px) translate(-50%, 0)`;
      kids.push(d);
      placed++;
    }
    s.overlay.replaceChildren(...kids);
  }

  // ---------------------------------------------------------------- group by

  function groupName(gr) { return gr.label; }

  function groupInfo(k) {
    const gr = s.grouping.groups[k];
    return { label: groupName(gr), count: gr.count, indexes: gr.indexes, key: gr.key, type: gr.type, field: s.grouping.field, of: s.grouping.type };
  }

  // Each group a small solar system, packed in rows largest first; within one, planets nearer
  // the sun the more confident they are, spread round it.
  function groupLayout() {
    const G = s.grouping;
    s.posG = s.posG && s.posG.length === 3 * s.n ? s.posG : new Float32Array(3 * s.n);
    if (!G) return;
    const radius = G.groups.map((gr) => Math.max(10, Math.sqrt((14 * gr.count) / Math.PI) * 1.15));
    const gap = 0.45;
    const area = radius.reduce((a, r) => a + (2 * r * (1 + gap)) ** 2, 0);
    const rowWidth = Math.max(2 * radius[0] * (1 + gap), Math.sqrt(area) * 1.15);
    const centres = [];
    let x = 0, y = 0, rowH = 0, maxX = 0;
    radius.forEach((r) => {
      const d = 2 * r * (1 + gap);
      if (x > 0 && x + d > rowWidth) { y -= rowH; x = 0; rowH = 0; }
      centres.push([x + d / 2, y - d / 2]);
      x += d;
      rowH = Math.max(rowH, d);
      maxX = Math.max(maxX, x);
    });
    const minY = y - rowH;
    const ox = maxX / 2, oy = minY / 2;
    for (const c of centres) { c[0] -= ox; c[1] -= oy; }
    G.centres = centres;
    G.radius = radius;
    G.extent = Math.max(maxX, -minY) / 2 * 1.08;
    G.k = 1.2;
    const pos = s.posG;
    G.groups.forEach((gr, k) => {
      const [cx, cy] = centres[k], R = radius[k], rIn = 0.32 * R;
      for (const i of gr.indexes) {
        const u = Math.min(0.98, Math.max(0.02, 0.5 * (1 - s.conf[i]) + 0.5 * mix(i)));
        const r = Math.sqrt(rIn * rIn + (R * R - rIn * rIn) * u);
        const a = 2 * Math.PI * s.seed[i];
        pos[3 * i] = cx + r * Math.cos(a);
        pos[3 * i + 1] = cy + r * Math.sin(a);
        pos[3 * i + 2] = 0;
      }
    });
  }

  // The suns of the groups, and lines between groups that refer to each other (fainter for few).
  function drawGroups() {
    if (s.gObjects && s.scene) s.scene.remove(s.gObjects);
    s.gObjects = null;
    if (!grouped() || !s.grouping || !s.grouping.centres) return;
    const G = s.grouping;
    const group = new T.Group();
    const most = Math.max(1, ...G.links.map((l) => l.references));
    const buckets = [[], [], []];
    for (const l of G.links) {
      const a = G.centres[l.a], b = G.centres[l.b];
      if (!a || !b) continue;
      const w = Math.log1p(l.references) / Math.log1p(most);
      buckets[w > 0.66 ? 2 : w > 0.33 ? 1 : 0].push(a[0], a[1], -1, b[0], b[1], -1);
    }
    buckets.forEach((segs, j) => {
      if (!segs.length) return;
      const geo = new T.BufferGeometry();
      geo.setAttribute("position", new T.BufferAttribute(new Float32Array(segs), 3));
      group.add(new T.LineSegments(geo, new T.LineBasicMaterial({ color: hex(s.palette.edge), transparent: true, opacity: [0.18, 0.35, 0.6][j] })));
    });
    G.groups.forEach((gr, k) => {
      const colour = gr.key === "(unassigned)" ? (s.palette.muted || "#555A6A") : gr.type ? (s.palette.types[gr.type] || s.palette.sun || "#E8A84A") : (s.palette.sun || "#E8A84A");
      const sun = new T.Sprite(new T.SpriteMaterial({ map: sunTexture(colour), transparent: true, depthWrite: false }));
      const R = G.radius[k];
      sun.scale.set(R * 0.55, R * 0.55, 1);
      sun.position.set(G.centres[k][0], G.centres[k][1], -0.5);
      group.add(sun);
    });
    s.gObjects = group;
    s.scene.add(group);
  }

  // The group whose sun is under the pointer, or -1.
  function groupAt(ev) {
    if (!grouped() || !s.grouping || !s.grouping.centres || !s.renderer) return -1;
    const rect = s.renderer.domElement.getBoundingClientRect();
    const mx = ev.clientX - rect.left, my = ev.clientY - rect.top;
    const P = projector();
    let best = -1, bestD = Infinity;
    s.grouping.centres.forEach((c, k) => {
      const q = P(c[0], c[1], 0, s.grouping.radius[k] * 0.16);
      if (!q) return;
      const d = Math.hypot(q[0] - mx, q[1] - my);
      if (d <= Math.max(q[2], 10) && d < bestD) { bestD = d; best = k; }
    });
    return best;
  }

  function groupLabels() {
    const P = projector();
    const W = s.renderer.domElement.clientWidth, H = s.renderer.domElement.clientHeight;
    const kids = [];
    const taken = [];
    const free = (x0, y0, x1, y1) => {
      for (const b of taken) if (x0 < b[2] && x1 > b[0] && y0 < b[3] && y1 > b[1]) return false;
      taken.push([x0, y0, x1, y1]);
      return true;
    };
    const G = s.grouping;
    if (!G || !G.centres) { s.overlay.replaceChildren(); return; }
    const order = G.groups.map((gr, k) => k);
    for (const k of order) {
      const q = P(G.centres[k][0], G.centres[k][1], 0, G.radius[k]);
      if (!q || q[0] < -q[2] || q[0] > W + q[2] || q[1] < -q[2] || q[1] > H + q[2]) continue;
      const t = `${groupName(G.groups[k])} · ${num(G.groups[k].count)}`;
      const w = t.length * 7.4;
      const y = q[1] + q[2] + 16;
      if (!free(q[0] - w / 2, y - 18, q[0] + w / 2, y)) continue;
      const d = el("div", "sys", t);
      d.style.transform = `translate(${Math.round(q[0])}px, ${Math.round(y)}px) translate(-50%, -100%)`;
      kids.push(d);
    }
    const pos = s.posG;
    const big = [];
    for (const gr of G.groups) for (const i of gr.indexes) {
      if (s.vis[i] < 0.5) continue;
      const p = P(pos[3 * i], pos[3 * i + 1], 0, s.size[i] * G.k);
      if (!p || p[2] < 5 || p[0] < 0 || p[0] > W || p[1] < 0 || p[1] > H) continue;
      big.push([p[2], i, p[0], p[1] + p[2] + 2]);
      if (big.length > 3000) break;
    }
    big.sort((a, b) => b[0] - a[0]);
    let placed = 0;
    for (const [, i, x, y] of big.slice(0, 500)) {
      if (placed >= 150) break;
      const text = want(i);
      if (text == null) continue;
      const w = text.length * 6.2;
      if (!free(x - w / 2, y, x + w / 2, y + 14)) continue;
      const d = el("div", "planet", text);
      d.style.transform = `translate(${Math.round(x)}px, ${Math.round(y)}px) translate(-50%, 0)`;
      kids.push(d);
      placed++;
    }
    s.overlay.replaceChildren(...kids);
  }

  // Group the entities of a type by one of its fields (the group view).
  async function groupBy(type, field) {
    const v = s.header.version;
    const r = await api(`/api/v1/graph/galaxy/${encodeURIComponent(v)}/groups?type=${encodeURIComponent(type)}&field=${encodeURIComponent(field)}`);
    if (s.header.version !== v) return;
    s.grouping = { type, field, groups: r.groups, links: r.links };
    if (!grouped()) return;
    groupLayout();
    applyVisibility();
    if (s.points) {
      s.points.geometry.getAttribute("position").needsUpdate = true;
      s.points.material.uniforms.uK.value = sizeK();
      drawGroups();
      fit();
    }
    const unassigned = r.groups.find((gr) => gr.key === "(unassigned)");
    const lower = (w) => (/[A-Z]{2}/.test(w) ? w : w.toLowerCase());
    s.hooks.note(
      `${count(r.groups.length, "group", "groups")} of ${num(r.groups.reduce((a, gr) => a + gr.count, 0))} ${lower(typeLabel(type))}` +
        (unassigned ? `; ${num(unassigned.count)} unassigned (no value yet: a gap worth closing)` : "") +
        ". Lines join groups that refer to each other. Click a sun for its members; right-click it to put the group at the centre with what it relates to.",
    );
  }

  // ---------------------------------------------------------------- what is shown

  // base: shown (1) or hidden (0) by the centre, the type filters and the query; vis: base, with
  // what is not connected to the selected planet dimmed.
  function applyVisibility() {
    const n = s.n, base = s.base;
    const types = s.types ? new Set(s.types.map((t) => s.header.types.indexOf(t))) : null;
    const inQuery = s.query ? new Uint8Array(n) : null;
    if (inQuery) for (const i of s.query) inQuery[i] = 1;
    const near = s.focusOf && s.near ? new Uint8Array(n) : null;
    if (near) for (const gi of s.near.keys()) near[gi] = 1;
    const shown = [];
    for (let i = 0; i < n; i++) {
      let v = 1;
      if (near && !near[i]) v = 0;
      // With something at the centre the server has already kept only related entities of the
      // chosen types (an aspect's own members stay, whatever their type).
      else if (!near && types && !types.has(s.type[i])) v = 0;
      if (v && inQuery && !inQuery[i] && i !== s.center) v = 0;
      if (atTypes()) v = 0; // the types are drawn as planets of their own
      else if (atType() && s.type[i] !== s.drill) v = 0;
      base[i] = v;
      if (v && (near || types || inQuery)) shown.push(i);
    }
    if (grouped()) {
      // Only the grouped entities (and, with a query, only those that match it).
      const member = new Uint8Array(n);
      if (s.grouping) for (const gr of s.grouping.groups) for (const i of gr.indexes) member[i] = 1;
      for (let i = 0; i < n; i++) base[i] = member[i] && (!inQuery || inQuery[i]) ? 1 : 0;
    }
    if (solar() && s.center >= 0) base[s.center] = 0; // it is the sun
    if (solar() && s.aspect && s.aspect.folded) for (const i of s.aspect.members) base[i] = 0;
    s.shown = near || types || inQuery ? shown : null;
    if (atTypes()) s.shown = [];
    else if (atType()) s.shown = shown.length || (types || inQuery) ? shown : Array.from({ length: n }, (_, i) => i).filter((i) => base[i] > 0);
    dim();
  }

  function dim(around) {
    s.vis.set(s.base);
    if (around) for (let i = 0; i < s.n; i++) if (s.vis[i] > 0 && !around.has(i)) s.vis[i] = DIM;
    if (s.points) s.points.geometry.getAttribute("aVis").needsUpdate = true;
  }

  function relayout() {
    if (!solar() || !s.points) return;
    solarLayout();
    if (atTypes()) typesLayout();
    s.points.geometry.getAttribute("position").needsUpdate = true;
    s.points.material.uniforms.uK.value = sizeK();
    drawSolar();
    fit();
  }

  function fit() {
    if (!s.renderer) return;
    const W = s.renderer.domElement.clientWidth || 800, H = s.renderer.domElement.clientHeight || 600;
    const extent = galaxyExtent();
    if (deep()) {
      s.controls.target.set(0, 0, 0);
      s.camera.position.set(0, -extent * 1.7, extent * 1.5);
    } else {
      s.controls.target.set(0, 0, 0);
      s.camera.position.set(0, 0, s.camera.position.z);
      s.camera.zoom = Math.min(W, H) / ((W < 700 ? 2.35 : 2.1) * extent);
      s.camera.updateProjectionMatrix();
    }
    s.controls.update();
    redraw();
  }

  function hasFilters() { return !!(s.types || s.query); }

  // Make planet i the centre: in the solar view it becomes the sun, with what it is related to in
  // orbit (only the chosen types when type filters are on); the galaxy views switch to it.
  // Above this many, an aspect's members fold into its sun (their number shown) and only what
  // they relate to orbits; below it each member is drawn in a ring round the sun.
  const ASPECT_DRAWN = 2000;

  // Make planet i the centre: in the solar view it becomes the sun, with what it is related to in
  // orbit (only the chosen types when type filters are on); the galaxy views switch to it.
  function center(i, opts) {
    return focus({ index: i }, opts);
  }

  // Make a set of planets (an aspect, such as a query's matches) the centre: the sun takes the
  // aspect's name, its members ring it, and what any of them is related to orbits outside.
  function centerSet(members, label, opts) {
    return focus({ members: Array.from(new Set(members)), label }, opts);
  }

  async function focus(f, opts) {
    const v = s.header.version;
    const depth = (opts && opts.depth) || (s.hooks.depth && s.hooks.depth()) || s.depth || 1;
    const members = f.members || [f.index];
    const r = await api(`/api/v1/graph/galaxy/${encodeURIComponent(v)}/around`, {
      method: "POST",
      body: { indexes: members, depth, types: s.types || [] },
    });
    if (f.index !== undefined && nameOf(f.index) == null) await one(f.index).catch(() => {});
    if (s.header.version !== v) return;
    for (const [i, n] of Object.entries(r.names || {})) if (nameOf(Number(i)) == null) s.names.set(`#${i}`, [n]);
    if (!(opts && opts.back) && s.focusOf) s.trail.push(s.focusOf);
    if (!s.focusOf) s.crumb = typeof s.drill === "number" ? s.drill : null;
    s.drill = null;
    s.focusOf = f;
    s.near = new Map(r.indexes.map((gi, k) => [gi, r.distance[k]]));
    s.parent = new Map(r.indexes.map((gi, k) => [gi, r.parent[k]]).filter(([, p]) => p >= 0));
    s.depth = depth;
    if (f.members) {
      s.center = -1;
      s.aspect = { members: f.members, label: f.label, folded: f.members.length > ASPECT_DRAWN, names: r.names || {} };
    } else {
      s.center = f.index;
      s.aspect = null;
    }
    if (!solar()) {
      s.mode = s.mode === "3d" ? "solar3d" : "solar";
      if (s.hooks.mode) s.hooks.mode(s.mode);
      applyVisibility();
      stop(true);
      build();
    } else {
      applyVisibility();
      relayout();
    }
    if (s.hooks.trail) s.hooks.trail(trail());
    const related = s.near.size - members.length;
    const what = f.members ? `${f.label} (${count(members.length, "entity", "entities")})` : want(f.index) || "This entity";
    s.hooks.note(
      `${what} at the centre: ${count(related, "related entity", "related entities")}` +
        (s.types ? " of the chosen types" : "") +
        ` within ${depth} ${depth === 1 ? "step" : "steps"}. Closer is more confident.` +
        (s.aspect && s.aspect.folded ? ` Over ${num(ASPECT_DRAWN)} members, so they are folded into the sun; their list is on the right.` : "") +
        " Reset returns to the types.",
    );
    if (f.members) {
      unselect();
      if (s.hooks.aspect) s.hooks.aspect({ label: f.label, members: f.members, names: r.names || {}, related }, { flyTo, select, center });
    } else select(f.index);
  }

  function trail() {
    const name = (f) => (f.members ? f.label : nameOf(f.index) || "…");
    const head = atType() ? [s.drill] : s.focusOf && s.crumb !== null ? [s.crumb] : [];
    return head.map((t) => ({ name: typeLabel(s.header.types[t]) }))
      .concat(s.trail.concat(s.focusOf ? [s.focusOf] : []).map((f) => ({ name: name(f) })));
  }

  // Back to an earlier step in the trail: the type the centring started from, or an earlier centre.
  async function back(k) {
    if (s.focusOf && s.crumb !== null) {
      if (k === 0) { drillType(s.crumb); return; }
      k -= 1;
    }
    const f = s.trail[k];
    s.trail = s.trail.slice(0, k);
    await focus(f, { back: true });
  }

  function setTypes(types) {
    s.types = types && types.length ? types.slice() : null;
    if (s.focusOf) return focus(s.focusOf, { back: true });
    applyVisibility();
    relayout();
    redraw();
    return Promise.resolve();
  }

  // Show only these planets (a query's answer), or every one again (null).
  function setQuery(indexes) {
    s.query = indexes ? indexes.slice() : null;
    if (indexes && s.drill === "types") s.drill = null;
    applyVisibility();
    relayout();
    redraw();
  }

  // Back to the start: the whole organization, no filters, nothing selected.
  function reset() {
    Object.assign(s, { center: -1, near: null, trail: [], types: null, query: null, depth: 1, aspect: null, parent: null, focusOf: null, drill: "types", crumb: null });
    unselect();
    applyVisibility();
    if (solar()) relayout(); else fit();
    redraw();
    if (s.hooks.trail) s.hooks.trail([]);
    if (solar()) drillTypes();
  }

  // ---------------------------------------------------------------- selection

  function unselect() {
    s.selected = -1;
    if (s.points) s.points.material.uniforms.uSel.value = -1;
    if (s.lines) { s.scene.remove(s.lines); s.lines.geometry.dispose(); s.lines = null; }
    dim();
    redraw();
  }

  async function select(i) {
    s.selected = i;
    s.points.material.uniforms.uSel.value = i;
    redraw();
    const v = s.header.version;
    let d;
    try { d = await api(`/api/v1/graph/galaxy/${encodeURIComponent(v)}/nodes/${i}`); }
    catch (e) { say(e.message, "error"); return; }
    if (s.selected !== i || s.header.version !== v) return;
    drawReferences(i, d.references);
    // What is not connected to it fades (in the solar view centred on it, everything shown is).
    if (!(solar() && i === s.center)) dim(new Set([i, ...d.references.map((r) => r.index)]));
    else dim();
    redraw();
    s.hooks.detail(d, { flyTo, select, center, openEntity: s.hooks.openEntity });
  }

  // Lines from the selected planet to what it refers to, only to planets that are shown: one the
  // type filter or a query hides has no place on the map, so its line would end in empty space.
  function drawReferences(i, all) {
    if (s.lines) { s.scene.remove(s.lines); s.lines.geometry.dispose(); s.lines = null; }
    const refs = all.filter((r) => s.base[r.index] > 0 || (solar() && r.index === s.center));
    const hidden = new Set(all.filter((r) => !refs.includes(r)).map((r) => r.index)).size;
    if (hidden && s.hooks.note) s.hooks.note(`${count(hidden, "related entity is", "related entities are")} hidden by the type filter or query; they are listed under References on the right. Types: all shows them.`);
    if (!refs.length) { redraw(); return; }
    const pos = positions();
    const p = new Float32Array(refs.length * 6);
    refs.forEach((r, k) => {
      p.set([pos[3 * i], pos[3 * i + 1], pos[3 * i + 2]], 6 * k);
      p.set([pos[3 * r.index], pos[3 * r.index + 1], pos[3 * r.index + 2]], 6 * k + 3);
    });
    const g = new T.BufferGeometry();
    g.setAttribute("position", new T.BufferAttribute(p, 3));
    s.lines = new T.LineSegments(g, new T.LineBasicMaterial({ color: hex(s.palette.text), transparent: true, opacity: 0.45 }));
    s.lines.frustumCulled = false;
    s.lines.renderOrder = -1;
    s.scene.add(s.lines);
    redraw();
  }

  function flyTo(i, andSelect) {
    if ((atTypes() || atType()) && s.type[i] !== s.drill && !(s.types && !s.types.includes(s.header.types[s.type[i]]))) drillType(s.type[i]);
    if (s.vis[i] < 0.01 && !(solar() && i === s.center)) {
      // Filtered out: show everything again so the planet can be seen.
      Object.assign(s, { types: null, query: null });
      if (s.focusOf && !(s.near && s.near.has(i))) Object.assign(s, { center: -1, near: null, trail: [], aspect: null, parent: null, focusOf: null });
      applyVisibility();
      relayout();
      if (s.hooks.filtersCleared) s.hooks.filtersCleared();
    }
    const pos = positions();
    const x = pos[3 * i], y = pos[3 * i + 1], z = pos[3 * i + 2];
    const sy = solar() ? { radius: Math.max(6, s.R.R1 / 40) } : systemOf(i);
    if (deep()) {
      const dir = new T.Vector3().subVectors(s.camera.position, s.controls.target).normalize();
      const dist = Math.min(Math.max(sy.radius * 1.4, 18), 30);
      s.controls.target.set(x, y, z);
      s.camera.position.set(x + dir.x * dist, y + dir.y * dist, z + dir.z * dist);
    } else {
      s.controls.target.set(x, y, 0);
      s.camera.position.set(x, y, s.camera.position.z);
      const W = s.renderer.domElement.clientWidth, H = s.renderer.domElement.clientHeight;
      s.camera.zoom = Math.min(W, H) / Math.min(2.4 * Math.max(sy.radius, 12), 28);
      s.camera.updateProjectionMatrix();
    }
    s.controls.update();
    redraw();
    if (andSelect) select(i);
  }

  async function find(q) {
    if (!s.header || !q.trim()) return [];
    return api(`/api/v1/graph/galaxy/${encodeURIComponent(s.header.version)}/find?q=${encodeURIComponent(q)}`);
  }

  // ---------------------------------------------------------------- start and stop

  function stop(keep) {
    if (!keep && s.poll) { clearTimeout(s.poll); s.poll = null; }
    drawSolarOff();
    if (s.ro) { s.ro.disconnect(); s.ro = null; }
    if (s.controls) { s.controls.dispose(); s.controls = null; }
    if (s.points) { s.points.geometry.dispose(); s.points.material.dispose(); }
    if (s.lines) { s.lines.geometry.dispose(); s.lines = null; }
    if (s.renderer) { s.renderer.dispose(); s.renderer.forceContextLoss(); s.renderer = null; }
    s.points = null;
    s.overlay = null;
  }

  function drawSolarOff() {
    for (const o of [s.sun, s.orbits, s.gObjects, s.tObjects]) if (o && s.scene) s.scene.remove(o);
    s.sun = s.orbits = s.gObjects = s.tObjects = null;
  }

  function watch() {
    if (s.poll) clearTimeout(s.poll);
    if (!s.header || !s.header.stale) return;
    s.poll = setTimeout(async () => {
      s.poll = null;
      if (!s.renderer) return;
      try {
        const h = await api("/api/v1/graph/galaxy");
        if (h.version !== s.header.version && !h.stale) { await show(s.host, s.mode, s.palette, s.hooks); return; }
      } catch (_) { /* try again */ }
      watch();
    }, 5000);
  }

  async function show(host, mode, palette, hooks) {
    stop();
    const was = s.header && s.header.version;
    Object.assign(s, { host, mode, palette, hooks });
    const t0 = performance.now();
    await load();
    if (was === s.header.version) {
      // Same model: keep the centre, filters and query across a change of view.
      if (mode !== "solar" && mode !== "solar3d" && s.focusOf) Object.assign(s, { center: -1, near: null, trail: [], aspect: null, parent: null, focusOf: null });
      applyVisibility();
      if (hooks.trail) hooks.trail(trail());
    }
    const t1 = performance.now();
    if (!s.n) { host.replaceChildren(); hooks.note("The model is empty."); return s.header; }
    if (was !== s.header.version || !s.drill) applyVisibility();
    build();
    if (atTypes() || atType()) {
      if (hooks.trail) hooks.trail(trail());
      if (atTypes()) drillTypes(); else drillType(s.drill);
      watch();
      return s.header;
    }
    const t2 = performance.now();
    const what = mode === "groups"
      ? "Choose what to group, and by which field."
      : mode === "solar" || mode === "solar3d"
      ? `${num(s.n)} entities in orbit round the organization: the closer, the more confident.`
      : `${num(s.n)} entities in ${num(s.header.systems.length)} solar systems.`;
    hooks.note(
      `${what} Loaded in ${Math.round(t1 - t0)} ms, drawn in ${Math.round(t2 - t1)} ms. ` +
      (s.header.stale ? "This is the layout from before the latest change; the new one is being built and will appear by itself. " : "") +
      (mode === "3d" || mode === "solar3d" ? "Drag to turn, scroll to zoom, right-drag to move." : "Drag to move, scroll to zoom.") +
      " Click a planet for its details; double-click to fly to it; right-click to put it at the centre.",
    );
    watch();
    return s.header;
  }

  return {
    show, stop, find, flyTo, select, center, centerSet, back, reset, setTypes, setQuery, hasFilters, groupBy, drillTypes, drillType, drillAll,
    available: () => !!T,
    get header() { return s.header; },
    get centre() { return s.center; },
  };
})();
