"""Keeping the system flows current from DataHub (Phase 2, systems tracing).

The service rolls DataHub's dataset lineage up to flows between systems itself, using the
DataHub connection it already has (``VEROMESH_DATAHUB_GMS_URL``, ``VEROMESH_DATAHUB_TOKEN``):

- **when lineage changes:** DataHub Actions (``deploy/datahub-actions``) calls
  ``POST /api/v1/catalog/lineage/changed`` whenever a dataset's upstream lineage or platform
  instance changes; the service waits for the changes to settle (``lineage_debounce_s``,
  default two minutes, so a dbt or ingestion run that touches a thousand datasets causes one
  roll-up, not a thousand) and then rolls the lineage up;
- **every night** (``lineage_interval_s``), in case an event was missed;
- **on request:** ``POST /api/v1/catalog/lineage/run``.

The roll-up is the same as the ``datahub-lineage`` connector's (connectors/.../
datahub_lineage.py), which remains for installs where VeroMesh cannot reach DataHub: every
dataset is placed on a system by the system's catalog platforms (a platform, a platform and
instance, or their URNs; the most specific wins), and for each system the systems its
datasets' lineage shows it sending data to are written as source ``datahub-lineage``
(category ``catalog``), replacing the previous roll-up. Only the system-level flows are
written. ``GET /api/v1/catalog/lineage`` says when it last ran and what it found.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable, Iterable
from datetime import UTC, datetime

from . import changesets
from . import provenance as P

log = logging.getLogger("veromesh.lineage")

SOURCE = "datahub-lineage"
DATASET_URN = re.compile(r"^urn:li:dataset:\(urn:li:dataPlatform:([^,]+),(.+),([^,)]+)\)$")
INSTANCE_URN = re.compile(r"^urn:li:dataPlatformInstance:\(urn:li:dataPlatform:([^,]+),(.+)\)$")
WATCHED = ("upstreamLineage", "dataPlatformInstance")  # the aspects whose change matters


def platform_key(value: str) -> tuple[str, str | None] | None:
    """A catalog platform as written on a system -> (platform, instance or None)."""
    v = str(value).strip()
    if not v:
        return None
    if m := INSTANCE_URN.match(v):
        return m.group(1).lower(), m.group(2).lower()
    if v.startswith("urn:li:dataPlatform:"):
        return v.removeprefix("urn:li:dataPlatform:").lower(), None
    platform, sep, instance = v.partition("/")
    return platform.lower(), (instance.lower() if sep and instance else None)


def _aspect(entity: dict | None, name: str) -> dict:
    a = (entity or {}).get(name) or {}
    return a.get("value", a) if isinstance(a, dict) else {}


def rollup(datasets: Iterable[dict], systems: list[dict]) -> dict:
    """The flows between systems that the datasets' lineage shows, and what was counted."""
    claims: dict[tuple[str, str | None], str] = {}
    problems: list[str] = []
    for s in sorted(systems, key=lambda s: s["id"]):
        raw = s.get("catalogPlatforms") or []
        for v in raw if isinstance(raw, list) else [raw]:
            key = platform_key(v)
            if key is None:
                continue
            if key in claims and claims[key] != s["id"]:
                problems.append(
                    f"systems {claims[key] or '(several)'} and {s['id']} both claim catalog platform {v}"
                )
                claims[key] = ""
            else:
                claims.setdefault(key, s["id"])

    def place(urn: str, entity: dict | None = None) -> str | None:
        m = DATASET_URN.match(urn)
        if not m:
            return None
        platform, instance = m.group(1).lower(), None
        if im := INSTANCE_URN.match(str(_aspect(entity, "dataPlatformInstance").get("instance") or "")):
            platform, instance = im.group(1).lower(), im.group(2).lower()
        for key in ([(platform, instance)] if instance else []) + [(platform, None)]:
            if key in claims:
                return claims[key] or None
        return None

    where: dict[str, str | None] = {}
    upstreams: dict[str, list[str]] = {}
    unplaced: dict[str, int] = {}
    n = 0
    if claims:
        for e in datasets:
            n += 1
            urn = e.get("urn") or ""
            where[urn] = sid = place(urn, e)
            if not sid:
                m = DATASET_URN.match(urn)
                inst = INSTANCE_URN.match(str(_aspect(e, "dataPlatformInstance").get("instance") or ""))
                key = (m.group(1) if m else "?") + (f"/{inst.group(2)}" if inst else "")
                unplaced[key] = unplaced.get(key, 0) + 1
            upstreams[urn] = [
                u["dataset"] for u in _aspect(e, "upstreamLineage").get("upstreams") or [] if u.get("dataset")
            ]
    flows: dict[str, dict[str, int]] = {}
    for urn, ups in upstreams.items():
        to = where.get(urn)
        for up in ups if to else []:
            frm = where[up] if up in where else place(up)
            if frm and frm != to:
                flows.setdefault(frm, {})
                flows[frm][to] = flows[frm].get(to, 0) + 1
    return {
        "datasets": n,
        "placed": sum(1 for v in where.values() if v),
        "flows": {k: dict(sorted(v.items())) for k, v in sorted(flows.items())},
        "unplaced": dict(sorted(unplaced.items(), key=lambda kv: -kv[1])[:20]),
        "problems": problems
        or (
            []
            if claims
            else ["no system has a catalog platform: set 'Catalog platforms' on the systems in DataHub"]
        ),
    }


class Lineage:
    """Rolls DataHub's lineage up to system flows and writes them as source datahub-lineage."""

    def __init__(
        self, store, datasets: Callable[[], Iterable[dict]], *, base: str, ontology_dir: str
    ) -> None:
        self.store, self.datasets, self.base, self.ontology_dir = store, datasets, base, ontology_dir
        self.last: dict | None = None
        self._lock = threading.Lock()

    def run(self, reason: str = "requested") -> dict:
        with self._lock:  # one roll-up at a time in this copy of the service
            started = datetime.now(UTC).isoformat(timespec="seconds")
            systems = changesets.list_entities(self.store, "systems", self.base)
            out = rollup(self.datasets(), systems)
            out.update(reason=reason, at=started)
            if out["problems"]:
                out["written"] = False
                self.last = out
                return out
            if SOURCE not in P.categories(self.store):
                P.register_source(
                    self.store, SOURCE, "catalog", None, "DataHub's dataset lineage, rolled up to systems"
                )
            names = {s["id"]: s.get("name") or s["id"] for s in systems}
            items = [
                {
                    "type": "systems",
                    "op": "upsert",
                    "entity": {"id": sid, "name": names.get(sid, sid), "lineageFlowsToSystems": sorted(to)},
                }
                for sid, to in out["flows"].items()
            ]
            cs = changesets.create(
                self.store,
                source=SOURCE,
                mode="replace",
                kind="connector",
                connector="veromesh lineage roll-up",
                description=f"lineage roll-up ({reason})",
            )
            if items:
                changesets.add_items(self.store, cs["id"], items)
            report = changesets.commit(self.store, cs["id"], base=self.base, ontology_dir=self.ontology_dir)
            out.update(written=True, changeset=cs["id"], committed=report.get("status", "committed"))
            self.last = out
            log.info(
                "lineage roll-up (%s): %s flows from %s datasets",
                reason,
                sum(len(v) for v in out["flows"].values()),
                out["datasets"],
            )
            return out


class Job:
    """Runs the roll-up nightly, and after lineage changes once they have settled."""

    def __init__(self, make: Callable[[], Lineage], interval: float, debounce: float) -> None:
        self._make, self.interval, self.debounce = make, interval, debounce
        self._due: float | None = None  # when a change-triggered roll-up should run
        self._first: float | None = None  # the first change not yet rolled up
        self._next = time.monotonic() + interval
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="lineage-rollup", daemon=True)
        self.changes = 0

    def start(self) -> Job:
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def changed(self, n: int = 1) -> float:
        """Lineage changed: roll up once nothing has changed for ``debounce`` seconds. Returns
        when the roll-up is due (seconds from now)."""
        self.changes += n
        now = time.monotonic()
        if self._first is None:
            self._first = now
        # wait for quiet, but never more than ten quiet periods after the first change
        self._due = min(now + self.debounce, self._first + 10 * self.debounce)
        self._wake.set()
        return self._due - now

    def _loop(self) -> None:
        while not self._stop.is_set():
            now = time.monotonic()
            due = min(d for d in (self._due, self._next) if d is not None)
            if now < due:
                self._wake.wait(min(due - now, 60))
                self._wake.clear()
                continue
            reason = "lineage changed" if self._due is not None and now >= self._due else "nightly"
            self._due = self._first = None
            self._next = now + self.interval
            try:
                self._make().run(reason)
            except Exception:  # noqa: BLE001 — logged; the next change or night tries again
                log.exception("lineage roll-up failed")
