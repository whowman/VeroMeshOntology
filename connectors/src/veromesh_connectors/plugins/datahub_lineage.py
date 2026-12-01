"""DataHub dataset lineage, rolled up to flows between systems (Phase 2, systems tracing).

Reads every dataset in DataHub with its upstream lineage and its platform (and platform
instance), through DataHub's OpenAPI v3 (``GET /openapi/v3/entity/dataset`` with the
``upstreamLineage`` and ``dataPlatformInstance`` aspects, scrolled in pages), places each
dataset on a VeroMesh system by the system's **catalog platforms** (a platform such as
``oracle``, a platform and instance such as ``oracle/fusion_prod``, or their URNs; the most
specific match wins), and writes, for each system, the systems the lineage shows it sending
data to (``lineageFlowsToSystems``): an observed flow wherever a dataset on one system has an
upstream on another.

Only the system-level roll-up is written, not the datasets, so a catalog of 100,000
datasets becomes a few dozen facts. Datasets on platforms no system claims are counted and
named in the summary; they are not invented as systems. Run it after the catalog's lineage
changes (nightly, or from DataHub Actions on lineage change events); each run replaces the
previous roll-up (source ``datahub-lineage``, category ``catalog``), so a flow that stops
appearing in lineage stops being observed.

Sign-in: a DataHub personal access token or a service account's token (``DATAHUB_TOKEN``)
with read access to datasets.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from ..core import BatchConnector, Item, Record
from ..core.source import SourceApi
from .servicenow import _now

DATASETS = "/openapi/v3/entity/dataset"
ASPECTS = ["upstreamLineage", "dataPlatformInstance"]
DATASET_URN = re.compile(r"^urn:li:dataset:\(urn:li:dataPlatform:([^,]+),(.+),([^,)]+)\)$")
INSTANCE_URN = re.compile(r"^urn:li:dataPlatformInstance:\(urn:li:dataPlatform:([^,]+),(.+)\)$")


def _platform_key(value: str) -> tuple[str, str | None] | None:
    """A catalog platform as written on a system -> (platform, instance or None)."""
    v = value.strip()
    if not v:
        return None
    if m := INSTANCE_URN.match(v):
        return m.group(1).lower(), m.group(2).lower()
    if v.startswith("urn:li:dataPlatform:"):
        return v.removeprefix("urn:li:dataPlatform:").lower(), None
    platform, sep, instance = v.partition("/")
    return platform.lower(), (instance.lower() if sep and instance else None)


class DataHubClient:
    def __init__(self, api: SourceApi, count: int = 500) -> None:
        self.api, self.count = api, count

    def datasets(self) -> Iterable[dict]:
        scroll = None
        while True:
            params: dict = {"count": self.count, "aspects": ASPECTS, "systemMetadata": "false"}
            if scroll:
                params["scrollId"] = scroll
            page = self.api.get(DATASETS, params)
            yield from page.get("entities") or []
            scroll = page.get("scrollId")
            if not scroll or not page.get("entities"):
                return


def _aspect(entity: dict, name: str) -> dict:
    a = entity.get(name) or {}
    return a.get("value", a) if isinstance(a, dict) else {}


class DataHubLineageConnector(BatchConnector):
    name = "datahub-lineage"
    kind = "connector"

    def __init__(
        self, client: DataHubClient, *, systems: list[dict] | None = None, instances: list[dict] | None = None
    ) -> None:
        super().__init__()
        self.client = client
        self.systems = {s["id"]: s for s in systems or [] if s.get("id")}
        # (platform, instance or None) -> system ID; an instance is more specific than a platform.
        # A system instance's platforms (its production or test environment) are its system's.
        self.claims: dict[tuple[str, str | None], str] = {}
        owners = [(sid, sid, s.get("catalogPlatforms")) for sid, s in self.systems.items()]
        owners += [
            (i["instanceOf"], f"{i['instanceOf']} (instance {i['id']})", i.get("catalogPlatforms"))
            for i in instances or []
            if i.get("instanceOf") in self.systems
        ]
        for sid, label, raw in sorted(owners, key=lambda o: o[1]):
            for v in raw if isinstance(raw, list) else [raw] if raw else []:
                key = _platform_key(str(v))
                if key is None:
                    continue
                if key in self.claims and self.claims[key] != sid:
                    self.problems.append(
                        f"Systems {self.claims[key] or '(several)'} and {label} both claim catalog platform {v}: "
                        "datasets on it are placed on neither until one is removed"
                    )
                    self.claims[key] = ""
                else:
                    self.claims.setdefault(key, sid)
        self.datasets = 0
        self.placed = 0
        self.unplaced: dict[str, int] = {}  # platform[/instance] -> datasets on no system
        self.flows: dict[str, dict[str, int]] = {}  # system -> system -> dataset edges

    def describe(self) -> str:
        n = sum(len(v) for v in self.flows.values())
        note = ""
        if self.unplaced:
            top = sorted(self.unplaced.items(), key=lambda kv: -kv[1])[:5]
            note = "; datasets on platforms no system claims: " + ", ".join(f"{k} ({c})" for k, c in top)
        return (
            f"DataHub lineage: {self.datasets} datasets, {self.placed} placed on systems, "
            f"{n} flows between systems{note}"
        )

    def fingerprint(self) -> str | None:
        return "datahub-lineage"

    def _place(self, urn: str, entity: dict | None = None) -> str | None:
        """The system a dataset is on: its platform instance (from the dataPlatformInstance
        aspect) if a system claims it, else its platform."""
        m = DATASET_URN.match(urn)
        if not m:
            return None
        platform, instance = m.group(1).lower(), None
        dpi = _aspect(entity, "dataPlatformInstance") if entity else {}
        if im := INSTANCE_URN.match(str(dpi.get("instance") or "")):
            platform, instance = im.group(1).lower(), im.group(2).lower()
        for key in ([(platform, instance)] if instance else []) + [(platform, None)]:
            if key in self.claims:
                return self.claims[key] or None  # "" when two systems claim it
        return None

    def read(self, schema: list[dict]) -> Iterable[Record]:
        if not self.claims:
            self.problems.append(
                "No system has a catalog platform: set 'Catalog platforms' on the systems whose datasets are "
                "in DataHub (e.g. oracle, or oracle/fusion_prod) first"
            )
            return
        where: dict[str, str | None] = {}
        upstreams: dict[str, list[str]] = {}
        for e in self.client.datasets():
            urn = e.get("urn") or ""
            self.datasets += 1
            sid = self._place(urn, e)
            where[urn] = sid
            if sid:
                self.placed += 1
            else:
                m = DATASET_URN.match(urn)
                dpi = _aspect(e, "dataPlatformInstance")
                inst = INSTANCE_URN.match(str(dpi.get("instance") or ""))
                key = (m.group(1) if m else "?") + (f"/{inst.group(2)}" if inst else "")
                self.unplaced[key] = self.unplaced.get(key, 0) + 1
            ups = [u.get("dataset") for u in _aspect(e, "upstreamLineage").get("upstreams") or []]
            upstreams[urn] = [u for u in ups if u]
        for urn, ups in upstreams.items():
            to = where.get(urn)
            if not to:
                continue
            for up in ups:
                frm = where[up] if up in where else self._place(up)
                if frm and frm != to:
                    self.flows.setdefault(frm, {})
                    self.flows[frm][to] = self.flows[frm].get(to, 0) + 1
        for sid in sorted(self.flows):
            yield Record(ref=f"system {sid}", data={"id": sid}, type="systems")

    def map(self, record: Record, schema: list[dict]) -> list[Item]:
        sid = record.data["id"]
        s = self.systems[sid]
        entity = {"id": sid, "name": s.get("name") or sid, "lineageFlowsToSystems": sorted(self.flows[sid])}
        return [Item(type="systems", entity=entity, ref=record.ref, observed_at=_now())]
