"""Field-level encryption of personal data (issue #35).

The chosen fields (``encrypted_fields``, default ``people.email,people.employeeId``) are sealed at
the one place an entity's values become triples, and wherever a changeset keeps its items, so the
source graphs, the claims, the effective model, staged changesets and every backup hold only
ciphertext. Someone who can read the database or a backup cannot read them without the key.

**Tokens.** A sealed value is ``vmenc:1:<type.field>:<index>:<ciphertext>``:

- the ciphertext is AES-256-SIV over the value, with the field as associated data. SIV is
  deterministic: the same value in the same field always seals to the same token, so the model
  compares, resolves and detects conflicts on tokens exactly as it did on values, and nothing
  else in VeroMesh needs to know;
- the index is a blind index: an HMAC-SHA256 of the case-folded value under a separate key. Exact
  lookups (a sign-in matched to a person by email) compare the index; nothing searches inside.

**Where plaintext comes back.** Only on the way out: API and MCP responses (JSON and XML) are
unsealed by ``Unseal`` just before they are sent, so callers see exactly what they saw before
and need-to-know still decides who sees the fields at all; notices unseal the address they send
to. the model exports (RDF, graphs) are opened the same way. The triple store itself (Fuseki,
queried directly) and backups stay sealed.

**Keys (envelope).** One 96-byte data key (64 for SIV, 32 for the index) is made when encryption
is first switched on, wrapped by a key-encryption key and kept, wrapped, in the store's
``urn:veromesh:field-keys`` graph, so backups carry it and a restore needs only the wrapping key.
The wrapper is pluggable:

- ``local``: AES-256-GCM under ``VEROMESH_FIELD_KEK`` (base64, 32 bytes; a Kubernetes secret);
  ``VEROMESH_FIELD_KEK_PREVIOUS`` unwraps after a rotation;
- ``openbao``: OpenBao (or Vault) Transit, ``encrypt``/``decrypt`` with the named key;
- ``azure-keyvault``: Azure Key Vault ``wrapkey``/``unwrapkey`` (RSA-OAEP-256), signed in with
  the pod's workload identity.

Rotation re-wraps the data key under the wrapper's current key (``rewrap``); the data itself is
never re-encrypted, so tokens stay equal and history stays comparable.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM, AESSIV

log = logging.getLogger(__name__)

PREFIX = "vmenc:1:"
TOKEN = re.compile(r"vmenc:1:([A-Za-z0-9_.-]+):([A-Za-z0-9_-]+):([A-Za-z0-9_-]+)")
TOKEN_B = re.compile(rb"vmenc:1:([A-Za-z0-9_.-]+):([A-Za-z0-9_-]+):([A-Za-z0-9_-]+)")
KEYS_GRAPH = "urn:veromesh:field-keys"
VMK = "urn:veromesh:field-keys#"
DEFAULT_FIELDS = "people.email,people.employeeId"
PROVIDERS = ("off", "local", "openbao", "azure-keyvault")


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class KeyError_(RuntimeError):
    """The field key cannot be had: encryption is on but the wrapper refuses or is missing."""


# ------------------------------------------------------------------------------- wrappers


class LocalWrapper:
    """AES-256-GCM under a key from the environment (a Kubernetes secret)."""

    name = "local"

    def __init__(self, kek: str | None, previous: str | None = None):
        if not kek:
            raise KeyError_("field_encryption=local needs VEROMESH_FIELD_KEK (32 bytes, base64)")
        self.keys = [self._key(kek)] + ([self._key(previous)] if previous else [])

    @staticmethod
    def _key(text: str) -> bytes:
        try:
            k = base64.b64decode(text.strip())
        except ValueError as exc:
            raise KeyError_("VEROMESH_FIELD_KEK is not base64") from exc
        if len(k) != 32:
            raise KeyError_("VEROMESH_FIELD_KEK must be 32 bytes (base64 of 32 random bytes)")
        return k

    def key_id(self) -> str:
        return "local:" + hashlib.sha256(self.keys[0]).hexdigest()[:12]

    def wrap(self, dek: bytes) -> str:
        nonce = secrets.token_bytes(12)
        return _b64(nonce + AESGCM(self.keys[0]).encrypt(nonce, dek, b"veromesh-field-key"))

    def unwrap(self, wrapped: str) -> bytes:
        raw = _unb64(wrapped)
        for k in self.keys:
            try:
                return AESGCM(k).decrypt(raw[:12], raw[12:], b"veromesh-field-key")
            except Exception:  # noqa: BLE001 — try the previous key
                continue
        raise KeyError_("the field key does not unwrap with VEROMESH_FIELD_KEK (or the previous key)")


class OpenBaoWrapper:
    """OpenBao or Vault Transit: the key never leaves OpenBao; it encrypts and decrypts ours."""

    name = "openbao"

    def __init__(
        self, url: str, key: str, token: str | None, token_file: str | None, mount: str = "transit", http=None
    ):
        if not (url and key):
            raise KeyError_("field_encryption=openbao needs field_openbao_url and field_openbao_key")
        self.url, self.key, self.mount = url.rstrip("/"), key, mount
        self._token, self._token_file = token, token_file
        self._http = http

    def _client(self):
        if self._http is None:
            import httpx

            self._http = httpx.Client(timeout=15)
        return self._http

    def _headers(self) -> dict:
        token = self._token or (Path(self._token_file).read_text().strip() if self._token_file else "")
        if not token:
            raise KeyError_(
                "field_encryption=openbao needs a token (VEROMESH_FIELD_OPENBAO_TOKEN or its file)"
            )
        return {"X-Vault-Token": token}

    def _post(self, op: str, body: dict) -> dict:
        r = self._client().post(
            f"{self.url}/v1/{self.mount}/{op}/{self.key}", json=body, headers=self._headers()
        )
        if r.status_code >= 300:
            raise KeyError_(f"OpenBao {op} refused ({r.status_code}): {r.text[:200]}")
        return r.json()["data"]

    def key_id(self) -> str:
        return f"openbao:{self.mount}/{self.key}"

    def wrap(self, dek: bytes) -> str:
        return self._post("encrypt", {"plaintext": base64.b64encode(dek).decode()})["ciphertext"]

    def unwrap(self, wrapped: str) -> bytes:
        return base64.b64decode(self._post("decrypt", {"ciphertext": wrapped})["plaintext"])

    def rewrap(self, wrapped: str) -> str:
        """To the Transit key's latest version, without the data key leaving OpenBao."""
        return self._post("rewrap", {"ciphertext": wrapped})["ciphertext"]


class AzureKeyVaultWrapper:
    """Azure Key Vault wrapkey/unwrapkey with an RSA key, signed in with workload identity."""

    name = "azure-keyvault"

    def __init__(self, key_id: str, http=None, env=None):
        if not key_id:
            raise KeyError_("field_encryption=azure-keyvault needs field_keyvault_key (the key's URL)")
        self.kid = key_id.rstrip("/")
        self.env = os.environ if env is None else env
        self._http = http
        self._token: tuple[str, float] | None = None

    def _client(self):
        if self._http is None:
            import httpx

            self._http = httpx.Client(timeout=15)
        return self._http

    def _bearer(self) -> str:
        import time

        if self._token and self._token[1] > time.time() + 60:
            return self._token[0]
        e = self.env
        missing = [
            k for k in ("AZURE_TENANT_ID", "AZURE_CLIENT_ID", "AZURE_FEDERATED_TOKEN_FILE") if not e.get(k)
        ]
        if missing:
            raise KeyError_(f"Azure Key Vault needs workload identity ({', '.join(missing)} not set)")
        r = self._client().post(
            f"{e.get('AZURE_AUTHORITY_HOST', 'https://login.microsoftonline.com/').rstrip('/')}/{e['AZURE_TENANT_ID']}/oauth2/v2.0/token",
            data={
                "grant_type": "client_credentials",
                "client_id": e["AZURE_CLIENT_ID"],
                "scope": "https://vault.azure.net/.default",
                "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
                "client_assertion": Path(e["AZURE_FEDERATED_TOKEN_FILE"]).read_text().strip(),
            },
        )
        if r.status_code >= 300:
            raise KeyError_(f"Azure sign-in for Key Vault refused ({r.status_code})")
        body = r.json()
        self._token = (body["access_token"], time.time() + float(body.get("expires_in", 300)))
        return self._token[0]

    def _post(self, url: str, value: bytes) -> dict:
        r = self._client().post(
            f"{url}?api-version=7.4",
            json={"alg": "RSA-OAEP-256", "value": _b64(value)},
            headers={"Authorization": f"Bearer {self._bearer()}"},
        )
        if r.status_code >= 300:
            raise KeyError_(f"Key Vault refused ({r.status_code}): {r.text[:200]}")
        return r.json()

    def key_id(self) -> str:
        return "azure-keyvault:" + self.kid

    def wrap(self, dek: bytes) -> str:
        got = self._post(f"{self.kid}/wrapkey", dek)
        return json.dumps({"kid": got["kid"], "value": got["value"]})  # the version that wrapped it

    def unwrap(self, wrapped: str) -> bytes:
        w = json.loads(wrapped)
        return _unb64(self._post(f"{w['kid']}/unwrapkey", _unb64(w["value"]))["value"])


def wrapper_from(settings, http=None):
    p = (getattr(settings, "field_encryption", "off") or "off").lower()
    if p == "off":
        return None
    if p == "local":
        return LocalWrapper(
            os.environ.get("VEROMESH_FIELD_KEK"), os.environ.get("VEROMESH_FIELD_KEK_PREVIOUS")
        )
    if p == "openbao":
        return OpenBaoWrapper(
            settings.field_openbao_url,
            settings.field_openbao_key,
            os.environ.get("VEROMESH_FIELD_OPENBAO_TOKEN"),
            settings.field_openbao_token_file,
            settings.field_openbao_mount,
            http=http,
        )
    if p == "azure-keyvault":
        return AzureKeyVaultWrapper(settings.field_keyvault_key, http=http)
    raise KeyError_(f"field_encryption must be one of {', '.join(PROVIDERS)}, not {p!r}")


# ------------------------------------------------------------------------------- the cipher


class Cipher:
    """Seals and unseals the chosen fields with one data key."""

    def __init__(self, dek: bytes, fields: Iterable[str]):
        if len(dek) != 96:
            raise KeyError_("the field data key must be 96 bytes")
        self._siv = AESSIV(dek[:64])
        self._ix = dek[64:]
        self.fields: dict[str, frozenset[str]] = {}
        for f in fields:
            t, _, k = f.strip().partition(".")
            if t and k:
                self.fields.setdefault(t, set()).add(k)  # type: ignore[arg-type]
        self.fields = {t: frozenset(ks) for t, ks in self.fields.items()}
        # Opened values, by token: equal values seal equally, so a listing read again opens from
        # here (bounded; process memory only, never stored).
        self._opened: dict[str, str] = {}

    def index(self, field: str, value: str) -> str:
        return _b64(
            hmac.new(self._ix, f"{field}\0{value.strip().casefold()}".encode(), hashlib.sha256).digest()[:16]
        )

    def seal(self, field: str, value: str) -> str:
        if value.startswith(PREFIX):
            return value
        ct = self._siv.encrypt(value.encode(), [field.encode()])
        return f"{PREFIX}{field}:{self.index(field, value)}:{_b64(ct)}"

    OPENED_MAX = 250_000

    def open(self, token: str) -> str:
        hit = self._opened.get(token)
        if hit is not None:
            return hit
        m = TOKEN.fullmatch(token)
        if not m:
            return token
        text = self._siv.decrypt(_unb64(m.group(3)), [m.group(1).encode()]).decode()
        if len(self._opened) >= self.OPENED_MAX:
            self._opened.clear()
        self._opened[token] = text
        return text

    def seal_entity(self, type_: str, entity: dict) -> dict:
        keys = self.fields.get(type_)
        if not keys or not any(k in entity for k in keys):
            return entity
        out = dict(entity)
        for k in keys & entity.keys():
            v = out[k]
            f = f"{type_}.{k}"
            if isinstance(v, str) and v:
                out[k] = self.seal(f, v)
            elif isinstance(v, list):
                out[k] = [self.seal(f, x) if isinstance(x, str) and x else x for x in v]
        return out

    def unseal_text(self, text: str) -> str:
        return TOKEN.sub(lambda m: self._open_or_keep(m.group(0)), text)

    def _open_or_keep(self, token: str) -> str:
        try:
            return self.open(token)
        except Exception:  # noqa: BLE001 — a token from another key stays sealed
            return token


# ------------------------------------------------------------------------------- the install's state

_cipher: Cipher | None = None


def cipher() -> Cipher | None:
    return _cipher


def use(c: Cipher | None) -> None:
    global _cipher
    _cipher = c
    _JSON_OPENED.clear()


def fields_of(settings) -> list[str]:
    raw = getattr(settings, "encrypted_fields", None) or DEFAULT_FIELDS
    return [f.strip() for f in raw.split(",") if f.strip()]


def check_fields(fields: list[str]) -> list[str]:
    """Problems with the chosen fields: each must be a text (not reference) field of a known type."""
    from . import entities as E

    out = []
    for f in fields:
        t, _, k = f.partition(".")
        cols = E.FIELDS.get(t)
        if cols is None:
            out.append(f"{f}: no type '{t}'")
        elif k not in cols:
            out.append(f"{f}: '{t}' has no field '{k}'")
        elif cols[k].kind != "text" or cols[k].prop is None or cols[k].inverse:
            out.append(f"{f}: only text fields can be encrypted (not IDs, references, numbers or dates)")
    return out


def _stored(store) -> dict | None:
    rows = store.query(
        f"""SELECT ?w ?k ?at WHERE {{ GRAPH <{KEYS_GRAPH}> {{
              <{VMK}current> <{VMK}wrapped> ?w ; <{VMK}wrappedBy> ?k ; <{VMK}at> ?at }} }}"""
    )["results"]["bindings"]
    return {k: rows[0][k]["value"] for k in ("w", "k", "at")} if rows else None


def _put(store, wrapped: str, key_id: str) -> None:
    from rdflib import Graph, Literal, URIRef

    g = Graph()
    s = URIRef(VMK + "current")
    g.add((s, URIRef(VMK + "wrapped"), Literal(wrapped)))
    g.add((s, URIRef(VMK + "wrappedBy"), Literal(key_id)))
    g.add((s, URIRef(VMK + "at"), Literal(datetime.now(UTC).isoformat(timespec="seconds"))))
    store.load_turtle(g.serialize(format="nt"), KEYS_GRAPH, replace=True)


def has_sealed(store) -> bool:
    """Whether the store already holds sealed values (so a missing key must not be remade)."""
    return bool(
        store.query(
            f'ASK {{ GRAPH ?g {{ ?s ?p ?o FILTER(isLiteral(?o) && STRSTARTS(STR(?o), "{PREFIX}")) }} }}'
        ).get("boolean")
    )


def start(store, settings, wrapper=None) -> Cipher | None:
    """At start-up: unwrap the install's data key (making it the first time) and use it."""
    w = wrapper if wrapper is not None else wrapper_from(settings)
    if w is None:
        use(None)
        return None
    fields = fields_of(settings)
    if problems := check_fields(fields):
        raise KeyError_("encrypted_fields: " + "; ".join(problems))
    got = _stored(store)
    if got is None:
        if has_sealed(store):
            raise KeyError_(
                f"the store holds encrypted fields but no field key (graph {KEYS_GRAPH}): restore it"
            )
        dek = secrets.token_bytes(96)
        _put(store, w.wrap(dek), w.key_id())
        log.info("field encryption: made the data key, wrapped by %s", w.key_id())
    else:
        dek = w.unwrap(got["w"])
    c = Cipher(dek, fields)
    use(c)
    return c


def status(store, settings) -> dict:
    got = _stored(store)
    return {
        "provider": (getattr(settings, "field_encryption", "off") or "off").lower(),
        "fields": fields_of(settings),
        "on": _cipher is not None,
        "wrappedBy": got["k"] if got else None,
        "wrappedAt": got["at"] if got else None,
    }


def rewrap(store, settings, wrapper=None) -> dict:
    """Rotation: wrap the same data key under the wrapper's current key (after rotating the key
    in OpenBao or Key Vault, or moving VEROMESH_FIELD_KEK to _PREVIOUS and setting a new one)."""
    w = wrapper if wrapper is not None else wrapper_from(settings)
    got = _stored(store)
    if w is None or got is None:
        raise KeyError_("field encryption is not on")
    new = w.rewrap(got["w"]) if hasattr(w, "rewrap") else w.wrap(w.unwrap(got["w"]))
    _put(store, new, w.key_id())
    return status(store, settings)


# ------------------------------------------------------------------------------- sealing what is stored


def seal_existing(store) -> dict:
    """Seal the chosen fields wherever the store still holds them in the clear: the source graphs
    and the effective model (as literals of the field's property), claims and staged changeset
    items (inside their JSON). Run once after switching encryption on, or after adding a field.
    The decision log's existing entries are left as they are."""
    from rdflib import Graph, Literal, URIRef

    from . import entities as E

    c = _cipher
    if c is None:
        raise KeyError_("field encryption is not on")
    sealed = {"triples": 0, "claims": 0, "items": 0}
    for t, keys in c.fields.items():
        for k in sorted(keys):
            col = E.FIELDS[t][k]
            rows = store.query(
                f"""SELECT ?g ?s ?o WHERE {{ GRAPH ?g {{ ?s <{col.prop}> ?o
                      FILTER(isLiteral(?o) && !STRSTARTS(STR(?o), "{PREFIX}")) }} }}"""
            )["results"]["bindings"]
            by_graph: dict[str, list] = {}
            for b in rows:
                by_graph.setdefault(b["g"]["value"], []).append((b["s"]["value"], b["o"]))
            for g_iri, triples in by_graph.items():
                for i in range(0, len(triples), 200):
                    part = triples[i : i + 200]
                    dels = Graph()
                    adds = Graph()
                    for s, o in part:
                        old = Literal(o["value"], lang=o.get("xml:lang"), datatype=o.get("datatype"))
                        dels.add((URIRef(s), URIRef(str(col.prop)), old))
                        adds.add((URIRef(s), URIRef(str(col.prop)), Literal(c.seal(f"{t}.{k}", o["value"]))))
                    store.update(
                        f"DELETE DATA {{ GRAPH <{g_iri}> {{ {dels.serialize(format='nt')} }} }};"
                        f"INSERT DATA {{ GRAPH <{g_iri}> {{ {adds.serialize(format='nt')} }} }}"
                    )
                    sealed["triples"] += len(part)
    # JSON kept in literals: claims' values and held proposals, staged items' payloads.
    from .changesets import VM
    from .provenance import VMP

    for pred, what in ((VMP.values, "claims"), (VMP.held, "claims"), (VM.payload, "items")):
        rows = store.query(
            f"""SELECT ?g ?s ?o ?t WHERE {{ GRAPH ?g {{ ?s <{pred}> ?o
                  OPTIONAL {{ ?s <{VMP.entityType}> ?t1 }} OPTIONAL {{ ?s <{VM.itemType}> ?t2 }}
                  BIND(COALESCE(?t1, ?t2) AS ?t) }} }}"""
        )["results"]["bindings"]
        for b in rows:
            t = (b.get("t") or {}).get("value")
            if t not in c.fields:
                continue
            raw = b["o"]["value"]
            try:
                obj = json.loads(raw)
            except ValueError:
                continue
            new = _seal_json(c, t, obj)
            if new == obj:
                continue
            g_iri, s = b["g"]["value"], b["s"]["value"]
            store.update(
                f"DELETE DATA {{ GRAPH <{g_iri}> {{ <{s}> <{pred}> {Literal(raw).n3()} }} }};"
                f"INSERT DATA {{ GRAPH <{g_iri}> {{ <{s}> <{pred}> "
                f"{Literal(json.dumps(new, sort_keys=pred != VM.payload, default=str)).n3()} }} }}"
            )
            sealed[what] += 1
    # The recent-change feed other replicas follow still carries the old triples: clear it (a
    # replica that finds no record reads the model again).
    from .modelcache import FOLLOW_GRAPH

    store.update(f"DROP SILENT GRAPH <{FOLLOW_GRAPH}>")
    return sealed


def main(argv: list[str] | None = None) -> int:
    """``python -m veromesh.fieldcrypt seal-existing | status``, inside the service's pod, with
    its settings: what ``POST /api/v1/admin/field-encryption/seal-existing`` does, for a deploy
    step or an operator. Safe to run again: only values still in the clear are touched."""
    import sys

    from .api import build_service
    from .config import get_settings
    from .provenance import rebuild

    args = sys.argv[1:] if argv is None else argv
    if args[:1] not in (["seal-existing"], ["status"]):
        print("usage: python -m veromesh.fieldcrypt seal-existing | status", file=sys.stderr)
        return 2
    settings = get_settings()
    svc = build_service(settings)
    start(svc.store, settings)
    if args[0] == "status":
        print(json.dumps(status(svc.store, settings)))
        return 0
    if _cipher is None:
        print("field encryption is off: nothing to seal")
        return 0
    out = seal_existing(svc.store)
    if out["triples"] or out["claims"] or out["items"]:
        rebuild(svc.store, settings.instance_base)
    print(json.dumps({"sealed": out}))
    return 0


def _seal_json(c: Cipher, t: str, obj):
    """Claims' values are the entity; held proposals nest it; staged items carry it."""
    if not isinstance(obj, dict):
        return obj
    out = c.seal_entity(t, obj)
    for k, v in obj.items():
        if isinstance(v, dict) and k not in c.fields.get(t, ()):
            out = {**out, k: _seal_json(c, t, v)}
    return out


# ------------------------------------------------------------------------------- unsealing on the way out

UNSEAL_TYPES = (b"json", b"xml", b"text/csv", b"text/turtle", b"n-triples", b"n-quads")


def _xml_escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


_JSON_OPENED: dict[bytes, bytes] = {}  # token -> its value escaped for JSON (process memory only)


def unseal_bytes(body: bytes, content_type: bytes) -> bytes:
    c = _cipher
    if c is None or PREFIX.encode() not in body:
        return body
    if b"json" in content_type:  # the common case: opened and escaped once per value
        cache = _JSON_OPENED
        if len(cache) >= Cipher.OPENED_MAX:
            cache.clear()

        def fast(m: re.Match) -> bytes:
            tok = m.group(0)
            hit = cache.get(tok)
            if hit is None:
                try:
                    hit = json.dumps(c.open(tok.decode()))[1:-1].encode()
                except Exception:  # noqa: BLE001 — a token from another key stays sealed
                    hit = tok
                cache[tok] = hit
            return hit

        return TOKEN_B.sub(fast, body)
    if (
        b"json" in content_type
        or b"turtle" in content_type
        or b"n-triples" in content_type
        or b"n-quads" in content_type
    ):
        esc = lambda s: json.dumps(s)[1:-1]  # noqa: E731
    elif b"xml" in content_type:
        esc = _xml_escape
    else:  # CSV: a value that would need quoting stays sealed
        esc = lambda s: s if not re.search(r'[,"\r\n]', s) else None  # noqa: E731

    def one(m: re.Match) -> bytes:
        token = m.group(0).decode()
        try:
            text = c.open(token)
        except Exception:  # noqa: BLE001
            return m.group(0)
        out = esc(text)
        return m.group(0) if out is None else out.encode()

    return TOKEN_B.sub(one, body)


class Unseal:
    """ASGI middleware: responses leave with their sealed values opened, exactly as before
    encryption. Need to know has already removed what the caller may not see."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or _cipher is None:
            return await self.app(scope, receive, send)
        start: dict | None = None
        chunks: list[bytes] = []

        async def wrapped(message):
            nonlocal start
            if message["type"] == "http.response.start":
                ctype = dict(message.get("headers") or []).get(b"content-type", b"")
                if any(t in ctype for t in UNSEAL_TYPES):
                    start = message
                    return None
                return await send(message)
            if message["type"] == "http.response.body" and start is not None:
                chunks.append(message.get("body", b""))
                if message.get("more_body"):
                    return None
                ctype = dict(start.get("headers") or []).get(b"content-type", b"")
                body = unseal_bytes(b"".join(chunks), ctype)
                headers = [(k, v) for k, v in start.get("headers") or [] if k != b"content-length"]
                headers.append((b"content-length", str(len(body)).encode()))
                await send({**start, "headers": headers})
                return await send({"type": "http.response.body", "body": body})
            return await send(message)

        return await self.app(scope, receive, wrapped)


def open_value(v):
    """A stored value (or list of them) opened, for the few places that act on it (a notice's
    address)."""
    c = _cipher
    if c is None:
        return v
    if isinstance(v, str):
        return c._open_or_keep(v) if v.startswith(PREFIX) else v
    if isinstance(v, list):
        return [open_value(x) for x in v]
    return v


def index_key(type_: str, field: str, value) -> str | None:
    """The blind index to look ``value`` up by, when the field is sealed; else None."""
    c = _cipher
    if c is None or field not in c.fields.get(type_, ()) or not isinstance(value, str):
        return None
    if value.startswith(PREFIX):
        m = TOKEN.fullmatch(value)
        return m.group(2) if m else None
    return c.index(f"{type_}.{field}", value)


if __name__ == "__main__":
    raise SystemExit(main())
