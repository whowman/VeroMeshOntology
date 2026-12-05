"""Group by (the Model map's constellations): one solar system per value of a field. Systems by
criticality, capabilities by owner role, AI use cases by status, people by department, and any
type by department, read through its owner role: the entity's owner role, the people filling it,
and their department (the most common one where they differ). Each group holds only its own
entities; what they relate to comes in when a group is put at the centre (Rich, 3 December 2026).
Entities with no value form an Unassigned group: a gap worth closing.
"""

from __future__ import annotations

from collections import Counter

from . import entities as E
from . import graph

#: Most groups drawn; the smallest beyond these are gathered into "Other".
MAX_GROUPS = 200
UNASSIGNED = "(unassigned)"
OTHER = "(other)"


def _owner_field(t: str) -> E.Col | None:
    """The type's first single owner-role field, through which its department is read."""
    for col in E.TYPES[t].cols:
        if col.kind == "ref" and "Roles" in col.targets and not col.multi:
            return col
    return None


def options(hidden) -> dict[str, list[dict]]:
    """Each map type with the fields it can be grouped by, those ``hidden(type)`` leaves out
    excluded (need to know): lists of allowed values, single references, a person's department
    and cost centre, and the department through the owner role."""
    out: dict[str, list[dict]] = {}
    for t in graph.node_types():
        drop = hidden(t)
        opts = []
        for col in E.TYPES[t].cols:
            key = E.field_key(col)
            if key in drop or col.kind in ("id", "class"):
                continue
            if col.kind in ("str_enum", "iri_enum", "bool") or (col.kind == "ref" and not col.multi):
                opts.append({"field": key, "label": col.header, "help": col.help})
            elif t == "people" and key in ("department", "costCentre"):
                opts.append({"field": key, "label": col.header, "help": col.help})
        owner = _owner_field(t)
        if owner is not None and "department" not in hidden("people"):
            opts.append(
                {
                    "field": "department",
                    "via": E.field_key(owner),
                    "label": f"Department, inferred (of the {owner.header.lower()}'s holder)",
                    "help": f"The department of the people filling each {E.TYPES[t].name.lower()[:-1]}'s {owner.header.lower()}; the most common where they differ.",
                }
            )
        if opts:
            out[t] = opts
    return out


def _first(v):
    if isinstance(v, list):
        return v[0] if v else None
    return v


def group(resolved: dict, t: str, field: str, index_of) -> list[dict]:
    """The groups of type ``t`` by ``field``: each its key, label, the type its key is (for a
    reference) and the map indexes of its members, largest first. ``index_of(type, id)`` gives an
    entity's map index (None if it is not on the map)."""
    col = E.FIELDS[t].get(field)
    via = None
    if field == "department" and t != "people":
        owner = _owner_field(t)
        via = E.field_key(owner) if owner else None
        if via is None:
            raise ValueError(f"{E.TYPES[t].name} have no owner role to read a department through.")
    elif col is None:
        raise ValueError(f"{E.TYPES[t].name} have no field {field}.")
    holders: dict[str, list[str]] = {}
    if via:
        for (tt, _pid), r in resolved.items():
            if tt != "people":
                continue
            dept = r.values.get("department")
            for role in r.values.get("rolesFilled") or []:
                if dept:
                    holders.setdefault(str(role), []).append(str(dept))
    target = None
    if col is not None and col.kind == "ref":
        target = next((tt for tt, sh in E.TYPES.items() if sh.name in col.targets), None)
    groups: dict[str, dict] = {}
    for (tt, rid), r in sorted(resolved.items()):
        if tt != t:
            continue
        gi = index_of(t, rid)
        if gi is None:
            continue
        if via:
            depts = Counter(holders.get(str(_first(r.values.get(via))), []))
            v = min(depts, key=lambda d: (-depts[d], d)) if depts else None
        else:
            v = _first(r.values.get(field))
        key = UNASSIGNED if v in (None, "") else str(v)
        if key not in groups:
            if key == UNASSIGNED:
                label = "Unassigned"
            elif target:
                ref = resolved.get((target, key))
                label = str((ref.values.get("name") if ref else None) or key)
            elif isinstance(v, bool):
                label = "Yes" if v else "No"
            else:
                label = key
            groups[key] = {
                "key": key,
                "label": label,
                "type": target if key != UNASSIGNED else None,
                "indexes": [],
            }
        groups[key]["indexes"].append(gi)
    out = sorted(
        groups.values(), key=lambda gr: (gr["key"] == UNASSIGNED, -len(gr["indexes"]), gr["label"].lower())
    )
    if len(out) > MAX_GROUPS:
        keep, rest = out[: MAX_GROUPS - 1], out[MAX_GROUPS - 1 :]
        other = {
            "key": OTHER,
            "label": f"Other ({len(rest)} groups)",
            "type": None,
            "indexes": [i for gr in rest for i in gr["indexes"]],
        }
        out = [*keep, other]
    for gr in out:
        gr["count"] = len(gr["indexes"])
    return out


def links(g, groups: list[dict], limit: int = 300) -> list[dict]:
    """How many references run between each pair of groups (either direction), most first."""
    of: dict[int, int] = {}
    for k, gr in enumerate(groups):
        for gi in gr["indexes"]:
            of[gi] = k
    pairs: Counter = Counter()
    for gi, k in of.items():
        i = int(g.order[gi])
        for j in g.neighbours(i).tolist():
            other = of.get(int(g.rank[j]))
            if other is not None and other != k:
                pairs[(min(k, other), max(k, other))] += 1
    # Each reference was counted from both ends.
    return [{"a": a, "b": b, "references": max(1, n // 2)} for (a, b), n in pairs.most_common(limit)]
