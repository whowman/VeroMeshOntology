/* VeroMesh screens: what the steward screen and the Administration area share. Plain JavaScript,
   no build step. Every value from the API is written with textContent, never as HTML. Sign-in:
   OpenID Connect authorization code with PKCE, in the browser; the access token stays in this
   tab's sessionStorage, so one sign-in serves both screens. */
"use strict";

const $ = (sel) => document.querySelector(sel);
const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined && text !== null) e.textContent = String(text);
  return e;
};
const store = {
  get(k) { try { return sessionStorage.getItem(k); } catch { return null; } },
  set(k, v) { try { sessionStorage.setItem(k, v); } catch { /* private window */ } },
  del(k) { try { sessionStorage.removeItem(k); } catch { /* ignore */ } },
  keep(k, v) { try { localStorage.setItem(k, v); } catch { /* ignore */ } },
  kept(k) { try { return localStorage.getItem(k); } catch { return null; } },
};

const state = { config: null };

// ------------------------------------------------------------------ messages

function say(text, kind) {
  const m = $("#message");
  m.textContent = text;
  m.className = "message " + (kind || "");
  m.hidden = !text;
  if (kind === "ok") setTimeout(() => { if (m.textContent === text) m.hidden = true; }, 5000);
}

// ------------------------------------------------------------------ sign-in (PKCE)

const b64url = (bytes) => btoa(String.fromCharCode(...new Uint8Array(bytes))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const PAGE = document.body.dataset.page || "/steward/"; // this screen's path: its sign-in redirect
const redirectUri = () => location.origin + PAGE;

async function signIn() {
  const c = state.config;
  const verifier = b64url(crypto.getRandomValues(new Uint8Array(48)));
  const challenge = b64url(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier)));
  const st = b64url(crypto.getRandomValues(new Uint8Array(16)));
  store.set("vm.verifier", verifier);
  store.set("vm.state", st);
  const q = new URLSearchParams({
    response_type: "code", client_id: c.clientId, redirect_uri: redirectUri(), scope: c.scope,
    state: st, code_challenge: challenge, code_challenge_method: "S256",
  });
  location.assign(c.authorizationEndpoint + "?" + q.toString());
}

async function finishSignIn(params) {
  if (params.get("state") !== store.get("vm.state")) throw new Error("Sign-in answer does not match this tab; sign in again.");
  const body = new URLSearchParams({
    grant_type: "authorization_code", client_id: state.config.clientId, code: params.get("code"),
    redirect_uri: redirectUri(), code_verifier: store.get("vm.verifier") || "",
  });
  const r = await fetch(state.config.tokenEndpoint, { method: "POST", headers: { "Content-Type": "application/x-www-form-urlencoded" }, body });
  const t = await r.json().catch(() => ({}));
  if (!r.ok || !t.access_token) throw new Error("Sign-in failed: " + (t.error_description || t.error || r.status));
  store.set("vm.token", t.access_token);
  store.set("vm.expires", String(Date.now() + (Number(t.expires_in) || 3600) * 1000 - 60000));
  store.del("vm.verifier");
  store.del("vm.state");
  history.replaceState(null, "", PAGE);
}

function token() {
  const t = store.get("vm.token");
  return t && Number(store.get("vm.expires") || 0) > Date.now() ? t : null;
}

// ------------------------------------------------------------------ API

async function api(path, opts = {}) {
  const headers = Object.assign({}, opts.headers || {});
  if (opts.body !== undefined) headers["Content-Type"] = "application/json";
  const t = token();
  if (t) headers.Authorization = "Bearer " + t;
  const r = await fetch(path, { method: opts.method || "GET", headers, body: opts.body === undefined ? undefined : JSON.stringify(opts.body) });
  if (r.status === 401 && !state.config.disabled) {
    store.del("vm.token");
    await signIn();
    return new Promise(() => {});
  }
  const data = await r.json().catch(() => null);
  if (!r.ok) {
    const d = data && data.detail;
    const e = new Error(typeof d === "string" ? d : (d && d.warning) || `${r.status} ${r.statusText}`);
    e.status = r.status;
    e.detail = d;
    throw e;
  }
  return data;
}

const dev = () => state.config && state.config.disabled;

// ------------------------------------------------------------------ licence banner

async function licenceBanner() {
  const b = $("#licence-banner");
  if (!b) return;
  try {
    const st = await api("/api/v1/licence/status");
    b.textContent = st.message || "";
    b.className = "banner " + (st.stage === "read-only" ? "bad" : "warn");
    b.hidden = !st.message || st.stage === "licensed";
  } catch { b.hidden = true; }
}

const num = (n) => (n === null || n === undefined ? "–" : Number(n).toLocaleString());
const count = (n, one, many) => `${num(n)} ${Number(n) === 1 ? one : many}`;
const when = (iso) => { try { return new Date(iso).toLocaleString(); } catch { return iso; } };

// ------------------------------------------------------------------ help

/* Help for every panel: a ? button at the top right of each panel (and the ? key) opens that
   panel's help page (/help/#<screen>-<tab>) in a drawer beside it. Field descriptions come from
   the model's schema (GET /api/v1/graph/fields) and show on hover wherever a field is named. */
const VMHelp = (() => {
  let doc = null;
  let fields = null;
  let loading = null;
  const screen = () => (document.body.dataset.page || "").replace(/\//g, "");

  async function helpDoc() {
    if (!doc) {
      const r = await fetch("/help/");
      if (!r.ok) throw new Error(`Help did not load (${r.status}).`);
      doc = new DOMParser().parseFromString(await r.text(), "text/html");
    }
    return doc;
  }

  function drawer() {
    let d = $("#help-drawer");
    if (d) return d;
    d = el("aside", "help-drawer");
    d.id = "help-drawer";
    d.setAttribute("aria-label", "Help");
    d.hidden = true;
    const head = el("div", "help-head");
    const link = el("a", "help-page-link", "Open as a page");
    link.target = "_blank";
    link.rel = "noopener";
    const close = el("button", "link", "×");
    close.type = "button";
    close.title = "Close help (Esc)";
    close.setAttribute("aria-label", "Close help");
    close.addEventListener("click", () => { d.hidden = true; });
    head.append(link, close);
    d.append(head, el("div", "help-body"));
    document.body.append(d);
    return d;
  }

  async function open(id) {
    const d = drawer();
    const body = d.querySelector(".help-body");
    d.querySelector(".help-page-link").href = `/help/#${id}`;
    d.hidden = false;
    try {
      const page = (await helpDoc()).getElementById(id) || (await helpDoc()).getElementById("start");
      body.replaceChildren(document.importNode(page, true));
    } catch (e) { body.replaceChildren(el("p", "meta", e.message)); }
  }

  function current() {
    const tab = document.querySelector("section.tab:not([hidden])");
    return tab ? `${screen()}-${tab.id.replace(/^tab-/, "")}` : "start";
  }

  function init() {
    for (const tab of document.querySelectorAll("section.tab")) {
      const id = `${screen()}-${tab.id.replace(/^tab-/, "")}`;
      const b = el("button", "help-btn", "?");
      b.type = "button";
      b.title = "Help for this panel: what it shows and what each control does";
      b.setAttribute("aria-label", "Help for this panel");
      b.addEventListener("click", () => open(id));
      tab.prepend(b);
    }
    document.addEventListener("keydown", (e) => {
      const typing = /^(INPUT|SELECT|TEXTAREA)$/.test((e.target && e.target.tagName) || "") || (e.target && e.target.isContentEditable);
      if (e.key === "Escape" && $("#help-drawer") && !$("#help-drawer").hidden) $("#help-drawer").hidden = true;
      else if (e.key === "?" && !typing && !e.ctrlKey && !e.metaKey) { e.preventDefault(); open(current()); }
    });
  }

  // The model's types and fields with their descriptions, fetched once (need to know applied).
  function load() {
    if (!loading) loading = api("/api/v1/graph/fields").then((f) => { fields = f; return f; }).catch(() => { fields = {}; return fields; });
    return loading;
  }

  const typeHelp = (t) => (fields && fields[t] && fields[t].help) || "";
  function field(t, f) {
    const all = fields && fields[t] ? fields[t].fields : [];
    return all.find((x) => x.field === f || x.label === f) || null;
  }
  const fieldHelp = (t, f) => { const x = field(t, f); return x ? x.help : ""; };
  const fieldLabel = (t, f) => { const x = field(t, f); return x ? x.label : f; };

  return { init, open, load, typeHelp, fieldHelp, fieldLabel, get fields() { return fields; } };
})();

if (document.querySelector("section.tab")) VMHelp.init();
