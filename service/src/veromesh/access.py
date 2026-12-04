"""A person's access to systems (issue #150): what comes with the roles they fill, and what goes
beyond them.

A person in a role has everything the role has: a role records the systems anyone filling it
needs (``needsAccessToSystems``), and the identity system records what each person can actually
access (``hasAccessToSystems``). Access beyond what a person's roles need is shown apart, with the
access exception that explains it (a reason, who approved it, until when). Access beyond the
roles with no current exception is a finding for the system's business owner.
"""

from __future__ import annotations

from datetime import date

HAS = "hasAccessToSystems"
NEEDS = "needsAccessToSystems"
FILLS = "rolesFilled"
EXCEPTIONS = "access-exceptions"


def _list(v) -> list[str]:
    if v in (None, ""):
        return []
    return [str(x) for x in v] if isinstance(v, list) else [str(v)]


def _name(resolved: dict, type_: str, rid: str) -> str:
    r = resolved.get((type_, rid))
    return str((r.values.get("name") if r else None) or rid)


def exceptions_of(resolved: dict) -> dict[tuple[str, str], list[dict]]:
    """Access exceptions by (person, system)."""
    out: dict[tuple[str, str], list[dict]] = {}
    for (t, xid), r in resolved.items():
        if t != EXCEPTIONS:
            continue
        v = r.values
        person, system = str(v.get("person") or ""), str(v.get("system") or "")
        if person and system:
            out.setdefault((person, system), []).append(
                {
                    "id": xid,
                    "reason": v.get("reason"),
                    "approvedByRole": v.get("approvedByRole"),
                    "until": v.get("until"),
                }
            )
    return out


def of_person(resolved: dict, pid: str, today: date, excs: dict | None = None) -> dict | None:
    """What ``pid`` can access: from the roles they fill (with which roles), beyond them (each
    explained by a current exception, explained only by an expired one, or unexplained), and
    what their roles need that they have not been given (when their access is known)."""
    r = resolved.get(("people", pid))
    if r is None:
        return None
    excs = exceptions_of(resolved) if excs is None else excs
    known = HAS in r.values and r.values.get(HAS) not in (None, "", [])
    has = sorted(set(_list(r.values.get(HAS))))
    roles = _list(r.values.get(FILLS))
    needed: dict[str, list[str]] = {}
    for role in roles:
        rr = resolved.get(("roles", role))
        for s in _list(rr.values.get(NEEDS)) if rr else []:
            needed.setdefault(s, []).append(role)
    day = today.isoformat()

    def sys(s: str) -> dict:
        return {"system": s, "name": _name(resolved, "systems", s)}

    beyond = []
    for s in has:
        if s in needed:
            continue
        xs = excs.get((pid, s), [])
        current = [x for x in xs if not x["until"] or str(x["until"]) >= day]
        status = "explained" if current else ("expired" if xs else "unexplained")
        beyond.append({**sys(s), "status": status, "exception": (current or xs or [None])[0]})
    return {
        "person": pid,
        "name": _name(resolved, "people", pid),
        "known": known,
        "roles": [{"role": x, "name": _name(resolved, "roles", x)} for x in roles],
        "fromRoles": [{**sys(s), "roles": needed[s]} for s in has if s in needed],
        "beyondRoles": beyond,
        "notGranted": [{**sys(s), "roles": needed[s]} for s in sorted(needed) if s not in has]
        if known
        else [],
    }


def unexplained(resolved: dict, today: date) -> list[dict]:
    """Every person's access beyond their roles that no current exception explains."""
    excs = exceptions_of(resolved)
    out = []
    for _t, pid in sorted(k for k in resolved if k[0] == "people"):
        a = of_person(resolved, pid, today, excs)
        for b in (a or {}).get("beyondRoles", []):
            if b["status"] != "explained":
                out.append({"person": pid, "personName": a["name"], **b})
    return out
