"""System-to-system flows, observed and declared, and where they differ (Phase 2, systems tracing).

- **Observed** flows are rolled up from lineage: a data product that feeds another
  (``feeds``, from dbt, Databricks or a steward) carries data from every system the first
  runs on to every other system the second runs on; and the catalog's own dataset lineage
  (DataHub), rolled up to systems by the lineage connector (``lineageFlowsTo``, each dataset
  placed on a system by its ``catalogPlatform``). Each observed flow keeps its evidence: the
  product pairs, or the catalog's dataset count, and the sources that reported them.
- **Declared** flows are what the CMDB (ServiceNow's Sends data to::Receives data from) or
  a system's owner records: ``sendsDataTo`` on the sending system.

Where they differ, a finding goes to the sending system's owner (its technical owner, or
its business owner when it has none):

- ``undeclared-flow`` (medium): lineage shows data moving from one system to another and
  nothing declares it, so the flow's owners, controls and regulatory scope are unknown.
- ``declared-flow-not-observed`` (info): a flow is declared between two systems whose data
  lineage covers, and lineage shows nothing moving between them: the declaration may be
  stale. Systems lineage does not reach (no product on them with lineage) are not judged.
- ``flow-with-retired-system`` (medium): lineage still shows data moving to or from a
  retired system.
"""

from __future__ import annotations

from . import provenance as P
from .modelcache import cached


def _ids(v) -> list[str]:
    return [] if not v else [x for x in (v if isinstance(v, list) else [v]) if x]


def _sources(r: P.Resolved, field: str, value: str) -> list[str]:
    """The sources whose claims on this entity name ``value`` in ``field``."""
    return sorted({c.source for c in r.claims if value in _ids(c.values.get(field))})


def compute(resolved: dict) -> dict:
    """Observed and declared flows, the systems lineage covers, and the differences."""
    systems = {rid: r for (t, rid), r in resolved.items() if t == "systems"}
    products = {rid: r for (t, rid), r in resolved.items() if t == "data-products"}

    observed: dict[tuple[str, str], dict] = {}
    covered: set[str] = set()  # systems some lineage reaches
    for pid, p in sorted(products.items()):
        downstream = _ids(p.values.get("feedsDataProducts"))
        if not downstream:
            continue
        here = _ids(p.values.get("runsOnSystems"))
        covered.update(here)
        for qid in downstream:
            q = products.get(qid)
            if q is None:
                continue
            there = _ids(q.values.get("runsOnSystems"))
            covered.update(there)
            via = {"from": pid, "to": qid, "sources": _sources(p, "feedsDataProducts", qid)}
            for x in here:
                for y in there:
                    if x != y:
                        flow = observed.setdefault((x, y), {"from": x, "to": y, "via": []})
                        flow["via"].append(via)

    for sid, s in sorted(systems.items()):
        for to in _ids(s.values.get("lineageFlowsToSystems")):
            if to == sid:
                continue
            covered.update((sid, to))
            flow = observed.setdefault((sid, to), {"from": sid, "to": to, "via": []})
            flow["via"].append({"catalog": True, "sources": _sources(s, "lineageFlowsToSystems", to)})
    for sid, s in systems.items():
        if s.values.get("catalogPlatforms"):
            covered.add(sid)  # the catalog's lineage reaches it, flows or not
    for (t, _), i in resolved.items():
        if (
            t == "system-instances"
            and i.values.get("catalogPlatforms")
            and i.values.get("instanceOf") in systems
        ):
            covered.add(i.values["instanceOf"])  # an instance's datasets are its system's

    declared: dict[tuple[str, str], dict] = {}
    for sid, s in sorted(systems.items()):
        for to in _ids(s.values.get("sendsDataToSystems")):
            if to != sid:
                declared[(sid, to)] = {
                    "from": sid,
                    "to": to,
                    "sources": _sources(s, "sendsDataToSystems", to),
                }

    def name(sid: str) -> str:
        r = systems.get(sid)
        return (r.values.get("name") if r else None) or sid

    def owner(sid: str) -> str | None:
        v = systems[sid].values if sid in systems else {}
        return v.get("technicalOwner") or v.get("businessOwner")

    def retired(sid: str) -> bool:
        return sid in systems and systems[sid].values.get("lifecycle") == "retired"

    mismatches = []
    for (x, y), f in sorted(observed.items()):
        f["declared"] = (x, y) in declared
        via = ", ".join(
            f"{v['from']} → {v['to']}" if "from" in v else "the catalog's dataset lineage"
            for v in f["via"][:3]
        ) + (" …" if len(f["via"]) > 3 else "")
        if not f["declared"]:
            mismatches.append(
                {
                    "kind": "undeclared-flow",
                    "severity": "medium",
                    "from": x,
                    "to": y,
                    "ownerRole": owner(x),
                    "detail": f"Lineage shows data moving from {name(x)} to {name(y)} ({via}), and no flow between "
                    "them is declared: its owners, controls and regulatory scope are unknown. Declare it (Sends data "
                    "to systems, or the CMDB) or correct the lineage.",
                    "via": f["via"],
                }
            )
        for end in (x, y):
            if retired(end):
                mismatches.append(
                    {
                        "kind": "flow-with-retired-system",
                        "severity": "medium",
                        "from": x,
                        "to": y,
                        "ownerRole": owner(end),
                        "detail": f"Lineage still shows data moving from {name(x)} to {name(y)} ({via}), and "
                        f"{name(end)} is retired.",
                        "via": f["via"],
                    }
                )
    for (x, y), f in sorted(declared.items()):
        seen = (x, y) in observed
        judged = x in covered and y in covered
        f["observed"] = seen if judged else None  # None: lineage reaches neither or only one side
        if judged and not seen:
            mismatches.append(
                {
                    "kind": "declared-flow-not-observed",
                    "severity": "info",
                    "from": x,
                    "to": y,
                    "ownerRole": owner(x),
                    "detail": f"{name(x)} is declared to send data to {name(y)}, and lineage, which covers both, "
                    "shows nothing moving between them: the declaration may be stale.",
                    "sources": f["sources"],
                }
            )
    return {
        "observed": [observed[k] for k in sorted(observed)],
        "declared": [declared[k] for k in sorted(declared)],
        "covered": sorted(covered),
        "mismatches": mismatches,
        "names": {sid: name(sid) for sid in systems},
    }


def for_system(flows: dict, system: str | None) -> dict:
    """The flows into and out of one system (all of them when ``system`` is None)."""
    if not system:
        return flows

    def touches(f):
        return system in (f["from"], f["to"])

    return {
        **flows,
        "observed": [f for f in flows["observed"] if touches(f)],
        "declared": [f for f in flows["declared"] if touches(f)],
        "mismatches": [m for m in flows["mismatches"] if touches(m)],
    }


def system_flows(store) -> dict:
    """The flows in the effective model, reused until the model changes."""
    return cached(
        store, "flows", lambda: compute(P.resolve(P.read_claims(store), P.read_attestations(store)))
    )
