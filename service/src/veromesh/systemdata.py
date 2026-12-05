"""How systems relate to data (issue #146): which systems create, manage, consume or transform
each business data element, as stated, and, where nothing is stated, as the catalog shows it.

Stated: the four fields on a system (``createsDataElements``, ``managesDataElements``,
``consumesDataElements``, ``transformsDataElements``), loaded from the CMDB, the enterprise
architecture tool or the workbook and attested by the system's owner like any field.

Inferred, and always marked so: a system *holds* an element when a column bound to the element
(a column binding) is in a dataset on the system's catalog platforms (lineage.platform_claims,
the same placing the flows use). An inferred link never counts as attested: change impact treats
it as likely.

Findings (findings.py), each for the element's owner role:

- ``element-created-twice`` (medium): two or more systems say they create the element;
- ``source-not-creator`` (medium): the element's authoritative source neither creates nor
  manages it, while another system creates it;
- ``element-created-nowhere`` (info): a critical data element no system says it creates.
"""

from __future__ import annotations

from . import lineage

KINDS = {
    "creates": "createsDataElements",
    "manages": "managesDataElements",
    "consumes": "consumesDataElements",
    "transforms": "transformsDataElements",
}
COLUMN_URN_PREFIX = "urn:li:schemaField:("


def _ids(v) -> list[str]:
    return [] if v is None else [v] if isinstance(v, str) else list(v)


def stated(resolved: dict) -> dict[str, dict[str, list[str]]]:
    """element -> kind -> the systems that say so."""
    out: dict[str, dict[str, list[str]]] = {}
    for (t, sid), r in resolved.items():
        if t != "systems":
            continue
        for kind, field in KINDS.items():
            for el in _ids(r.values.get(field)):
                out.setdefault(el, {}).setdefault(kind, []).append(sid)
    for kinds in out.values():
        for k in kinds:
            kinds[k].sort()
    return out


def _dataset_of(column_urn: str) -> str | None:
    """urn:li:schemaField:(urn:li:dataset:(...),col) -> the dataset URN."""
    if not column_urn.startswith(COLUMN_URN_PREFIX):
        return None
    inner = column_urn[len(COLUMN_URN_PREFIX) : -1]
    dataset, sep, _col = inner.rpartition(",")
    return dataset if sep else None


def held(resolved: dict) -> dict[str, dict[str, str]]:
    """element -> {system: dataset}: the systems whose datasets hold a column bound to it
    (inferred), each with one such dataset."""
    systems = [{"id": sid, **r.values} for (t, sid), r in resolved.items() if t == "systems"]
    instances = [{"id": iid, **r.values} for (t, iid), r in resolved.items() if t == "system-instances"]
    claims, _problems = lineage.platform_claims(systems, instances)
    out: dict[str, dict[str, str]] = {}
    if not claims:
        return out
    for (t, _bid), r in resolved.items():
        if t != "column-bindings":
            continue
        el, col = r.values.get("dataElement"), r.values.get("column")
        dataset = _dataset_of(str(col or ""))
        m = lineage.DATASET_URN.match(dataset or "")
        if not (el and m):
            continue
        sid = claims.get((m.group(1).lower(), None))
        if sid:
            out.setdefault(el, {}).setdefault(sid, m.group(2))
    return out


def for_element(resolved: dict, element: str) -> list[dict]:
    """The systems related to one element: stated (with the kinds) and inferred (holds)."""
    st = stated(resolved).get(element, {})
    rows: dict[str, dict] = {}
    for kind, systems in st.items():
        for sid in systems:
            rows.setdefault(sid, {"system": sid, "kinds": [], "inferred": False})["kinds"].append(kind)
    for sid, dataset in sorted(held(resolved).get(element, {}).items()):
        if sid not in rows:
            rows[sid] = {
                "system": sid,
                "kinds": ["holds"],
                "inferred": True,
                "via": f"a column bound to it is in {dataset}, one of this system's datasets",
            }
    for r in rows.values():
        s = resolved.get(("systems", r["system"]))
        r["name"] = (s.values.get("name") if s else None) or r["system"]
    return sorted(rows.values(), key=lambda r: (r["inferred"], r["name"]))


def for_system(resolved: dict, system: str) -> list[dict]:
    """The elements one system relates to: stated kinds, and inferred holds."""
    r = resolved.get(("systems", system))
    rows: dict[str, dict] = {}
    if r:
        for kind, field in KINDS.items():
            for el in _ids(r.values.get(field)):
                rows.setdefault(el, {"element": el, "kinds": [], "inferred": False})["kinds"].append(kind)
    for el, systems in held(resolved).items():
        if system in systems and el not in rows:
            rows[el] = {
                "element": el,
                "kinds": ["holds"],
                "inferred": True,
                "via": f"a column bound to it is in {systems[system]}, one of this system's datasets",
            }
    for x in rows.values():
        e = resolved.get(("data-elements", x["element"]))
        x["name"] = (e.values.get("name") if e else None) or x["element"]
    return sorted(rows.values(), key=lambda x: (x["inferred"], x["name"]))


def problems(resolved: dict) -> list[dict]:
    """Elements whose systems disagree, or that none creates (see the module notes)."""
    st = stated(resolved)
    out = []
    for (t, eid), r in sorted(resolved.items()):
        if t != "data-elements":
            continue
        v = r.values
        kinds = st.get(eid, {})
        creators = kinds.get("creates", [])
        base = {"element": eid, "name": v.get("name") or eid, "ownerRole": v.get("ownerRole")}
        if len(creators) > 1:
            out.append({**base, "kind": "element-created-twice", "severity": "medium", "systems": creators})
        src = v.get("authoritativeSource")
        if src and creators and src not in creators and src not in kinds.get("manages", []):
            out.append(
                {
                    **base,
                    "kind": "source-not-creator",
                    "severity": "medium",
                    "source": src,
                    "systems": creators,
                }
            )
        if v.get("critical") and not creators:
            out.append({**base, "kind": "element-created-nowhere", "severity": "info"})
    return out
