"""Relationships VeroMesh infers from what is stated, always marked as inferred (issue #143).

Departments are not an entity: a person has one, and a role's department is the most common one
among the people filling it. From that:

- **A KPI's department:** the department of its owner role.
- **A KPI's capability:** stated when the KPI says which capabilities' health it measures
  (``healthOfCapabilities``); otherwise inferred through the objectives it measures (an objective
  measured by the KPI, served by a capability), or, failing that, through its owner role (the
  capabilities that role owns).
- **The KPI triangle:** for each KPI, the department that tracks it and the capability it
  measures, each stated, inferred (with the way it was reached) or missing. Where a KPI is tracked
  at one level only (a department but no capability, or the reverse), the other corner is what the
  inference adds; where neither can be reached, the row says so.

Inferred links are shown beside stated ones, never written into the model, and never count as
attested.
"""

from __future__ import annotations

from collections import Counter


def _ids(v) -> list[str]:
    return [] if v is None else [v] if isinstance(v, str) else list(v)


def role_departments(resolved: dict) -> dict[str, str]:
    """role -> its department: the most common among the people filling it."""
    counts: dict[str, Counter] = {}
    for (t, _pid), r in resolved.items():
        if t != "people":
            continue
        dept = r.values.get("department")
        if not dept:
            continue
        for role in _ids(r.values.get("rolesFilled")):
            counts.setdefault(role, Counter())[str(dept)] += 1
    return {role: min(c, key=lambda d: (-c[d], d)) for role, c in counts.items()}


def _name(resolved: dict, t: str, rid: str) -> str:
    r = resolved.get((t, rid))
    return str((r.values.get("name") if r else None) or rid)


def kpi_triangle(resolved: dict) -> list[dict]:
    """Each KPI with its department and capabilities, stated or inferred (see the module notes)."""
    depts = role_departments(resolved)
    measured_by: dict[str, list[str]] = {}
    served_by: dict[str, list[str]] = {}
    owned_caps: dict[str, list[str]] = {}
    for (t, rid), r in resolved.items():
        if t == "objectives":
            for k in _ids(r.values.get("measuredByKpis")):
                measured_by.setdefault(k, []).append(rid)
        elif t == "capabilities":
            for o in _ids(r.values.get("servesObjectives")):
                served_by.setdefault(o, []).append(rid)
            if r.values.get("ownerRole"):
                owned_caps.setdefault(r.values["ownerRole"], []).append(rid)
    rows = []
    for (t, kid), r in sorted(resolved.items()):
        if t != "kpis":
            continue
        v = r.values
        role = v.get("ownerRole")
        row: dict = {"kpi": kid, "name": v.get("name") or kid, "ownerRole": role}
        if role and role in depts:
            row["department"] = {
                "value": depts[role],
                "inferred": True,
                "via": f"the department of the people filling {_name(resolved, 'roles', role)}",
            }
        else:
            row["department"] = None
        stated = _ids(v.get("healthOfCapabilities"))
        if stated:
            row["capabilities"] = [
                {"id": c, "name": _name(resolved, "capabilities", c), "inferred": False} for c in stated
            ]
        else:
            caps: dict[str, str] = {}
            for o in measured_by.get(kid, []):
                for c in served_by.get(o, []):
                    caps.setdefault(
                        c,
                        f"it measures {_name(resolved, 'objectives', o)}, which {_name(resolved, 'capabilities', c)} serves",
                    )
            if not caps and role:
                for c in owned_caps.get(role, []):
                    caps.setdefault(c, f"{_name(resolved, 'roles', role)} owns both")
            row["capabilities"] = [
                {"id": c, "name": _name(resolved, "capabilities", c), "inferred": True, "via": via}
                for c, via in sorted(caps.items())
            ]
        row["complete"] = bool(row["department"]) and bool(row["capabilities"])
        rows.append(row)
    return rows


def for_entity(resolved: dict, t: str, rid: str) -> list[dict]:
    """The inferred relationships of one entity, for its panel: [{relation, value, via}]."""
    out: list[dict] = []
    if t == "kpis":
        row = next((x for x in kpi_triangle(resolved) if x["kpi"] == rid), None)
        if row and row["department"]:
            out.append(
                {
                    "relation": "Department",
                    "value": row["department"]["value"],
                    "via": row["department"]["via"],
                }
            )
        for c in (row or {}).get("capabilities") or []:
            if c["inferred"]:
                out.append(
                    {
                        "relation": "Capability measured",
                        "value": c["name"],
                        "type": "capabilities",
                        "id": c["id"],
                        "via": c["via"],
                    }
                )
    elif t in (
        "capabilities",
        "objectives",
        "processes",
        "policies",
        "data-products",
        "data-elements",
        "ai-use-cases",
    ):
        r = resolved.get((t, rid))
        role = r.values.get("ownerRole") if r else None
        d = role_departments(resolved).get(role) if role else None
        if d:
            out.append(
                {
                    "relation": "Department",
                    "value": d,
                    "via": f"the department of the people filling {_name(resolved, 'roles', role)}",
                }
            )
    if t == "data-elements":
        from . import systemdata

        for x in systemdata.for_element(resolved, rid):
            if x["inferred"]:
                out.append(
                    {
                        "relation": "Held in system",
                        "value": x["name"],
                        "type": "systems",
                        "id": x["system"],
                        "via": x["via"],
                    }
                )
    if t == "systems":
        from . import systemdata

        for x in systemdata.for_system(resolved, rid):
            if x["inferred"]:
                out.append(
                    {
                        "relation": "Holds data element",
                        "value": x["name"],
                        "type": "data-elements",
                        "id": x["element"],
                        "via": x["via"],
                    }
                )
    return out
