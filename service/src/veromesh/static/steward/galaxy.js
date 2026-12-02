/* VeroMesh steward screen: the galaxy (the Model map's default view). Every entity of the model is
   a planet, its colour its type and its size its importance, gathered in solar systems around the
   most important entities. The server lays it out (GET /api/v1/graph/galaxy) for a flat map (2D,
   the default) and for a galaxy to fly around (3D); this file only draws it, with three.js on the
   graphics card. Each planet is one point: a small shader paints a banded gas giant on it, a halo
   in its attestation colour, a moon when findings name it, and a ring when it is a system's star.
   Names are fetched only for the systems zoomed into; one entity's references when it is clicked. */

const VMGalaxy = (() => {
  const G = window.VMGraph;
  const T = G && G.THREE;
  const SPRITE = 1.7; // a point's square is this many planet radii across (room for halo, ring, moon)
  const s = {
    host: null, hooks: null, palette: null, header: null, mode: "2d", renderer: null, scene: null,
    camera: null, controls: null, points: null, lines: null, stars: null, overlay: null, tip: null,
    n: 0, pos2: null, pos3: null, size: null, type: null, status: null, finds: null, star: null,
    names: new Map(), loading: new Set(), selected: -1, frame: 0, poll: null, ro: null, rules: null,
  };

  // ---------------------------------------------------------------- shaders

  const VERT = `
    attribute float aSize; attribute float aType; attribute float aStatus; attribute float aFind;
    attribute float aStar; attribute float aSeed;
    uniform float uScale; uniform float uOrtho; uniform float uSel; uniform vec3 uColors[16];
    uniform vec3 uStatus[5];
    varying vec3 vColor; varying vec3 vHalo; varying float vHasHalo; varying float vRing;
    varying float vFind; varying float vSeed; varying float vPx; varying float vSel;
    void main() {
      vec4 mv = modelViewMatrix * vec4(position, 1.0);
      gl_Position = projectionMatrix * mv;
      float sel = abs(float(gl_VertexID) - uSel) < 0.5 ? 1.0 : 0.0;
      float r = aSize * (1.0 + 0.6 * sel);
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
    varying float vFind; varying float vSeed; varying float vPx; varying float vSel;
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
    const bytes = new Uint8Array(buf, 10 * n, 5 * n);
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
    for (let i = 0; i < n; i++) {
      const imp = bytes[i] / 255;
      star[i] = bytes[4 * n + i];
      size[i] = (0.3 + 0.7 * Math.sqrt(imp)) * (star[i] ? 1.5 : 1);
      type[i] = bytes[n + i];
      status[i] = bytes[2 * n + i];
      finds[i] = bytes[3 * n + i] > 0 ? 1 : 0;
      seed[i] = ((i * 2654435761) % 4294967296) / 4294967296;
    }
    Object.assign(s, { header: h, n, pos2, pos3, size, seed, type, status, finds, star, names: new Map(), selected: -1 });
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
    return got ? got[i - sy.start] : null;
  }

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
    g.setAttribute("position", new T.BufferAttribute(s.mode === "3d" ? s.pos3 : s.pos2, 3));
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
        uScale: { value: 1 }, uOrtho: { value: s.mode === "3d" ? 0 : 1 }, uSel: { value: -1 },
        uColors: { value: c.types }, uStatus: { value: c.st },
        uMoon: { value: hex(s.palette.text) }, uSelColor: { value: hex(s.palette.text) },
      },
    });
    s.points = new T.Points(g, mat);
    s.points.frustumCulled = false;
    s.scene.add(s.points);

    const extent = galaxyExtent();
    if (s.mode === "3d") {
      s.camera = new T.PerspectiveCamera(50, w / h, extent / 5000, extent * 20);
      s.camera.position.set(0, -extent * 1.7, extent * 1.5);
      s.camera.up.set(0, 0, 1);
      s.controls = new G.OrbitControls(s.camera, s.renderer.domElement);
      s.controls.zoomToCursor = true;
      s.scene.add(starfield(extent));
    } else {
      s.camera = new T.OrthographicCamera(-w / 2, w / 2, h / 2, -h / 2, -extent * 4, extent * 4);
      s.camera.position.set(0, 0, extent * 2);
      s.camera.zoom = Math.min(w, h) / (2.1 * extent);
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
    el_.addEventListener("click", (ev) => { const i = pick(ev); if (i >= 0) select(i); });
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

  function galaxyExtent() {
    let e = 10;
    for (const sy of s.header.systems) e = Math.max(e, Math.hypot(sy.x, sy.y) + sy.radius);
    return e;
  }

  function resize() {
    if (!s.renderer) return;
    const w = s.host.clientWidth, h = s.host.clientHeight;
    if (!w || !h) return;
    s.renderer.setSize(w, h);
    if (s.mode === "3d") s.camera.aspect = w / h;
    else Object.assign(s.camera, { left: -w / 2, right: w / 2, top: h / 2, bottom: -h / 2 });
    s.camera.updateProjectionMatrix();
    redraw();
  }

  function scale() {
    const h = s.renderer.domElement.height;
    if (s.mode === "3d") return h / (2 * Math.tan((s.camera.fov * Math.PI) / 360));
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
    const ortho = s.mode !== "3d";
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
    const pos = s.mode === "3d" ? s.pos3 : s.pos2;
    let best = -1, bestD = Infinity;
    for (let i = 0; i < s.n; i++) {
      const q = P(pos[3 * i], pos[3 * i + 1], pos[3 * i + 2], s.size[i]);
      if (!q) continue;
      const dx = q[0] - mx, dy = q[1] - my;
      const reach = Math.max(q[2], 5);
      const d2 = dx * dx + dy * dy;
      if (d2 > reach * reach) continue;
      const d = s.mode === "3d" ? q[3] : d2;
      if (d < bestD) { bestD = d; best = i; }
    }
    return best;
  }

  async function hover(ev) {
    const i = pick(ev);
    if (i < 0) { s.tip.hidden = true; return; }
    const sy = systemOf(i);
    let name = nameOf(i);
    if (name == null && sy.count <= 50000) { names(sy.start, sy.count); name = "…"; }
    const rect = s.renderer.domElement.getBoundingClientRect();
    s.tip.textContent = `${name || "…"} · ${typeLabel(s.header.types[s.type[i]])}`;
    s.tip.style.left = `${ev.clientX - rect.left + 14}px`;
    s.tip.style.top = `${ev.clientY - rect.top + 10}px`;
    s.tip.hidden = false;
  }

  function typeLabel(t) {
    return (s.hooks.typeLabels && s.hooks.typeLabels[t]) || t;
  }

  // Names on the map: each system's, then each planet's once it is big enough to read.
  function labels() {
    if (!s.overlay || !s.header) return;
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
    const pos = s.mode === "3d" ? s.pos3 : s.pos2;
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

  // ---------------------------------------------------------------- selection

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
    s.hooks.detail(d, { flyTo, select, openEntity: s.hooks.openEntity });
  }

  function drawReferences(i, refs) {
    if (s.lines) { s.scene.remove(s.lines); s.lines.geometry.dispose(); s.lines = null; }
    if (!refs.length) { redraw(); return; }
    const pos = s.mode === "3d" ? s.pos3 : s.pos2;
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
    const pos = s.mode === "3d" ? s.pos3 : s.pos2;
    const x = pos[3 * i], y = pos[3 * i + 1], z = pos[3 * i + 2];
    const sy = systemOf(i);
    if (s.mode === "3d") {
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

  function stop() {
    if (s.poll) { clearTimeout(s.poll); s.poll = null; }
    if (s.ro) { s.ro.disconnect(); s.ro = null; }
    if (s.controls) { s.controls.dispose(); s.controls = null; }
    if (s.points) { s.points.geometry.dispose(); s.points.material.dispose(); }
    if (s.lines) { s.lines.geometry.dispose(); s.lines = null; }
    if (s.renderer) { s.renderer.dispose(); s.renderer.forceContextLoss(); s.renderer = null; }
    s.points = null;
    s.overlay = null;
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
    Object.assign(s, { host, mode, palette, hooks });
    const t0 = performance.now();
    await load();
    const t1 = performance.now();
    if (!s.n) { host.replaceChildren(); hooks.note("The model is empty."); return s.header; }
    build();
    const t2 = performance.now();
    hooks.note(
      `${num(s.n)} entities in ${num(s.header.systems.length)} solar systems; loaded in ${Math.round(t1 - t0)} ms, drawn in ${Math.round(t2 - t1)} ms. ` +
      (s.header.stale ? "This is the layout from before the latest change; the new one is being built and will appear by itself. " : "") +
      (mode === "3d" ? "Drag to turn, scroll to zoom, right-drag to move." : "Drag to move, scroll to zoom.") +
      " Click a planet for its details and references; double-click to fly to it.",
    );
    watch();
    return s.header;
  }

  return { show, stop, find, flyTo, select, available: () => !!T, get header() { return s.header; } };
})();
