"""Saved aspects: a query of the Model map (types, name, field values, attestation, confidence,
findings, steps), named and kept so it can be opened again in one click and put at the centre of
the solar view.

What is saved is the query, not a list of entities: an aspect's members are worked out afresh each
time it is opened, with the permissions of whoever opens it, so "Critical systems" next month
includes a system marked critical tomorrow, and a query on a personal field is not run for someone
who may not see that field.

Anyone who may read the model keeps aspects of their own; administrators share aspects with
everyone (Rich, 3 December 2026). A shared aspect's creation, change and deletion are on the
decision log.
"""

from __future__ import annotations

import re
import secrets
from datetime import UTC, datetime

SETTING = "graph-aspects"
#: The query keys an aspect may hold, as the Model map's query endpoint takes them.
QUERY_KEYS = ("type", "name", "where", "status", "minConfidence", "maxConfidence", "findings")
MAX_PER_PERSON = 200
MAX_SHARED = 500


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def all_(store) -> dict[str, dict]:
    return dict(store.setting(SETTING) or {})


def visible(store, subject: str) -> list[dict]:
    """The caller's own aspects and the shared ones, shared first, by name."""
    mine = [a for a in all_(store).values() if a.get("shared") or a.get("owner") == subject]
    return sorted(mine, key=lambda a: (not a.get("shared"), a["name"].lower()))


def check(body: dict) -> dict:
    """A clean aspect from a request body, or ValueError saying what is wrong."""
    name = str(body.get("name") or "").strip()
    if not name or len(name) > 80:
        raise ValueError("An aspect needs a name of up to 80 characters.")
    query = body.get("query") or {}
    if not isinstance(query, dict):
        raise ValueError("query is an object of the Model map's query conditions.")
    bad = sorted(set(query) - set(QUERY_KEYS))
    if bad:
        raise ValueError(f"Not query conditions: {', '.join(bad)}. Use: {', '.join(QUERY_KEYS)}.")
    where = query.get("where") or []
    if isinstance(where, str):
        where = [where]
    if not isinstance(where, list) or not all(isinstance(w, str) and ":" in w for w in where):
        raise ValueError("where is a list of field:value conditions.")
    clean = {k: v for k, v in query.items() if v not in (None, "", [])}
    if where:
        clean["where"] = where
    if not clean:
        raise ValueError("An aspect needs at least one condition: a type, a name, a field value or another.")
    depth = body.get("depth", 1)
    if not isinstance(depth, int) or not 1 <= depth <= 4:
        raise ValueError("depth is 1 to 4.")
    return {
        "name": name,
        "description": str(body.get("description") or "").strip()[:400],
        "query": clean,
        "depth": depth,
        "shared": bool(body.get("shared")),
    }


def _id(name: str, taken: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:48] or "aspect"
    rid = base
    while rid in taken:
        rid = f"{base}-{secrets.token_hex(2)}"
    return rid


def create(store, subject: str, clean: dict) -> dict:
    with store.exclusive():
        cur = all_(store)
        if clean["shared"] and sum(1 for a in cur.values() if a.get("shared")) >= MAX_SHARED:
            raise ValueError(f"There are already {MAX_SHARED} shared aspects; remove some first.")
        if (
            not clean["shared"]
            and sum(1 for a in cur.values() if a.get("owner") == subject) >= MAX_PER_PERSON
        ):
            raise ValueError(f"You already keep {MAX_PER_PERSON} aspects; remove some first.")
        rid = _id(clean["name"], set(cur))
        a = {"id": rid, **clean, "owner": subject, "created": _now(), "updated": _now()}
        cur[rid] = a
        store.put_setting(SETTING, cur)
        return a


def get(store, rid: str) -> dict | None:
    return all_(store).get(rid)


def may_change(a: dict, subject: str, admin: bool) -> bool:
    """Shared aspects are the administrators'; one's own is one's own."""
    return admin if a.get("shared") else a.get("owner") == subject or admin


def update(store, rid: str, clean: dict) -> dict:
    with store.exclusive():
        cur = all_(store)
        a = {**cur[rid], **clean, "updated": _now()}
        cur[rid] = a
        store.put_setting(SETTING, cur)
        return a


def delete(store, rid: str) -> dict:
    with store.exclusive():
        cur = all_(store)
        a = cur.pop(rid)
        store.put_setting(SETTING, cur)
        return a
