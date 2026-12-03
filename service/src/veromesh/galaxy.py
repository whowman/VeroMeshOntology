"""The galaxy: every entity of the model drawn at once, as planets (the Model map's default view).

Each entity is a planet: its colour is its type (the palette, Administration > Model map), its
size its *importance*. Entities gather into solar systems around the most important ones: each
system's star is one of the model's most important entities, and every other entity orbits the
star it is fewest references away from, nearer the star the closer it is. Entities with no path
to any star share an outer system of their own.

**Importance** is set per entity type (Administration > Model map, ``graph-importance``):

- ``dependents`` (the default): how many references point at the entity: the people who
  report to someone, the capabilities a system supports, the KPIs an objective is measured by...
- ``inbound``: references of one kind only, e.g. people whose ``reportsTo`` names the person
  (span of control).
- ``value``: one of the entity's own fields: a number, or a choice ranked in its order
  (a system's criticality: low, medium, high, critical).

``weight`` mixes a rule with dependents: 0 is dependents alone, 1 the rule alone. Counts are
compared on a log scale, so one hub does not shrink everything else to a dot.

**Layout** is worked out on the server, once per model version and per view (what a caller may
see, the importance settings), and kept: a browser reads positions, it does not lay out a million
entities itself. Positions are given for a flat map (2D, the default) and for a galaxy to fly
around (3D). After an edit the previous layout is served, marked ``stale``, while the new one is
built in the background, so the map never waits on a rebuild.

Need to know applies: references held in personal fields (a person's reporting line) are not
counted, not drawn and not listed for callers without the need.

The browser fetches a header (``GET /api/v1/graph/galaxy``), then the packed nodes (one binary
file, ``.../nodes.bin``), then names only for the systems it zooms into (``.../labels``) and one
entity's details and references when it is clicked (``.../nodes/{index}``).
"""

from __future__ import annotations

import hashlib
import json
import math
import threading
import time
from collections import Counter
from dataclasses import dataclass, field

import numpy as np

from . import entities as E
from . import graph
from . import provenance as P

IMPORTANCE_SETTING = "graph-importance"
CONFIDENCE_SETTING = "graph-confidence"
RULES = ("dependents", "inbound", "value")
DEFAULT_SYSTEM_SIZE = 400  # entities per solar system, about
MAX_SYSTEMS = 4000
STATUSES = ("", "attested", "unconfirmed", "disputed", "expired")
GOLDEN = math.pi * (3 - math.sqrt(5))
SPACING = 2.4  # distance between neighbouring planets, in planet radii (the largest planet is about 1)
BAND_GAP = 0.8  # extra space between one distance from the star and the next, in spacings
NEIGHBOURS_SHOWN = 2000
LABELS_MAX = 50_000
QUERY_MAX = 200_000
#: The most entities an aspect (a set put at the centre of the solar view) may hold.
ASPECT_MAX = 50_000


# ---------------------------------------------------------------------------- importance settings


def options() -> dict:
    """What each type's importance can follow: references of one kind pointing at it
    (``inbound``) and its own numeric or ranked fields (``value``)."""
    out = {}
    for t in graph.node_types():
        inbound = []
        for src in graph.node_types():
            for f, header, targets in graph.ref_fields(src):
                if t in targets:
                    inbound.append({"from": src, "field": f, "label": f"{graph.label(src)}: {header}"})
        values = []
        for c in E.TYPES[t].cols:
            if c.kind == "decimal" or (c.kind == "str_enum" and c.values):
                values.append(
                    {
                        "field": E.field_key(c),
                        "label": c.header,
                        "kind": "number" if c.kind == "decimal" else "ranked",
                        "values": list(c.values) if c.kind == "str_enum" else [],
                    }
                )
        out[t] = {"label": graph.label(t), "inbound": inbound, "value": values}
    return out


def settings(store) -> dict:
    """The importance rules in force: each type's rule (dependents unless set) and the size of
    a solar system."""
    stored = (store.setting(IMPORTANCE_SETTING) if store is not None else None) or {}
    types = {}
    for t in graph.node_types():
        types[t] = {"rule": "dependents", "weight": 0.0, **((stored.get("types") or {}).get(t) or {})}
    return {"types": types, "systemSize": int(stored.get("systemSize") or DEFAULT_SYSTEM_SIZE)}


def check_settings(body: dict) -> dict:
    """``body`` checked: known types, a rule each can follow, weight 0 to 1, systemSize 20 to 20,000."""
    if not isinstance(body, dict) or set(body) - {"types", "systemSize"}:
        raise ValueError("Send {types: {type: {rule, field, from, weight}}, systemSize}.")
    out: dict = {}
    if "systemSize" in body:
        n = body["systemSize"]
        if not isinstance(n, int) or isinstance(n, bool) or not 20 <= n <= 20_000:
            raise ValueError("systemSize is a whole number from 20 to 20,000.")
        out["systemSize"] = n
    if "types" in body:
        if not isinstance(body["types"], dict):
            raise ValueError("types is an object: {type: {rule, ...}}.")
        opts = options()
        out["types"] = {}
        for t, rule in body["types"].items():
            if t not in opts:
                raise ValueError(f"'{t}' is not an entity type on the map.")
            if not isinstance(rule, dict) or rule.get("rule") not in RULES:
                raise ValueError(f"{t}: rule is one of {', '.join(RULES)}.")
            if set(rule) - {"rule", "field", "from", "weight"}:
                raise ValueError(f"{t}: a rule takes rule, field, from and weight.")
            r = {"rule": rule["rule"]}
            if rule["rule"] == "inbound":
                ok = {(o["from"], o["field"]) for o in opts[t]["inbound"]}
                if (rule.get("from"), rule.get("field")) not in ok:
                    raise ValueError(f"{t}: inbound needs from and field naming a reference to {t}.")
                r.update({"from": rule["from"], "field": rule["field"]})
            elif rule["rule"] == "value":
                ok = {o["field"] for o in opts[t]["value"]}
                if rule.get("field") not in ok:
                    raise ValueError(
                        f"{t}: value needs a numeric or ranked field: {', '.join(sorted(ok)) or 'none'}."
                    )
                r["field"] = rule["field"]
            w = rule.get("weight", 0.0 if rule["rule"] == "dependents" else 1.0)
            if not isinstance(w, int | float) or isinstance(w, bool) or not 0 <= w <= 1:
                raise ValueError(f"{t}: weight is from 0 (dependents alone) to 1 (the rule alone).")
            r["weight"] = 0.0 if rule["rule"] == "dependents" else float(w)
            out["types"][t] = r
    return out


# ---------------------------------------------------------------------------- attestation confidence
# How far the model can be trusted about one entity, 0 to 1, in the solar view its distance from
# the sun (closer: more confident). It combines the attestation status of each of its facts, the
# fidelity of the sources the facts come from, and the findings that name it. Administrators set
# the weights (Administration > Model map, ``graph-confidence``).

DEFAULT_CONFIDENCE = {
    "attestation": {"attested": 1.0, "unconfirmed": 0.4, "expired": 0.25, "disputed": 0.0},
    "fidelity": {"high": 1.0, "medium": 0.7, "low": 0.4},
    "weights": {"attestation": 0.6, "fidelity": 0.4},
    "findingPenalty": 0.1,
    "findingPenaltyMax": 0.5,
}
# In business words: an entity whose facts nobody has confirmed yet, from well-kept sources, is
# "moderate" (0.64 with the defaults); attested facts raise it, disputes and findings lower it.
CONFIDENCE_WORDS = (
    (0.85, "high confidence"),
    (0.65, "good confidence"),
    (0.45, "moderate confidence"),
    (0.0, "low confidence"),
)


def confidence_settings(store) -> dict:
    stored = (store.setting(CONFIDENCE_SETTING) if store is not None else None) or {}
    out = json.loads(json.dumps(DEFAULT_CONFIDENCE))
    for k, v in stored.items():
        if isinstance(v, dict):
            out[k].update(v)
        else:
            out[k] = v
    return out


def check_confidence(body: dict) -> dict:
    """``body`` checked: every number from 0 to 1, known keys only, the two weights not both 0."""
    if not isinstance(body, dict) or not body or set(body) - set(DEFAULT_CONFIDENCE):
        raise ValueError(f"Send some of: {', '.join(DEFAULT_CONFIDENCE)}.")

    def num(where, v):
        if not isinstance(v, int | float) or isinstance(v, bool) or not 0 <= v <= 1:
            raise ValueError(f"{where} is a number from 0 to 1.")
        return float(v)

    out: dict = {}
    for k, v in body.items():
        if isinstance(DEFAULT_CONFIDENCE[k], dict):
            if not isinstance(v, dict) or set(v) - set(DEFAULT_CONFIDENCE[k]):
                raise ValueError(f"{k} takes: {', '.join(DEFAULT_CONFIDENCE[k])}.")
            out[k] = {kk: num(f"{k}.{kk}", vv) for kk, vv in v.items()}
        else:
            out[k] = num(k, v)
    w = {**DEFAULT_CONFIDENCE["weights"], **out.get("weights", {})}
    if w["attestation"] + w["fidelity"] == 0:
        raise ValueError("The attestation and fidelity weights cannot both be 0.")
    return out


def confidence_words(c: float) -> str:
    return next(w for t, w in CONFIDENCE_WORDS if c >= t)


def _confidence(m: graph.Model, keys: list, rules: dict) -> tuple[np.ndarray, list[dict | None]]:
    """Each entity's attestation confidence, and (for explaining one) its parts."""
    cs = rules.get("confidence") or DEFAULT_CONFIDENCE
    bands = rules.get("fidelity") or {}
    st_score, fid_score = cs["attestation"], cs["fidelity"]
    wa, wf = cs["weights"]["attestation"], cs["weights"]["fidelity"]
    per, cap = cs["findingPenalty"], cs["findingPenaltyMax"]
    by_entity: dict = {}
    for a in m.atts or ():
        by_entity.setdefault((a.type, a.id), []).append(a)
    out = np.zeros(len(keys))
    parts: list[dict | None] = [None] * len(keys)
    unconf = st_score["unconfirmed"]
    for i, key in enumerate(keys):
        r = m.resolved[key]
        ea = by_entity.get(key)
        counts: dict = {}
        scores = []
        for f, w in r.winners.items():
            st = P.field_status(ea, w, f)[0] if ea else "unconfirmed"
            counts[st] = counts.get(st, 0) + 1
            scores.append(st_score.get(st, unconf))
        att = sum(scores) / len(scores) if scores else unconf
        srcs = {w.source for w in r.winners.values()}
        fs = [fid_score.get(bands.get(src, "high"), 1.0) for src in srcs] or [1.0]
        fid = sum(fs) / len(fs)
        found = m.findings.get(key, 0)
        c = (wa * att + wf * fid) / (wa + wf) - min(cap, per * found)
        out[i] = min(1.0, max(0.0, c))
        parts[i] = {"facts": counts, "sources": sorted(srcs), "findings": found}
    return out, parts


# ---------------------------------------------------------------------------- the graph, indexed


@dataclass
class Indexed:
    keys: list[tuple[str, str]]
    names: list[str]
    type_idx: np.ndarray  # uint8, index into graph.node_types()
    src: np.ndarray  # int32: each reference, from
    dst: np.ndarray  # int32: to
    fid: np.ndarray  # int32: index into fields
    fields: list[tuple[str, str, str]]  # (type, field, header)


def index(m: graph.Model) -> Indexed:
    types = graph.node_types()
    tpos = {t: i for i, t in enumerate(types)}
    keys = sorted(m.resolved)
    pos = {k: i for i, k in enumerate(keys)}
    names = [str(m.resolved[k].values.get("name") or k[1]) for k in keys]
    fields: list[tuple[str, str, str]] = []
    fpos: dict[tuple[str, str], int] = {}
    src, dst, fid = [], [], []
    for i, k in enumerate(keys):
        for f, header, tgt in m.out_edges(k):
            j = pos.get(tgt)
            if j is None:
                continue
            fk = (k[0], f)
            if fk not in fpos:
                fpos[fk] = len(fields)
                fields.append((k[0], f, header))
            src.append(i)
            dst.append(j)
            fid.append(fpos[fk])
    return Indexed(
        keys=keys,
        names=names,
        type_idx=np.fromiter((tpos[k[0]] for k in keys), dtype=np.uint8, count=len(keys)),
        src=np.asarray(src, dtype=np.int32),
        dst=np.asarray(dst, dtype=np.int32),
        fid=np.asarray(fid, dtype=np.int32),
        fields=fields,
    )


def _log_norm(x: np.ndarray) -> np.ndarray:
    top = float(x.max()) if x.size else 0.0
    return np.log1p(x) / math.log1p(top) if top > 0 else np.zeros_like(x, dtype=np.float64)


def importance(m: graph.Model, ix: Indexed, rules: dict) -> np.ndarray:
    """Each entity's importance, 0 to 1, by its type's rule."""
    n = len(ix.keys)
    dependents = np.bincount(ix.dst, minlength=n).astype(np.float64)
    out = _log_norm(dependents)
    types = graph.node_types()
    for ti, t in enumerate(types):
        rule = rules["types"].get(t) or {"rule": "dependents"}
        if rule["rule"] == "dependents" or rule.get("weight", 0) <= 0:
            continue
        sel = np.nonzero(ix.type_idx == ti)[0]
        if sel.size == 0:
            continue
        if rule["rule"] == "inbound":
            fk = next(
                (i for i, f in enumerate(ix.fields) if f[0] == rule["from"] and f[1] == rule["field"]), None
            )
            x = np.zeros(n)
            if fk is not None:
                hit = ix.fid == fk
                x = np.bincount(ix.dst[hit], minlength=n).astype(np.float64)
            own = _log_norm(x[sel])
        else:
            col = next(c for c in E.TYPES[t].cols if E.field_key(c) == rule["field"])
            vals = np.zeros(sel.size)
            ranks = {str(v): i for i, v in enumerate(col.values)} if col.kind == "str_enum" else None
            for j, i in enumerate(sel):
                v = m.resolved[ix.keys[i]].values.get(rule["field"])
                if isinstance(v, list | tuple):
                    v = v[0] if v else None
                if v is None or v == "":
                    continue
                if ranks is not None:
                    vals[j] = ranks.get(str(v).rsplit("/", 1)[-1].rsplit("#", 1)[-1], 0)
                else:
                    try:
                        vals[j] = max(0.0, float(v))
                    except (TypeError, ValueError):
                        pass
            if ranks is not None:
                own = vals / max(1, len(col.values) - 1)
            else:
                top = vals.max()
                own = vals / top if top > 0 else vals
        w = float(rule["weight"])
        out[sel] = (1 - w) * out[sel] + w * own
    return out


# ---------------------------------------------------------------------------- layout


def _hash01(keys: list[tuple[str, str]], salt: str) -> np.ndarray:
    """A stable number in [0, 1) per key, so an entity keeps its place across rebuilds."""
    out = np.empty(len(keys))
    for i, k in enumerate(keys):
        h = hashlib.blake2b(f"{salt}|{k[0]}|{k[1]}".encode(), digest_size=8).digest()
        out[i] = int.from_bytes(h, "little") / 2**64
    return out


def _bfs(n: int, src: np.ndarray, dst: np.ndarray, stars: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Each node's nearest star (by references, either direction) and how far away it is."""
    owner = np.full(n, -1, dtype=np.int32)
    dist = np.full(n, -1, dtype=np.int32)
    if n == 0 or stars.size == 0:
        return owner, dist
    a = np.concatenate([src, dst])
    b = np.concatenate([dst, src])
    order = np.argsort(a, kind="stable")
    nbr = b[order]
    indptr = np.zeros(n + 1, dtype=np.int64)
    np.add.at(indptr, a + 1, 1)
    indptr = np.cumsum(indptr)
    owner[stars] = np.arange(stars.size, dtype=np.int32)
    dist[stars] = 0
    frontier = stars.astype(np.int64)
    d = 0
    while frontier.size:
        d += 1
        starts, ends = indptr[frontier], indptr[frontier + 1]
        counts = ends - starts
        if counts.sum() == 0:
            break
        rep = np.repeat(frontier, counts)
        offs = np.arange(counts.sum()) - np.repeat(np.cumsum(counts) - counts, counts)
        cand = nbr[np.repeat(starts, counts) + offs]
        fresh = dist[cand] < 0
        cand, rep = cand[fresh], rep[fresh]
        cand, first = np.unique(cand, return_index=True)  # first reached wins: the lower star index
        owner[cand] = owner[rep[first]]
        dist[cand] = d
        frontier = cand.astype(np.int64)
    return owner, dist


@dataclass
class Galaxy:
    version: str
    store_version: str
    view: str
    built_at: float
    seconds: float
    model: graph.Model
    ix: Indexed
    order: np.ndarray  # galaxy index -> Indexed position
    rank: np.ndarray  # Indexed position -> galaxy index
    header: dict
    packed: bytes
    imp: np.ndarray = field(repr=False)
    conf: np.ndarray = field(repr=False)
    conf_parts: list = field(repr=False)
    out_ptr: np.ndarray = field(repr=False)
    out_idx: np.ndarray = field(repr=False)
    in_ptr: np.ndarray = field(repr=False)
    in_idx: np.ndarray = field(repr=False)
    lower: list[str] = field(repr=False, default_factory=list)
    _pos: dict | None = field(repr=False, default=None)

    @property
    def count(self) -> int:
        return len(self.ix.keys)

    def labels(self, start: int, count: int) -> list[str]:
        sel = self.order[start : start + count]
        return [self.ix.names[i] for i in sel]

    def node(self, gi: int) -> dict:
        """One entity's details and its references (galaxy indexes), as the caller may see them."""
        i = int(self.order[gi])
        key = self.ix.keys[i]
        refs = []
        total = 0
        for ptr, idx, other, direction in (
            (self.out_ptr, self.out_idx, self.ix.dst, "out"),
            (self.in_ptr, self.in_idx, self.ix.src, "in"),
        ):
            edges = idx[ptr[i] : ptr[i + 1]]
            total += edges.size
            for e in edges[: max(0, NEIGHBOURS_SHOWN - len(refs))]:
                j = int(other[e])
                t, f, header = self.ix.fields[int(self.ix.fid[e])]
                refs.append(
                    {
                        "index": int(self.rank[j]),
                        "direction": direction,
                        "field": f,
                        "label": header,
                        "name": self.ix.names[j],
                        "type": self.ix.keys[j][0],
                    }
                )
        node = self.model.node(key)
        node["index"] = gi
        node["importance"] = round(float(self.imp[i]), 3)
        c = float(self.conf[i])
        node["confidence"] = {
            "value": round(c, 3),
            "words": confidence_words(c),
            **(self.conf_parts[i] or {}),
        }
        node["system"] = self.header["systems"][int(self.system_of(gi))]["name"]
        return {"node": node, "references": refs, "total": total}

    def system_of(self, gi: int) -> int:
        starts = [s["start"] for s in self.header["systems"]]
        return int(np.searchsorted(starts, gi, side="right") - 1)

    def neighbours(self, i: int) -> np.ndarray:
        """Indexed positions one reference away, either direction."""
        a = self.ix.dst[self.out_idx[self.out_ptr[i] : self.out_ptr[i + 1]]]
        b = self.ix.src[self.in_idx[self.in_ptr[i] : self.in_ptr[i + 1]]]
        return np.concatenate([a, b])

    def around(self, gi: int, depth: int = 1, limit: int = QUERY_MAX) -> dict[int, int]:
        """Galaxy indexes within ``depth`` references of ``gi`` (either direction), each with its
        distance; the centre itself at 0."""
        dist, _ = self.around_set([gi], depth, limit)
        return dist

    def around_set(
        self, gis: list[int], depth: int = 1, limit: int = QUERY_MAX
    ) -> tuple[dict[int, int], dict[int, int]]:
        """Galaxy indexes within ``depth`` references of any of ``gis`` (either direction): each
        with its distance (the set itself at 0), and the one it was reached through (its parent,
        nearer the set), so a picture can draw each one's line back to the set."""
        dist: dict[int, int] = {}
        parent: dict[int, int] = {}
        frontier = []
        for gi in gis:
            i = int(self.order[gi])
            if i not in dist:
                dist[i] = 0
                frontier.append(i)
        for d in range(1, depth + 1):
            nxt = []
            for i in frontier:
                for j in self.neighbours(i).tolist():
                    if j not in dist:
                        dist[j] = d
                        parent[j] = i
                        nxt.append(j)
                        if len(dist) > limit:
                            break
                if len(dist) > limit:
                    break
            frontier = nxt
            if not frontier or len(dist) > limit:
                break
        rank = self.rank
        return {int(rank[i]): d for i, d in dist.items()}, {
            int(rank[j]): int(rank[i]) for j, i in parent.items()
        }

    def query(
        self,
        *,
        types: set[str] | None = None,
        name: str = "",
        where: list[tuple[str, str]] = (),
        statuses: set[str] | None = None,
        min_conf: float = 0.0,
        max_conf: float = 1.0,
        findings: bool | None = None,
        center: int | list[int] | None = None,
        depth: int = 1,
        limit: int = QUERY_MAX,
    ) -> dict:
        """Galaxy indexes of the entities that match every condition given: their type, a name
        containing ``name``, fields containing values (``where``), attestation status, confidence
        between ``min_conf`` and ``max_conf``, with or without findings, and within ``depth``
        references of ``center``. The caller's withheld fields are refused before this."""
        if center is None:
            near = None
        elif isinstance(center, int):
            near = self.around(center, depth)
        else:
            near, _ = self.around_set(list(center), depth)
        cand = (int(self.order[gi]) for gi in near) if near is not None else range(self.count)
        name = name.strip().lower()
        want = [(f, v.strip().lower()) for f, v in where]
        st = self.header["statuses"]
        status_of = None
        if statuses:  # the packed attestation byte, by galaxy index
            status_of = np.frombuffer(self.packed, np.uint8, self.count, 12 * self.count)
        hits = []
        total = 0
        for i in cand:
            key = self.ix.keys[i]
            if types and key[0] not in types:
                continue
            if near is not None and near[int(self.rank[i])] == 0:
                continue
            if name and name not in self.lower[i]:
                continue
            c = float(self.conf[i])
            if c < min_conf or c > max_conf:
                continue
            if findings is not None and bool(self.model.findings.get(key, 0)) != findings:
                continue
            if status_of is not None and st[status_of[int(self.rank[i])]] not in statuses:
                continue
            if want and not all(_has(self.model.resolved[key].values.get(f), v) for f, v in want):
                continue
            total += 1
            if len(hits) < limit:
                hits.append(int(self.rank[i]))
        return {"indexes": hits, "total": total, "distance": {gi: near[gi] for gi in hits} if near else None}

    def index_of(self, type_: str, rid: str) -> int | None:
        i = self._pos.get((type_, rid)) if self._pos is not None else None
        if i is None and self._pos is None:
            self._pos = {k: j for j, k in enumerate(self.ix.keys)}
            i = self._pos.get((type_, rid))
        return None if i is None else int(self.rank[i])

    def find(self, q: str, limit: int = 20) -> list[dict]:
        q = q.strip().lower()
        if not q:
            return []
        hits = []
        for gi, i in enumerate(self.order):
            if q in self.lower[i]:
                hits.append(
                    {
                        "index": gi,
                        "name": self.ix.names[i],
                        "type": self.ix.keys[i][0],
                        "id": self.ix.keys[i][1],
                    }
                )
                if len(hits) >= limit:
                    break
        return hits


def _has(value, want: str) -> bool:
    """A field's value contains ``want`` (a list: any item does); a choice compares by its last
    part, so ``critical`` matches a criticality held as a URI."""
    if value is None:
        return False
    items = value if isinstance(value, list | tuple) else [value]
    for v in items:
        t = str(v).lower()
        if want in t or t.rsplit("/", 1)[-1].rsplit("#", 1)[-1] == want:
            return True
    return False


def build(m: graph.Model, rules: dict, store_version: str, view: str) -> Galaxy:
    t0 = time.perf_counter()
    ix = index(m)
    n = len(ix.keys)
    imp = importance(m, ix, rules)
    conf, conf_parts = _confidence(m, ix.keys, rules)
    types = graph.node_types()

    # Stars: the most important entities, one per systemSize entities.
    k = max(1, min(MAX_SYSTEMS, math.ceil(n / max(1, rules["systemSize"])))) if n else 0
    tie = np.arange(n)
    stars = np.lexsort((tie, -imp))[:k].astype(np.int32)
    owner, dist = _bfs(n, ix.src, ix.dst, stars)
    loose = owner < 0
    if loose.any():
        owner[loose] = k  # one outer system for entities with no path to a star
        dist[loose] = 1
    nsys = k + (1 if loose.any() else 0)

    # Galaxy order: system by system (stars' importance order), then by distance, then importance.
    order = np.lexsort((tie, -imp, dist, owner)).astype(np.int32)
    rank = np.empty(n, dtype=np.int32)
    rank[order] = np.arange(n, dtype=np.int32)
    sys_of = owner[order]
    starts = np.searchsorted(sys_of, np.arange(nsys))
    sizes = np.diff(np.append(starts, n))

    # Within a system: a sunflower spiral out from the star, a gap between distances.
    k_in = np.arange(n) - starts[sys_of]  # position within its system
    d_sorted = dist[order]
    phase = _hash01([("system", str(s)) for s in range(nsys)], "phase")
    r_local = SPACING * np.where(k_in == 0, 0.0, np.sqrt(k_in + 1.5) + BAND_GAP * np.maximum(d_sorted - 1, 0))
    theta = k_in * GOLDEN + 2 * math.pi * phase[sys_of]
    lx, ly = r_local * np.cos(theta), r_local * np.sin(theta)
    max_d = np.zeros(nsys)
    np.maximum.at(max_d, sys_of, d_sorted.astype(np.float64))
    radius = SPACING * (np.sqrt(sizes + 1.5) + BAND_GAP * np.maximum(max_d - 1, 0) + 1.0)

    # Systems on a spiral by area, the most important at the centre.
    pad = radius + 3.0 * SPACING
    area = np.cumsum(pad**2) - pad**2
    cr = np.sqrt(area) * 1.12
    ca = np.arange(nsys) * GOLDEN
    cx, cy = cr * np.cos(ca), cr * np.sin(ca)
    x2 = cx[sys_of] + lx
    y2 = cy[sys_of] + ly

    # 3D: systems on a galaxy disc, thicker at the bulge; each system's plane tilted.
    galaxy_r = float(cr.max() + radius.max()) if nsys else 1.0
    hz = _hash01([("system", str(s)) for s in range(nsys)], "z") - 0.5
    cz = hz * galaxy_r * 0.25 * (1 - np.minimum(cr / galaxy_r, 1)) ** 2 + hz * radius
    tilt = (_hash01([("system", str(s)) for s in range(nsys)], "tilt")) * math.radians(40)
    azim = _hash01([("system", str(s)) for s in range(nsys)], "azim") * 2 * math.pi
    keys_sorted = [ix.keys[i] for i in order]
    lz = (_hash01(keys_sorted, "z") - 0.5) * 0.12 * radius[sys_of]
    ct, st = np.cos(tilt)[sys_of], np.sin(tilt)[sys_of]
    ca_, sa_ = np.cos(azim)[sys_of], np.sin(azim)[sys_of]
    # rotate (lx, ly, lz) about the axis at angle azim in the disc by tilt
    ux, uy = ca_, sa_
    dot = lx * ux + ly * uy
    rx = lx * ct + (uy * lz) * st + ux * dot * (1 - ct)
    ry = ly * ct + (-ux * lz) * st + uy * dot * (1 - ct)
    rz = lz * ct + (ux * ly - uy * lx) * st
    x3, y3, z3 = cx[sys_of] + rx, cy[sys_of] + ry, cz[sys_of] + rz

    # Status and findings per entity.
    status = np.zeros(n, dtype=np.uint8)
    finds = np.zeros(n, dtype=np.uint8)
    if m.atts is not None:
        with_atts = {(a.type, a.id) for a in m.atts}
        unconf = STATUSES.index("unconfirmed")
        for gi, i in enumerate(order):
            key = ix.keys[i]
            status[gi] = STATUSES.index(m.status(key)) if key in with_atts else unconf
    for gi, i in enumerate(order):
        c = m.findings.get(ix.keys[i], 0)
        if c:
            finds[gi] = min(255, c)

    def q16(*axes):
        lo = min(float(a.min()) for a in axes) if n else 0.0
        hi = max(float(a.max()) for a in axes) if n else 1.0
        span = hi - lo or 1.0
        packed = np.stack([np.round((a - lo) / span * 65535) for a in axes], axis=1).astype("<u2")
        return packed, lo, span

    p2, lo2, span2 = q16(x2, y2)
    p3, lo3, span3 = q16(x3, y3, z3)
    is_star = np.zeros(n, dtype=np.uint8)
    is_star[rank[stars]] = 1
    packed = b"".join(
        [
            p2.tobytes(),
            p3.tobytes(),
            np.round(imp[order] * 255).astype(np.uint8).tobytes(),
            ix.type_idx[order].tobytes(),
            status.tobytes(),
            finds.tobytes(),
            is_star.tobytes(),
            np.round(conf[order] * 255).astype(np.uint8).tobytes(),
        ]
    )

    systems = []
    for s in range(nsys):
        a = int(starts[s])
        if s < k:
            si = int(stars[s])
            name, stype = ix.names[si], ix.keys[si][0]
        else:
            name, stype = "Not connected", ""
        systems.append(
            {
                "start": a,
                "count": int(sizes[s]),
                "name": name,
                "type": stype,
                "x": float(cx[s]),
                "y": float(cy[s]),
                "z": float(cz[s]),
                "radius": float(radius[s]),
            }
        )
    seconds = time.perf_counter() - t0
    version = f"{store_version}.{view}"
    header = {
        "version": version,
        "count": n,
        "references": int(ix.src.size),
        "types": types,
        "statuses": list(STATUSES),
        "bounds2": {"min": lo2, "span": span2},
        "bounds3": {"min": lo3, "span": span3},
        "systems": systems,
        "layout": {
            "systemSize": rules["systemSize"],
            "builtInSeconds": round(seconds, 3),
            "format": "nodes.bin: uint16 x,y per node (2D), uint16 x,y,z (3D), then uint8 importance, "
            "type, attestation, findings, star, confidence; positions scaled to bounds (value / 65535 * span + min)",
        },
    }

    # Directed adjacency for one entity's references.
    out_idx = np.argsort(ix.src, kind="stable").astype(np.int32)
    out_ptr = np.zeros(n + 1, dtype=np.int64)
    np.add.at(out_ptr, ix.src + 1, 1)
    in_idx = np.argsort(ix.dst, kind="stable").astype(np.int32)
    in_ptr = np.zeros(n + 1, dtype=np.int64)
    np.add.at(in_ptr, ix.dst + 1, 1)
    g = Galaxy(
        version=version,
        store_version=store_version,
        view=view,
        built_at=time.time(),
        seconds=seconds,
        model=m,
        ix=ix,
        order=order,
        rank=rank,
        header=header,
        packed=packed,
        imp=imp,
        conf=conf,
        conf_parts=conf_parts,
        out_ptr=np.cumsum(out_ptr),
        out_idx=out_idx,
        in_ptr=np.cumsum(in_ptr),
        in_idx=in_idx,
        lower=[s.lower() for s in ix.names],
    )
    return g


# ---------------------------------------------------------------------------- kept, per view


_LOCK = threading.Lock()
_KEPT: dict[tuple[int, str], dict[str, Galaxy]] = {}  # (store, view) -> version -> galaxy
_BUILDING: dict[tuple[int, str], threading.Thread] = {}
KEEP = 2


def view_key(withheld: dict[str, frozenset], rules: dict) -> str:
    """A short name for what this caller sees: the hidden fields and the importance rules."""
    raw = json.dumps(
        {"w": {t: sorted(v) for t, v in sorted(withheld.items()) if v}, "r": rules}, sort_keys=True
    ).encode()
    return hashlib.blake2b(raw, digest_size=6).hexdigest()


def _store_version(store) -> str:
    v = getattr(store, "version", None)
    if callable(v):
        try:
            return str(v())
        except Exception:  # noqa: BLE001
            pass
    return f"t{time.time_ns()}"


def _keep(sk: tuple[int, str], g: Galaxy) -> None:
    with _LOCK:
        kept = _KEPT.setdefault(sk, {})
        kept[g.version] = g
        for v in sorted(kept, key=lambda v: kept[v].built_at)[:-KEEP]:
            del kept[v]


def current(store, view: str, make, *, wait: bool = False) -> tuple[Galaxy, bool]:
    """The galaxy for this view, and whether it is from before the model's last change (``stale``:
    the new one is being built). ``make()`` returns (Model, rules) for the current model."""
    sk = (id(store), view)
    sv = _store_version(store)
    with _LOCK:
        kept = _KEPT.get(sk) or {}
        latest = max(kept.values(), key=lambda g: g.built_at) if kept else None
    if latest is not None and latest.store_version == sv:
        return latest, False
    if latest is None or wait:
        m, rules = make()
        g = build(m, rules, sv, view)
        _keep(sk, g)
        return g, False

    def bg():
        try:
            m, rules = make()
            _keep(sk, build(m, rules, _store_version(store), view))
        finally:
            with _LOCK:
                _BUILDING.pop(sk, None)

    with _LOCK:
        if sk not in _BUILDING:
            th = threading.Thread(target=bg, name="galaxy-build", daemon=True)
            _BUILDING[sk] = th
            th.start()
    return latest, True


def by_version(store, view: str, version: str) -> Galaxy | None:
    with _LOCK:
        return (_KEPT.get((id(store), view)) or {}).get(version)


def public_header(g: Galaxy, stale: bool) -> dict:
    h = dict(g.header)
    h["stale"] = stale
    h["builtAt"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(g.built_at))
    return h


def type_counts(g: Galaxy) -> dict:
    return dict(Counter(k[0] for k in g.ix.keys))
