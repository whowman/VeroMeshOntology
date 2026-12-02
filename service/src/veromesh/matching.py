"""Entity matching, version 1: one system, however each source names it (Phase 2).

The CMDB, the enterprise architecture tool (LeanIX, ServiceNow EA), the ITSM (HaloITSM)
and the catalog each know the organization's systems, under their own IDs and slightly
different names ("Oracle Fusion ERP", "Oracle Fusion Cloud ERP", "ORACLE-FUSION"). Without
matching each becomes its own system, and the flows, owners and findings split between them.
Precedence (domains.py) then decides, field by field, whose value wins for the one system.

Matching applies to **systems** and **system instances**:

- **When a source writes one VeroMesh does not hold** (changesets.py runs every changeset's
  items through ``canonicalize``), it is the same as one already held when:

  1. a decision says so (an alias an administrator or steward recorded, or an earlier match);
  2. else exactly one held system has the same **CMDB ID**;
  3. else exactly one held system has the same **name**, compared normalized (case,
     punctuation, "&"/"and" and words such as "system", "application" or "platform" do not
     count).

  Only systems another source holds count: a source that writes two systems says they are two.
  A pair decided different never matches. The item takes the held system's ID, every
  reference to it in the changeset follows, and at commit the match is recorded as an alias,
  so the next load from that source matches at once. The report lists each match
  (``matched``).

- **Systems that may be the same** but did not match (similar names, ``similarity`` at least
  0.85) are listed for stewards (``GET /api/v1/matching``) and are a finding,
  ``possible-duplicate`` (info). A steward decides (``POST /api/v1/matching/decisions``):

  - **same**: one ID is kept; the other becomes its alias, and every source holding or naming
    it is rewritten through a changeset of its own (so the change is checked, versioned and on
    the record like any other). Attestations of the old ID's facts do not carry over: its
    owners attest the kept system's facts.
  - **different**: the pair is not listed again and never matches.

Decisions are kept in the configuration graph beside the domains.
"""

from __future__ import annotations

import functools
import json
import re
from datetime import UTC, datetime
from difflib import SequenceMatcher
from urllib.parse import quote

from . import changesets
from . import entities as E
from . import provenance as P
from .domains import CONFIG_GRAPH
from .modelcache import cached
from .ontology import literal
from .rdf_store import RDFStore, select

TYPES = ("systems", "system-instances")
SETTING = "https://veromesh.ai/ontology/provenance#match"
SUBJECT = "https://veromesh.ai/configuration/match/"
SIMILAR = 0.85
STOPWORDS = {
    "the",
    "system",
    "systems",
    "application",
    "applications",
    "app",
    "platform",
    "service",
    "services",
    "suite",
    "solution",
    "software",
    "inc",
    "llc",
    "ltd",
    "corp",
}
SHEET_TYPE = {E.TYPES[t].name: t for t in E.TYPES}


def normalize(name: str | None) -> str:
    """'The Oracle Fusion ERP (Prod) System' -> 'oracle fusion erp prod'."""
    text = str(name or "").lower().replace("&", " and ")
    words = re.findall(r"[a-z0-9]+", text)
    return " ".join(w for w in words if w not in STOPWORDS)


def similarity(a: str | None, b: str | None) -> float:
    """0 to 1: how alike two names are, normalized (the higher of their character and word overlap)."""
    na, nb = normalize(a), normalize(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ta, tb = set(na.split()), set(nb.split())
    words = len(ta & tb) / len(ta | tb)
    return round(max(SequenceMatcher(None, na, nb).ratio(), words), 3)


# ---------------------------------------------------------------------------- decisions


def _subject(kind: str, type_: str, *ids: str) -> str:
    return f"{SUBJECT}{type_}/{kind}/" + "/".join(quote(i, safe="") for i in ids)


def decisions(store: RDFStore) -> dict:
    """``aliases``: (type, alias) -> record (``canonical``, ``how``, ``by``, ``at``);
    ``different``: frozensets of (type, id) pairs decided different."""
    return cached(store, "match-decisions", lambda: _decisions(store))


def _decisions(store: RDFStore) -> dict:
    rows = select(store, f"SELECT ?v WHERE {{ GRAPH <{CONFIG_GRAPH}> {{ ?s <{SETTING}> ?v }} }}")
    aliases: dict[tuple[str, str], dict] = {}
    different: set[frozenset] = set()
    for b in rows:
        rec = json.loads(b["v"]["value"])
        if rec.get("kind") == "alias":
            aliases[(rec["type"], rec["alias"])] = rec
        elif rec.get("kind") == "different":
            different.add(frozenset({(rec["type"], rec["a"]), (rec["type"], rec["b"])}))
    return {"aliases": aliases, "different": different}


def _put(store: RDFStore, subject: str, rec: dict) -> None:
    store.update(
        f"""DELETE WHERE {{ GRAPH <{CONFIG_GRAPH}> {{ <{subject}> ?p ?o }} }} ;
            INSERT DATA {{ GRAPH <{CONFIG_GRAPH}> {{
              <{subject}> <{SETTING}> {literal(json.dumps(rec, sort_keys=True))} . }} }}"""
    )


def record_alias(store: RDFStore, type_: str, alias: str, canonical: str, *, how: str, by: str) -> dict:
    rec = {
        "kind": "alias",
        "type": type_,
        "alias": alias,
        "canonical": canonical,
        "how": how,
        "by": by,
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    _put(store, _subject("alias", type_, alias), rec)
    # An alias of an alias: whatever pointed at the old ID now points at the kept one.
    for (t, a), r in decisions(store)["aliases"].items():
        if t == type_ and r["canonical"] == alias and a != alias:
            _put(store, _subject("alias", t, a), {**r, "canonical": canonical})
    return rec


def record_different(store: RDFStore, type_: str, a: str, b: str, *, by: str) -> dict:
    x, y = sorted((a, b))
    rec = {
        "kind": "different",
        "type": type_,
        "a": x,
        "b": y,
        "by": by,
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    _put(store, _subject("different", type_, x, y), rec)
    return rec


# ---------------------------------------------------------------------------- when a source writes


@functools.cache
def _ref_targets(type_: str) -> dict[str, str]:
    """Field key -> the matched type it refers to, for the reference fields of ``type_``."""
    out = {}
    for c in E.TYPES[type_].cols:
        if c.kind != "ref":
            continue
        for target in c.targets:
            t = SHEET_TYPE.get(target)
            if t in TYPES:
                out[E.field_key(c)] = t
    return out


def _held(store: RDFStore) -> dict[tuple[str, str], dict]:
    """(type, id) -> {"name", "cmdbId", "sources"} of the systems and instances held now."""
    out: dict[tuple[str, str], dict] = {}
    for c in P.read_claims(store, types=tuple(TYPES)):
        if c.type not in TYPES or c.category == "ended":
            continue
        h = out.setdefault(c.key, {"name": None, "cmdbId": None, "sources": set()})
        h["sources"].add(c.source)
        h["name"] = h["name"] or c.values.get("name")
        h["cmdbId"] = h["cmdbId"] or c.values.get("cmdbId")
    return out


def canonicalize(store: RDFStore, source: str, items: list) -> tuple[list, list[dict]]:
    """The changeset's items with each system or instance the model already holds under
    another ID given that ID, and every reference following; and the new matches."""
    if not items:
        return items, []
    dec = decisions(store)
    touches = any(i.type in TYPES for i in items)
    if not touches and not dec["aliases"]:
        return items, []
    held = _held(store) if touches else {}
    mapping: dict[tuple[str, str], str] = {k: r["canonical"] for k, r in dec["aliases"].items()}
    matched: list[dict] = []
    for it in items:
        if (
            it.type not in TYPES
            or it.op != "upsert"
            or (it.type, it.id) in held
            or (it.type, it.id) in mapping
        ):
            continue
        others = {k: h for k, h in held.items() if k[0] == it.type and source not in h["sources"]}
        others = {k: h for k, h in others.items() if frozenset({k, (it.type, it.id)}) not in dec["different"]}
        hit, how = None, None
        cmdb = it.entity.get("cmdbId")
        if cmdb:
            found = [k for k, h in others.items() if h["cmdbId"] and str(h["cmdbId"]) == str(cmdb)]
            if len(found) == 1:
                hit, how = found[0], "CMDB ID"
        if hit is None and normalize(it.entity.get("name")):
            n = normalize(it.entity.get("name"))
            found = [k for k, h in others.items() if normalize(h["name"]) == n]
            if len(found) == 1:
                hit, how = found[0], "name"
        if hit is not None:
            mapping[(it.type, it.id)] = hit[1]
            matched.append(
                {
                    "type": it.type,
                    "from": it.id,
                    "to": hit[1],
                    "how": how,
                    "name": it.entity.get("name"),
                    "heldName": held[hit]["name"],
                }
            )
    if not mapping:
        return items, matched
    out: dict[tuple[str, str], changesets.Item] = {}
    for it in items:
        if it.type not in TYPES and not _ref_targets(it.type):
            out[(it.type, it.id)] = it  # nothing here names a system (people, roles...)
            continue
        rid = mapping.get((it.type, it.id), it.id)
        entity = dict(it.entity)
        for f, t in _ref_targets(it.type).items():
            v = entity.get(f)
            if isinstance(v, list):
                entity[f] = sorted({mapping.get((t, x), x) for x in v})
            elif v:
                entity[f] = mapping.get((t, v), v)
        entity["id"] = rid
        new = changesets.Item(it.type, rid, it.op, entity, it.meta)
        prev = out.get((it.type, rid))
        if prev is not None and prev.op == "upsert" and new.op == "upsert":
            # The source wrote both IDs: one entity, the kept ID's own values first.
            first, second = (prev, new) if prev.id == it.id or (it.type, it.id) in mapping else (new, prev)
            merged = {**second.entity, **{k: v for k, v in first.entity.items() if not P.empty(v)}}
            new = changesets.Item(it.type, rid, "upsert", merged, first.meta or second.meta)
        out[(it.type, rid)] = new
    return list(out.values()), matched


def register(store: RDFStore, matched: list[dict], *, by: str) -> None:
    """Keep the matches a committed changeset made, so the next load matches at once
    (one write for them all)."""
    at = datetime.now(UTC).isoformat(timespec="seconds")
    deletes, inserts = [], []
    for m in matched:
        rec = {"kind": "alias", "type": m["type"], "alias": m["from"], "canonical": m["to"], "how": m["how"]}
        subject = _subject("alias", m["type"], m["from"])
        deletes.append(f"DELETE WHERE {{ GRAPH <{CONFIG_GRAPH}> {{ <{subject}> ?p ?o }} }}")
        body = json.dumps({**rec, "by": by, "at": at}, sort_keys=True)
        inserts.append(f"<{subject}> <{SETTING}> {literal(body)} .")
    if inserts:
        store.update(
            " ;\n".join(deletes) + f" ;\nINSERT DATA {{ GRAPH <{CONFIG_GRAPH}> {{ {' '.join(inserts)} }} }}"
        )


# ---------------------------------------------------------------------------- for stewards


def candidates(resolved: dict, dec: dict) -> list[dict]:
    """Pairs of systems (or instances) that may be the same: the same CMDB ID, or names at
    least ``SIMILAR`` alike, not yet decided."""
    out = []
    for type_ in TYPES:
        rows = [
            (rid, r.values, {c.source for c in r.claims}) for (t, rid), r in resolved.items() if t == type_
        ]
        rows.sort(key=lambda x: x[0])
        blocks: dict[str, list] = {}
        for row in rows:
            words = normalize(row[1].get("name")).split()
            for w in set(words[:2]):  # pairs sharing one of their first two words are compared
                blocks.setdefault(w, []).append(row)
            if row[1].get("cmdbId"):
                blocks.setdefault("cmdb:" + str(row[1]["cmdbId"]), []).append(row)
        seen: set[tuple[str, str]] = set()
        for block in blocks.values():
            for i, (a, va, sa) in enumerate(block):
                for b, vb, sb in block[i + 1 :]:
                    pair = (a, b) if a < b else (b, a)
                    if a == b or pair in seen or frozenset({(type_, a), (type_, b)}) in dec["different"]:
                        continue
                    seen.add(pair)
                    reasons = []
                    if va.get("cmdbId") and va.get("cmdbId") == vb.get("cmdbId"):
                        reasons.append(f"the same CMDB ID ({va['cmdbId']})")
                    score = similarity(va.get("name"), vb.get("name"))
                    if score >= SIMILAR:
                        reasons.append(f"similar names ({score:.2f})")
                    if type_ == "system-instances" and va.get("instanceOf") != vb.get("instanceOf"):
                        continue  # instances of different systems are different instances
                    if reasons:
                        x, y = (a, b) if a < b else (b, a)
                        vx, vy = (va, vb) if a < b else (vb, va)
                        sx, sy = (sa, sb) if a < b else (sb, sa)
                        out.append(
                            {
                                "type": type_,
                                "a": {"id": x, "name": vx.get("name"), "sources": sorted(sx)},
                                "b": {"id": y, "name": vy.get("name"), "sources": sorted(sy)},
                                "similarity": score,
                                "reasons": reasons,
                            }
                        )
    out.sort(key=lambda c: (-c["similarity"], c["type"], c["a"]["id"], c["b"]["id"]))
    return out


def overview(store: RDFStore) -> dict:
    dec = decisions(store)
    resolved = P.resolve(P.read_claims(store), P.read_attestations(store))
    return {
        "candidates": candidates(resolved, dec),
        "aliases": sorted(dec["aliases"].values(), key=lambda r: (r["type"], r["alias"])),
        "different": sorted(
            ({"type": t, "a": a, "b": b} for (t, a), (_, b) in (sorted(p) for p in dec["different"])),
            key=lambda r: (r["type"], r["a"], r["b"]),
        ),
    }


def decide(
    store: RDFStore,
    body: dict,
    *,
    by: str,
    base: str,
    ontology_dir: str,
) -> dict:
    """A steward's decision on a pair: ``{"type", "a", "b", "verdict": "same"|"different",
    "keep": a or b}`` (keep defaults to ``a``)."""
    type_, a, b, verdict = body.get("type"), body.get("a"), body.get("b"), body.get("verdict")
    if type_ not in TYPES:
        raise ValueError(f"type must be one of: {', '.join(TYPES)}.")
    if not a or not b or a == b:
        raise ValueError("Name two different IDs, a and b.")
    if verdict not in ("same", "different"):
        raise ValueError("verdict must be 'same' or 'different'.")
    held = _held(store)
    for rid in (a, b):
        if (type_, rid) not in held:
            raise LookupError(f"No {type_} '{rid}' is held.")
    if verdict == "different":
        return {"verdict": "different", "decision": record_different(store, type_, a, b, by=by)}
    keep = body.get("keep") or a
    if keep not in (a, b):
        raise ValueError("keep must be a or b.")
    alias = b if keep == a else a
    rewritten = rekey(store, type_, alias, keep, base=base, ontology_dir=ontology_dir, by=by)
    rec = record_alias(store, type_, alias, keep, how="decided", by=by)
    return {"verdict": "same", "kept": keep, "alias": alias, "decision": rec, **rewritten}


def rekey(
    store: RDFStore, type_: str, alias: str, keep: str, *, base: str, ontology_dir: str, by: str
) -> dict:
    """Every source that holds or names ``alias`` rewritten to ``keep``, one changeset each:
    first those that only name it, then those that hold it."""
    claims = [c for c in P.read_claims(store) if c.category != "ended"]
    atts = P.read_attestations(store)
    holders = {c.source for c in claims if c.key == (type_, alias)}
    naming: dict[str, list] = {}
    for c in claims:
        for f, t in _ref_targets(c.type).items():
            v = c.values.get(f)
            if t == type_ and (v == alias or (isinstance(v, list) and alias in v)):
                naming.setdefault(c.source, []).append(c)
    lost = sum(1 for a in atts if (a.type, a.id) == (type_, alias) and a.verdict == "attested")
    changes = []
    for src in sorted(set(naming) - holders) + sorted(holders):
        items = []
        own = {c.key: c for c in claims if c.source == src}
        for c in naming.get(src, []):
            if c.key == (type_, alias):
                continue
            items.append(_upsert(c, c.values, alias=alias, keep=keep, type_=type_))
        if src in holders:
            old = own[(type_, alias)]
            kept = own.get((type_, keep))
            values = {
                **old.values,
                **({k: v for k, v in kept.values.items() if not P.empty(v)} if kept else {}),
            }
            items.append({"type": type_, "op": "delete", "entity": {"id": alias}})
            items.append(_upsert(old, values, rid=keep, alias=alias, keep=keep, type_=type_))
        cs = changesets.create(
            store,
            source=src,
            mode="merge",
            kind="api",
            description=f"Matched by {by}: {type_} {alias} is {keep}",
        )["id"]
        changesets.add_items(store, cs, items)
        report = changesets.commit(store, cs, base=base, ontology_dir=ontology_dir)
        changes.append(
            {"source": src, "changeset": cs, "items": len(items), "version": report.get("version")}
        )
    return {"rewritten": changes, "attestationsNotCarried": lost}


def _upsert(claim, values: dict, *, alias: str, keep: str, type_: str, rid: str | None = None) -> dict:
    """The claim as an upsert item, with references to ``alias`` now to ``keep``."""
    entity = {**values, "id": rid or claim.id}
    for f, t in _ref_targets(claim.type).items():
        v = entity.get(f)
        if t != type_:
            continue
        if isinstance(v, list):
            entity[f] = sorted({keep if x == alias else x for x in v})
        elif v == alias:
            entity[f] = keep
    item = {"type": claim.type, "op": "upsert", "entity": entity}
    if claim.valid_from:
        item["validFrom"] = claim.valid_from[:10]
    if claim.valid_until:
        item["validUntil"] = claim.valid_until[:10]
    return item
