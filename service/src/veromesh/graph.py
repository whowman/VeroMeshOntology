"""The organizational model as a graph: for the Model map, and for tools such as Cytoscape,
Gephi or yEd (``GET /api/v1/graph``).

Nodes are entities (a person, a role, a capability, a system...), edges are the references
between them (a capability *supported by* a system, a person *fills* a role). Every
reference column of the model (entities.py) is an edge; the entity types with their own IDs
are the nodes. Rows that hang off another row (co-approvals, impacts, column bindings) are
shown on their parent's page, not as nodes.

- **Model view** (``model``): one node per entity type, with how many of each are held, and
  one edge per kind of reference between types, with how many there are.
- **Entities** (``entities``): the entities themselves, all of some types, or one entity's
  neighbourhood (``focus`` and ``depth``: its neighbours, theirs, ...), at most ``limit``
  nodes. Each node carries its name, its attestation status (attested, unconfirmed,
  disputed or expired: the worst of its fields) and how many findings name it.

Need to know applies: personal fields (a person's email, employee ID, reporting line...)
are left out of the node's attributes, and a reference held in a personal field (reports
to) is not an edge, for callers without the need.

Formats: ``cytoscape`` (Cytoscape.js and Cytoscape desktop's JSON: ``{"elements":
{"nodes": [...], "edges": [...]}}``), ``graphml`` (yEd, Gephi, Cytoscape desktop) and
``gexf`` (Gephi).
"""

from __future__ import annotations

import functools
from collections import Counter, deque
from xml.sax.saxutils import escape, quoteattr

from . import entities as E
from . import provenance as P

STATUS_ORDER = ("disputed", "expired", "unconfirmed", "attested")  # worst first
SHEET_TYPE = {s.name: t for t, s in E.TYPES.items()}
MAX_DEPTH = 4
MAX_LIMIT = 50_000


def node_types() -> list[str]:
    """The types shown as nodes: those with their own IDs."""
    return [t for t, s in E.TYPES.items() if s.keyed]


@functools.cache
def ref_fields(type_: str) -> tuple[tuple[str, str, tuple[str, ...]], ...]:
    """(field key, column header, target types) for each reference column of ``type_``."""
    out = []
    for c in E.TYPES[type_].cols:
        if c.kind == "ref":
            targets = tuple(SHEET_TYPE[n] for n in c.targets if SHEET_TYPE.get(n) in node_types())
            if targets:
                out.append((E.field_key(c), c.header, targets))
    return tuple(out)


def label(type_: str) -> str:
    return E.TYPES[type_].name


def _values(v) -> list:
    if v is None or v == "":
        return []
    return list(v) if isinstance(v, list | tuple | set) else [v]


class Model:
    """The effective model, indexed for graph walks."""

    def __init__(self, resolved: dict, atts: list | None = None, findings: list | None = None, withheld=None):
        self.resolved = {k: r for k, r in resolved.items() if k[0] in node_types()}
        self.ids: dict[str, set[str]] = {}
        for t, rid in self.resolved:
            self.ids.setdefault(t, set()).add(rid)
        self.atts = atts
        self.by_entity: dict[tuple[str, str], list] | None = None
        self.findings = Counter()
        for f in findings or []:
            s = f.get("subject") or {}
            if s.get("type") and s.get("id"):
                self.findings[(s["type"], s["id"])] += 1
        self.withheld = withheld or (lambda type_: frozenset())

    def target(self, targets: tuple[str, ...], rid: str) -> str | None:
        """The type a reference to ``rid`` lands on (the first target type holding it)."""
        for t in targets:
            if rid in self.ids.get(t, ()):
                return t
        return None

    def out_edges(self, key: tuple[str, str]) -> list[tuple[str, str, tuple[str, str]]]:
        """(field, header, (type, id)) for each reference this entity makes."""
        r = self.resolved.get(key)
        if r is None:
            return []
        hidden = self.withheld(key[0])
        out = []
        for f, header, targets in ref_fields(key[0]):
            if f in hidden:
                continue
            for v in _values(r.values.get(f)):
                t = self.target(targets, str(v))
                if t:
                    out.append((f, header, (t, str(v))))
        return out

    @functools.cached_property
    def in_index(self) -> dict[tuple[str, str], list[tuple[str, str, tuple[str, str]]]]:
        idx: dict[tuple[str, str], list] = {}
        for key in self.resolved:
            for f, header, tgt in self.out_edges(key):
                idx.setdefault(tgt, []).append((f, header, key))
        return idx

    def status(self, key: tuple[str, str]) -> str:
        """The entity's attestation status: the worst of its fields'."""
        if self.atts is None:
            return ""
        if self.by_entity is None:
            self.by_entity = {}
            for a in self.atts:
                self.by_entity.setdefault((a.type, a.id), []).append(a)
        r = self.resolved[key]
        ea = self.by_entity.get(key, [])
        seen = {P.field_status(ea, w, f)[0] for f, w in r.winners.items()}
        return next((s for s in STATUS_ORDER if s in seen), "unconfirmed")

    def node(self, key: tuple[str, str]) -> dict:
        t, rid = key
        r = self.resolved[key]
        hidden = self.withheld(t)
        refs = {f for f, _, _ in ref_fields(t)}
        attrs = {
            k: v
            for k, v in r.values.items()
            if k not in hidden
            and k not in refs
            and k not in ("id", "name")
            and not P.empty(v)
            and not isinstance(v, dict)
        }
        node = {
            "id": f"{t}/{rid}",
            "type": t,
            "typeLabel": label(t),
            "entityId": rid,
            "label": str(r.values.get("name") or rid),
            "findings": self.findings.get(key, 0),
            "attributes": attrs,
        }
        st = self.status(key)
        if st:
            node["attestation"] = st
        if hidden & set(r.values):
            node["withheld"] = sorted(hidden & set(r.values))
        return node


def model(m: Model) -> dict:
    """One node per entity type (how many are held), one edge per kind of reference."""
    counts = Counter(t for t, _ in m.resolved)
    links: Counter = Counter()
    for key in m.resolved:
        for f, header, (t, _) in m.out_edges(key):
            links[(key[0], f, header, t)] += 1
    types = [
        {"id": t, "type": t, "label": label(t), "count": counts.get(t, 0), "help": E.TYPES[t].help}
        for t in node_types()
    ]
    relations = []
    for t in node_types():
        hidden = m.withheld(t)
        for f, header, targets in ref_fields(t):
            if f in hidden:
                continue
            for tgt in targets:
                relations.append(
                    {
                        "id": f"{t}.{f}->{tgt}",
                        "source": t,
                        "target": tgt,
                        "field": f,
                        "label": header,
                        "count": links.get((t, f, header, tgt), 0),
                    }
                )
    return {"view": "model", "nodes": types, "edges": relations}


def entities(
    m: Model,
    *,
    types: list[str] | None = None,
    focus: tuple[str, str] | None = None,
    depth: int = 1,
    limit: int = 2000,
) -> dict:
    """The entities: one entity's neighbourhood, or all of some types, at most ``limit``."""
    depth = max(0, min(int(depth), MAX_DEPTH))
    limit = max(1, min(int(limit), MAX_LIMIT))
    allowed = set(types or node_types())
    keys: list[tuple[str, str]] = []
    dist: dict[tuple[str, str], int] = {}
    truncated = False
    if focus is not None:
        if focus not in m.resolved:
            raise LookupError(f"No {focus[0]} '{focus[1]}'.")
        dist[focus] = 0
        keys.append(focus)
        queue = deque([focus])
        while queue:
            k = queue.popleft()
            if dist[k] >= depth:
                continue
            for _, _, n in m.out_edges(k) + m.in_index.get(k, []):
                if n in dist or n[0] not in allowed:
                    continue
                if len(keys) >= limit:
                    truncated = True
                    break
                dist[n] = dist[k] + 1
                keys.append(n)
                queue.append(n)
    else:
        for k in sorted(m.resolved):
            if k[0] in allowed:
                if len(keys) >= limit:
                    truncated = True
                    break
                keys.append(k)
    chosen = set(keys)
    nodes = []
    for k in keys:
        n = m.node(k)
        if focus is not None:
            n["distance"] = dist[k]
            # How many neighbours it has that are not shown yet: the map offers to expand it.
            around = {x for _, _, x in m.out_edges(k) + m.in_index.get(k, []) if x[0] in allowed}
            n["more"] = len(around - chosen)
        nodes.append(n)
    edges = []
    seen = set()
    for k in keys:
        for f, header, tgt in m.out_edges(k):
            if tgt in chosen:
                eid = f"{k[0]}/{k[1]}.{f}->{tgt[0]}/{tgt[1]}"
                if eid not in seen:
                    seen.add(eid)
                    edges.append(
                        {
                            "id": eid,
                            "source": f"{k[0]}/{k[1]}",
                            "target": f"{tgt[0]}/{tgt[1]}",
                            "field": f,
                            "label": header,
                        }
                    )
    out = {"view": "entities", "nodes": nodes, "edges": edges, "truncated": truncated}
    if focus is not None:
        out["focus"] = f"{focus[0]}/{focus[1]}"
        out["depth"] = depth
    return out


# ---------------------------------------------------------------------------- formats


def cytoscape(g: dict) -> dict:
    """Cytoscape.js (and Cytoscape desktop) JSON."""
    nodes = []
    for n in g["nodes"]:
        data = {k: v for k, v in n.items() if k != "attributes"}
        data.update({f"attr_{k}": v for k, v in (n.get("attributes") or {}).items()})
        nodes.append({"data": data})
    edges = [{"data": dict(e)} for e in g["edges"]]
    return {
        "elements": {"nodes": nodes, "edges": edges},
        "data": {k: v for k, v in g.items() if k not in ("nodes", "edges")},
    }


def _flat(n: dict) -> dict:
    out = {k: v for k, v in n.items() if k not in ("attributes", "id")}
    for k, v in (n.get("attributes") or {}).items():
        out[k] = v
    return {
        k: ("; ".join(map(str, v)) if isinstance(v, list) else v) for k, v in out.items() if v is not None
    }


def _kind(v) -> str:
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, int):
        return "int"
    if isinstance(v, float):
        return "double"
    return "string"


def graphml(g: dict) -> str:
    nodes = [(n["id"], _flat(n)) for n in g["nodes"]]
    edges = [
        (
            e["id"],
            e["source"],
            e["target"],
            {k: v for k, v in e.items() if k not in ("id", "source", "target")},
        )
        for e in g["edges"]
    ]
    nkeys: dict[str, str] = {}
    for _, d in nodes:
        for k, v in d.items():
            nkeys.setdefault(k, _kind(v))
    ekeys: dict[str, str] = {}
    for *_, d in edges:
        for k, v in d.items():
            ekeys.setdefault(k, _kind(v))
    out = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<graphml xmlns="http://graphml.graphdrawing.org/xmlns">',
    ]
    for k, t in sorted(nkeys.items()):
        out.append(f'  <key id="n_{escape(k)}" for="node" attr.name={quoteattr(k)} attr.type="{t}"/>')
    for k, t in sorted(ekeys.items()):
        out.append(f'  <key id="e_{escape(k)}" for="edge" attr.name={quoteattr(k)} attr.type="{t}"/>')
    out.append('  <graph id="veromesh" edgedefault="directed">')
    for nid, d in nodes:
        out.append(f"    <node id={quoteattr(nid)}>")
        out += [
            f'      <data key="n_{escape(k)}">{escape(str(v).lower() if isinstance(v, bool) else str(v))}</data>'
            for k, v in d.items()
        ]
        out.append("    </node>")
    for eid, s, t, d in edges:
        out.append(f"    <edge id={quoteattr(eid)} source={quoteattr(s)} target={quoteattr(t)}>")
        out += [f'      <data key="e_{escape(k)}">{escape(str(v))}</data>' for k, v in d.items()]
        out.append("    </edge>")
    out += ["  </graph>", "</graphml>", ""]
    return "\n".join(out)


def gexf(g: dict) -> str:
    nodes = [(n["id"], n["label"], _flat(n)) for n in g["nodes"]]
    attrs: dict[str, str] = {}
    for *_, d in nodes:
        for k, v in d.items():
            if k != "label":
                attrs.setdefault(k, _kind(v).replace("int", "integer"))
    index = {k: i for i, k in enumerate(sorted(attrs))}
    out = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<gexf xmlns="http://gexf.net/1.3" version="1.3">',
        "  <meta><creator>VeroMesh</creator><description>The organizational model</description></meta>",
        '  <graph defaultedgetype="directed" mode="static">',
        '    <attributes class="node">',
    ]
    out += [
        f'      <attribute id="{index[k]}" title={quoteattr(k)} type="{attrs[k]}"/>' for k in sorted(attrs)
    ]
    out += ["    </attributes>", "    <nodes>"]
    for nid, lab, d in nodes:
        out.append(f"      <node id={quoteattr(nid)} label={quoteattr(lab)}><attvalues>")
        for k, v in d.items():
            if k in index:
                val = str(v).lower() if isinstance(v, bool) else str(v)
                out.append(f'        <attvalue for="{index[k]}" value={quoteattr(val)}/>')
        out.append("      </attvalues></node>")
    out += ["    </nodes>", "    <edges>"]
    for e in g["edges"]:
        out.append(
            f"      <edge id={quoteattr(e['id'])} source={quoteattr(e['source'])} target={quoteattr(e['target'])}"
            f" label={quoteattr(e.get('label', ''))}"
            + (f' weight="{e["count"]}"' if e.get("count") else "")
            + "/>"
        )
    out += ["    </edges>", "  </graph>", "</gexf>", ""]
    return "\n".join(out)


# ---------------------------------------------------------------------------- the palette


PALETTE_SETTING = "graph-palette"
# The defaults use only VeroMesh's palette (branding/palette.json): teal for people and who
# they are, amber for what the business does, purple for systems and data, red for rules;
# each type also has its own shape, so types sharing a colour stay apart. Administrators can
# set any colour (Administration > Model map).
DEFAULT_PALETTE = {
    # Seventeen types from VeroMesh's five hues: each family keeps its hue (people teal, operations
    # deep teal, AI purple, data amber, systems grey, governance red, strategy light) and its
    # members differ in lightness, so no two types are closer than about 16 (CIE76) apart.
    "types": {
        "people": "#4ECBA0",
        "roles": "#A6EBD2",
        "capabilities": "#2A9E75",
        "processes": "#17664B",
        "actions": "#6E8F82",
        "agents": "#7B72E9",
        "ai-use-cases": "#B7B1F6",
        "data-products": "#E8A84A",
        "data-elements": "#F5D9A8",
        "data-contracts": "#A86A1C",
        "contract-fields": "#6B4A14",
        "systems": "#8B90A0",
        "system-instances": "#555A6A",
        "policies": "#E8604A",
        "authorities": "#9E3A2A",
        "objectives": "#E8EAF0",
        "kpis": "#A39A3A",
    },
    "attestation": {
        "attested": "#4ECBA0",
        "unconfirmed": "#E8A84A",
        "disputed": "#E8604A",
        "expired": "#E8604A",
    },
    "background": "#0D0F14",
    "edge": "#555A6A",
    "text": "#E8EAF0",
}
SHAPES = {
    "people": "ellipse",
    "roles": "round-rectangle",
    "agents": "hexagon",
    "objectives": "star",
    "kpis": "diamond",
    "capabilities": "round-rectangle",
    "processes": "ellipse",
    "actions": "triangle",
    "policies": "octagon",
    "authorities": "diamond",
    "ai-use-cases": "vee",
    "data-products": "barrel",
    "data-elements": "ellipse",
    "data-contracts": "tag",
    "contract-fields": "round-diamond",
    "systems": "rectangle",
    "system-instances": "cut-rectangle",
}


def _hex(v) -> bool:
    import re

    return isinstance(v, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", v) is not None


def palette(store) -> dict:
    stored = store.setting(PALETTE_SETTING) if store is not None else None
    out = {
        "types": {**DEFAULT_PALETTE["types"], **((stored or {}).get("types") or {})},
        "attestation": {**DEFAULT_PALETTE["attestation"], **((stored or {}).get("attestation") or {})},
    }
    for k in ("background", "edge", "text"):
        out[k] = (stored or {}).get(k) or DEFAULT_PALETTE[k]
    out["shapes"] = dict(SHAPES)
    return out


def check_palette(body: dict) -> dict:
    """The palette in ``body``, checked: only known keys, colours as #RRGGBB."""
    if not isinstance(body, dict):
        raise ValueError("Send the palette as an object.")
    out: dict = {}
    for k, v in body.items():
        if k in ("types", "attestation"):
            known = DEFAULT_PALETTE[k]
            if not isinstance(v, dict) or set(v) - set(known):
                raise ValueError(f"{k} takes {', '.join(known)}.")
            for kk, vv in v.items():
                if not _hex(vv):
                    raise ValueError(f"{k}.{kk} must be a colour as #RRGGBB.")
            out[k] = dict(v)
        elif k in ("background", "edge", "text"):
            if not _hex(v):
                raise ValueError(f"{k} must be a colour as #RRGGBB.")
            out[k] = v
        else:
            raise ValueError(f"There is no palette setting '{k}'.")
    return out
