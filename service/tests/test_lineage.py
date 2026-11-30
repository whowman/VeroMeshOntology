"""DataHub's lineage rolled up to system flows by the service, nightly and after changes."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from veromesh import lineage as L
from veromesh.api import create_app
from veromesh.config import Settings

API = "/api/v1"


def ds(platform, name, instance=None, upstreams=()):
    e = {
        "urn": urn(platform, name),
        "upstreamLineage": {"value": {"upstreams": [{"dataset": u} for u in upstreams]}},
    }
    if instance:
        e["dataPlatformInstance"] = {
            "value": {"instance": f"urn:li:dataPlatformInstance:(urn:li:dataPlatform:{platform},{instance})"}
        }
    return e


def urn(platform, name):
    return f"urn:li:dataset:(urn:li:dataPlatform:{platform},{name},PROD)"


INVOICES = urn("oracle", "fusion.ap.invoices")
LAKE = urn("databricks", "lake.bronze.ap_invoices")


class Catalog:
    """The service's DataHub connection, as far as the roll-up uses it."""

    def __init__(self, datasets):
        self.datasets = datasets
        self.reads = 0

    def datasets_with_lineage(self, page_size=500):
        self.reads += 1
        yield from self.datasets


@pytest.fixture
def app(service):
    catalog = Catalog(
        [
            ds("oracle", "fusion.ap.invoices", instance="fusion_prod"),
            ds("databricks", "lake.bronze.ap_invoices", upstreams=[INVOICES]),
            ds("kafka", "events", upstreams=[LAKE]),
        ]
    )
    service.datahub = catalog
    settings = Settings(rdf_store="memory", auth_disabled=True, lineage_debounce_s=0.3)
    a = create_app(service, settings)
    with TestClient(a) as c:
        cs = c.post(f"{API}/changesets", json={"source": "cmdb"}).json()["id"]
        systems = [
            {"id": "ERP", "name": "Oracle Fusion ERP", "catalogPlatforms": ["oracle/fusion_prod"]},
            {
                "id": "LAKE",
                "name": "Lakehouse",
                "catalogPlatforms": ["databricks"],
                "sendsDataToSystems": ["ERP"],
            },
        ]
        c.post(
            f"{API}/changesets/{cs}/items",
            json={"items": [{"type": "systems", "op": "upsert", "entity": s} for s in systems]},
        )
        assert c.post(f"{API}/changesets/{cs}/commit").status_code == 200
        assert c.put(f"{API}/catalog/lineage/settings", json={"enabled": True}).json()["enabled"] is True
        yield c, catalog


def test_a_roll_up_writes_the_flows_and_says_what_it_found(app):
    c, _ = app
    out = c.post(f"{API}/catalog/lineage/run").json()
    assert out["written"] and out["flows"] == {"ERP": {"LAKE": 1}} and out["unplaced"] == {"kafka": 1}
    assert (out["datasets"], out["placed"], out["reason"]) == (3, 2, "requested")
    flows = c.get(f"{API}/flows").json()
    assert [(f["from"], f["to"], f["declared"]) for f in flows["observed"]] == [("ERP", "LAKE", False)]
    kinds = {(m["kind"], m["from"], m["to"]) for m in flows["mismatches"]}
    assert kinds == {("undeclared-flow", "ERP", "LAKE"), ("declared-flow-not-observed", "LAKE", "ERP")}
    status = c.get(f"{API}/catalog/lineage").json()
    assert status["enabled"] and status["job"] and status["last"]["flows"] == {"ERP": {"LAKE": 1}}
    assert "datahub-lineage" in str(c.get(f"{API}/sources").json())


def test_lineage_changes_are_rolled_up_once_they_settle(app):
    c, catalog = app
    for _ in range(3):  # a burst of changes: one roll-up
        r = c.post(f"{API}/catalog/lineage/changed", json={"urns": [LAKE, INVOICES]})
        assert r.status_code == 202 and r.json()["rollUpInSeconds"] >= 0
    assert catalog.reads == 0
    for _ in range(50):
        time.sleep(0.1)
        if catalog.reads:
            break
    time.sleep(0.5)
    assert catalog.reads == 1
    last = c.get(f"{API}/catalog/lineage").json()
    assert last["changesSeen"] == 6 and last["last"]["reason"] == "lineage changed"


def test_a_flow_that_leaves_the_lineage_stops_being_observed(app):
    c, catalog = app
    c.post(f"{API}/catalog/lineage/run")
    catalog.datasets = [
        ds("oracle", "fusion.ap.invoices", instance="fusion_prod"),
        ds("databricks", "lake.bronze.ap_invoices"),
    ]
    assert c.post(f"{API}/catalog/lineage/run").json()["flows"] == {}
    assert c.get(f"{API}/flows").json()["observed"] == []


def test_without_catalog_platforms_nothing_is_written(service):
    service.datahub = Catalog([ds("oracle", "x.y.z")])
    with TestClient(create_app(service, Settings(rdf_store="memory", auth_disabled=True))) as c:
        out = c.post(f"{API}/catalog/lineage/run").json()  # a run on request works while it is off
        assert not out["written"] and "Catalog platforms" in out["problems"][0]
        assert c.get(f"{API}/catalog/lineage").json()["last"]["problems"] == out["problems"]


def test_it_is_off_until_an_administrator_turns_it_on(app):
    c, catalog = app
    assert c.put(f"{API}/catalog/lineage/settings", json={"enabled": False}).json()["enabled"] is False
    r = c.post(f"{API}/catalog/lineage/changed", json={"urns": [LAKE]})
    assert r.status_code == 202 and "Administration > Lineage" in r.json()["ignored"]
    time.sleep(0.6)
    assert catalog.reads == 0 and c.get(f"{API}/catalog/lineage").json()["changesSeen"] == 0
    assert c.put(f"{API}/catalog/lineage/settings", json={"enabled": "yes"}).status_code == 422
    assert c.put(f"{API}/catalog/lineage/settings", json={"interval": 5}).status_code == 422
    assert c.get(f"{API}/catalog/lineage").json()["nextNightly"] is None
    changes = [
        e
        for e in c.get(f"{API}/decisions", params={"kind": "configuration"}).json()
        if e.get("setting") == "lineage"
    ]
    assert [e["value"]["enabled"] for e in changes][-2:] == [True, False]


def test_a_failed_read_is_shown(app):
    c, catalog = app

    def down(page_size=500):
        raise ConnectionError("DataHub unreachable")

    catalog.datasets_with_lineage = down
    r = c.post(f"{API}/catalog/lineage/run")
    assert r.status_code == 502 and "DataHub unreachable" in r.json()["detail"]
    assert c.get(f"{API}/catalog/lineage").json()["last"]["error"] == "DataHub unreachable"


def test_two_systems_claiming_one_platform_are_a_problem():
    out = L.rollup(
        [ds("databricks", "a")],
        [
            {"id": "A", "catalogPlatforms": ["databricks"]},
            {"id": "B", "catalogPlatforms": "urn:li:dataPlatform:databricks"},
        ],
    )
    assert out["problems"] == ["systems A and B both claim catalog platform urn:li:dataPlatform:databricks"]
    assert out["placed"] == 0


def test_administration_has_a_lineage_tab(app):
    c, _ = app
    page = c.get("/admin/").text
    assert 'data-tab="lineage"' in page and 'id="lineage-form"' in page and 'id="l-run"' in page
    js = c.get("/admin/app.js").text
    assert "/api/v1/catalog/lineage/settings" in js and "lineage: showLineage" in js


def test_the_nightly_time_and_the_settle_time_are_set_in_administration(app):
    c, catalog = app
    for bad in ({"nightlyAt": "25:00"}, {"nightlyAt": "2am"}, {"settleSeconds": 1}, {"settleSeconds": "60"}):
        assert c.put(f"{API}/catalog/lineage/settings", json=bad).status_code == 422, bad
    s = c.put(f"{API}/catalog/lineage/settings", json={"nightlyAt": "03:30", "settleSeconds": 60}).json()
    assert s == {"enabled": True, "nightlyAt": "03:30", "settleSeconds": 60}
    status = c.get(f"{API}/catalog/lineage").json()
    assert status["timeZone"] == "UTC" and status["nextNightly"].endswith("T03:30+00:00")
    r = c.post(f"{API}/catalog/lineage/changed", json={"urns": [LAKE]}).json()
    assert 55 <= r["rollUpInSeconds"] <= 60  # the new settle time applies at once
    changes = [
        e
        for e in c.get(f"{API}/decisions", params={"kind": "configuration"}).json()
        if e.get("setting") == "lineage"
    ]
    assert changes[-1]["value"]["nightlyAt"] == "03:30"


def test_the_nightly_run_is_at_that_time_in_the_install_time_zone():
    from datetime import UTC, datetime

    from veromesh import clock

    try:
        clock.configure("America/New_York")
        at = datetime(2026, 11, 30, 6, 0, tzinfo=UTC)  # 01:00 in New York
        assert L.next_nightly("02:00", at) == datetime(2026, 11, 30, 7, 0, tzinfo=UTC)
        assert L.next_nightly("00:30", at) == datetime(2026, 12, 1, 5, 30, tzinfo=UTC)
        # across the change to summer time (8 March 2026): 04:00 EDT
        spring = datetime(2026, 3, 7, 12, 0, tzinfo=UTC)
        assert L.next_nightly("04:00", spring) == datetime(2026, 3, 8, 8, 0, tzinfo=UTC)
    finally:
        clock.configure("UTC")
