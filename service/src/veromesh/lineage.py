"""Keeping the system flows current from DataHub (Phase 2, systems tracing).

The service rolls DataHub's dataset lineage up to flows between systems itself, using the
DataHub connection it already has (``VEROMESH_DATAHUB_GMS_URL``, ``VEROMESH_DATAHUB_TOKEN``):

Administrators turn it on and off in Administration > Lineage (``PUT /api/v1/catalog/lineage/
settings``, on the decision log); it is off until then, because the systems need their catalog
platforms first. While it is on it runs:

- **when lineage changes:** DataHub Actions (``deploy/datahub-actions``) calls
  ``POST /api/v1/catalog/lineage/changed`` whenever a dataset's upstream lineage or platform
  instance changes; the service waits for the changes to settle (``settleSeconds``, default
  two minutes, so a dbt or ingestion run that touches a thousand datasets causes one roll-up,
  not a thousand) and then rolls the lineage up;
- **every night** at ``nightlyAt`` (default 02:00, the install's time zone), in case an event
  was missed;
- **on request:** ``POST /api/v1/catalog/lineage/run`` (also while it is off).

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
from datetime import UTC, datetime, timedelta

from . import changesets, clock
from . import provenance as P

log = logging.getLogger("veromesh.lineage")

SOURCE = "datahub-lineage"
DATASET_URN = re.compile(r"^urn:li:dataset:\(urn:li:dataPlatform:([^,]+),(.+),([^,)]+)\)$")
INSTANCE_URN = re.compile(r"^urn:li:dataPlatformInstance:\(urn:li:dataPlatform:([^,]+),(.+)\)$")
WATCHED = ("upstreamLineage", "dataPlatformInstance")  # the aspects whose change matters
SETTING = "lineage"  # the administrator's settings, in the install's settings
LAST = "lineage.last"  # the last roll-up, so every copy of the service shows the same
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def defaults(settle: float = 120.0) -> dict:
    return {"enabled": False, "nightlyAt": "02:00", "settleSeconds": settle}


def check_settings(value: dict | None, settle: float = 120.0) -> dict:
    """The lineage settings, complete, with what is given checked (ValueError says what)."""
    out = defaults(settle)
    for k, v in (value or {}).items():
        if k not in out:
            raise ValueError(f"There is no lineage setting '{k}'.")
        if k == "enabled" and not isinstance(v, bool):
            raise ValueError("enabled must be true (roll up nightly and after changes) or false.")
        if k == "nightlyAt" and not (isinstance(v, str) and HHMM.match(v)):
            raise ValueError("nightlyAt must be a time of day, HH:MM (the install's time zone).")
        if k == "settleSeconds" and (
            isinstance(v, bool) or not isinstance(v, int | float) or not 5 <= v <= 3600
        ):
            raise ValueError("settleSeconds must be a number of seconds from 5 to 3600.")
        out[k] = v
    return out


def next_nightly(at: str, now: datetime | None = None) -> datetime:
    """The next time of day ``at`` (HH:MM, the install's time zone) after ``now``, in UTC."""
    now = now or datetime.now(UTC)
    local = now.astimezone(clock._zone)
    h, m = (int(x) for x in at.split(":"))
    due = local.replace(hour=h, minute=m, second=0, microsecond=0)
    if due <= local:
        due = (due + timedelta(days=1)).replace(hour=h, minute=m)
    return due.astimezone(UTC)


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


def platform_claims(systems: list[dict], instances: Iterable[dict] = ()) -> tuple[dict, list[str]]:
    """(platform, instance or None) -> the system whose datasets are there, and the problems.
    A system instance's platforms are its system's; two different systems claiming one platform
    is a problem, and its datasets are placed on neither ("")."""
    claims: dict[tuple[str, str | None], str] = {}
    problems: list[str] = []
    owners = [(s["id"], s["id"], s.get("catalogPlatforms")) for s in systems]
    owners += [
        (i["instanceOf"], f"{i['instanceOf']} (instance {i['id']})", i.get("catalogPlatforms"))
        for i in instances
        if i.get("instanceOf")
    ]
    for sid, label, raw in sorted(owners, key=lambda o: o[1]):
        for v in raw if isinstance(raw, list) else [raw] if raw else []:
            key = platform_key(v)
            if key is None:
                continue
            if key in claims and claims[key] != sid:
                problems.append(
                    f"systems {claims[key] or '(several)'} and {label} both claim catalog platform {v}"
                )
                claims[key] = ""
            else:
                claims.setdefault(key, sid)
    return claims, problems


def rollup(datasets: Iterable[dict], systems: list[dict], instances: Iterable[dict] = ()) -> dict:
    """The flows between systems that the datasets' lineage shows, and what was counted.
    Datasets on a system instance's catalog platforms count as its system's."""
    claims, problems = platform_claims(systems, instances)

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
        self,
        store,
        datasets: Callable[[], Iterable[dict]],
        *,
        base: str,
        ontology_dir: str,
        settings_store=None,
        decision_log=None,
        settle: float = 120.0,
    ) -> None:
        self.store, self.datasets, self.base, self.ontology_dir = store, datasets, base, ontology_dir
        self.settings_store, self.log, self._settle = settings_store, decision_log, settle
        self._last: dict | None = None  # without a settings store (tests)
        self._lock = threading.Lock()

    # ------------------------------------------------------------ settings

    def settings(self) -> dict:
        stored = self.settings_store.setting(SETTING) if self.settings_store is not None else None
        return {**defaults(self._settle), **(stored or {})}

    @property
    def enabled(self) -> bool:
        return self.settings()["enabled"]

    def put_settings(self, body: dict, *, by: str | None = None) -> dict:
        check_settings(body, self._settle)
        out = {**self.settings(), **(body or {})}
        if self.settings_store is None:
            raise ValueError("This install keeps no settings.")
        self.settings_store.put_setting(SETTING, out)
        if self.log is not None:
            self.log.append(
                {
                    "kind": "configuration",
                    "setting": SETTING,
                    "value": out,
                    "outcome": "changed",
                    "subject": by or "unknown",
                }
            )
        return out

    @property
    def last(self) -> dict | None:
        if self.settings_store is not None:
            return self.settings_store.setting(LAST)
        return self._last

    def _keep(self, out: dict) -> dict:
        self._last = out
        if self.settings_store is not None:
            self.settings_store.put_setting(LAST, out)
        return out

    # ------------------------------------------------------------ the roll-up

    def run(self, reason: str = "requested") -> dict:
        with self._lock:  # one roll-up at a time in this copy of the service
            started = datetime.now(UTC).isoformat(timespec="seconds")
            systems = changesets.list_entities(self.store, "systems", self.base)
            instances = changesets.list_entities(self.store, "system-instances", self.base)
            try:
                out = rollup(self.datasets(), systems, instances)
            except Exception as e:
                self._keep({"reason": reason, "at": started, "written": False, "error": str(e)})
                raise
            out.update(reason=reason, at=started)
            if out["problems"]:
                out["written"] = False
                return self._keep(out)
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
            self._keep(out)
            log.info(
                "lineage roll-up (%s): %s flows from %s datasets",
                reason,
                sum(len(v) for v in out["flows"].values()),
                out["datasets"],
            )
            return out


class Job:
    """Runs the roll-up nightly, and after lineage changes once they have settled, while an
    administrator has it on (changes reported while it is off are not kept). The run time and
    the settle time are read from the settings each time, so a change applies at once."""

    def __init__(self, make: Callable[[], Lineage]) -> None:
        self._make = make
        self._due: float | None = None  # when a change-triggered roll-up should run
        self._first: float | None = None  # the first change not yet rolled up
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
        """Lineage changed: roll up once nothing has changed for the settle time. Returns
        when the roll-up is due (seconds from now)."""
        settle = float(self._make().settings()["settleSeconds"])
        self.changes += n
        now = time.monotonic()
        if self._first is None:
            self._first = now
        # wait for quiet, but never more than ten quiet periods after the first change
        self._due = min(now + settle, self._first + 10 * settle)
        self._wake.set()
        return self._due - now

    def _loop(self) -> None:
        nightly = None  # the next nightly run (UTC), worked out again when the setting changes
        at = None
        while not self._stop.is_set():
            try:
                lin = self._make()
                s = lin.settings()
            except Exception:  # noqa: BLE001 — the service is not ready yet
                self._wake.wait(5)
                self._wake.clear()
                continue
            if s["nightlyAt"] != at:
                at, nightly = s["nightlyAt"], next_nightly(s["nightlyAt"])
            now_wall, now = datetime.now(UTC), time.monotonic()
            night_due = now_wall >= nightly
            change_due = self._due is not None and now >= self._due
            if not (night_due or change_due):
                waits = [(nightly - now_wall).total_seconds()] + ([self._due - now] if self._due else [])
                self._wake.wait(max(0.05, min(min(waits), 60)))
                self._wake.clear()
                continue
            reason = "lineage changed" if change_due else "nightly"
            if change_due:
                self._due = self._first = None
            if night_due:
                nightly = next_nightly(at, now_wall)
            try:
                if s["enabled"]:
                    lin.run(reason)
            except Exception:  # noqa: BLE001 — logged; the next change or night tries again
                log.exception("lineage roll-up failed")
