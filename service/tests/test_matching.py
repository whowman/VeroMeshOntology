"""System instances and entity matching, version 1 (Phase 2)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from veromesh import lineage as L
from veromesh import matching as M
from veromesh.api import create_app
from veromesh.config import Settings

API = "/api/v1"


@pytest.fixture
def client(service):
    with TestClient(create_app(service, Settings(rdf_store="memory", auth_disabled=True))) as c:
        for name, cat in (("cmdb", "cmdb"), ("leanix", "ea"), ("halo", "cmdb"), ("owners", "spreadsheet")):
            assert c.put(f"{API}/sources/{name}", json={"category": cat}).status_code == 200
        yield c


def load(c, source, items, mode="replace", status=200):
    cs = c.post(f"{API}/changesets", json={"source": source, "mode": mode}).json()["id"]
    r = c.post(f"{API}/changesets/{cs}/items", json={"items": items})
    assert r.status_code in (200, 201), r.text
    r = c.post(f"{API}/changesets/{cs}/commit")
    assert r.status_code == status, r.text
    return r.json()


def system(rid, name, **more):
    return {"type": "systems", "op": "upsert", "entity": {"id": rid, "name": name, **more}}


def cmdb(c):
    return load(
        c,
        "cmdb",
        [
            system("APM0001", "Oracle Fusion ERP", cmdbId="sys-erp", criticality="critical"),
            system("APM0002", "Bank Payment Gateway", cmdbId="sys-pay"),
            system("APM0003", "Workday HCM", cmdbId="sys-hr"),
        ],
    )


def ids(c, type_="systems"):
    return sorted(e["id"] for e in c.get(f"{API}/{type_}").json())


def test_names_are_compared_normalized():
    assert M.normalize("The Oracle Fusion ERP (Prod) System") == "oracle fusion erp prod"
    assert M.normalize("Procure & Pay Platform") == "procure and pay"
    assert M.similarity("Oracle Fusion ERP", "ORACLE-FUSION ERP") == 1.0
    assert M.similarity("Oracle Fusion ERP", "Oracle Fusion Cloud ERP") >= M.SIMILAR
    assert M.similarity("Oracle Fusion ERP", "Workday HCM") < 0.5


def test_a_system_another_source_names_the_same_is_one_system(client):
    cmdb(client)
    report = load(
        client,
        "leanix",
        [
            system("lx-1", "oracle fusion ERP application"),  # the same name, normalized
            system("lx-2", "Expense Tool"),  # new
            {
                "type": "capabilities",
                "op": "upsert",
                "entity": {"id": "PayInvoices", "name": "Pay invoices", "supportedBySystems": ["lx-1"]},
            },
        ],
    )
    assert [(m["from"], m["to"], m["how"]) for m in report["matched"]] == [("lx-1", "APM0001", "name")]
    assert ids(client) == ["APM0001", "APM0002", "APM0003", "lx-2"]
    cap = client.get(f"{API}/capabilities/PayInvoices").json()
    assert cap["supportedBySystems"] == ["APM0001"]
    # The CMDB decides the systems domain: its name wins; LeanIX's is evidence.
    erp = client.get(f"{API}/systems/APM0001").json()
    assert erp["name"] == "Oracle Fusion ERP" and erp["criticality"] == "critical"
    # The next load from LeanIX matches at once, through the alias.
    again = load(
        client, "leanix", [system("lx-1", "Oracle Fusion ERP application"), system("lx-2", "Expense Tool")]
    )
    assert "matched" not in again and ids(client) == ["APM0001", "APM0002", "APM0003", "lx-2"]
    aliases = client.get(f"{API}/matching").json()["aliases"]
    assert [(a["alias"], a["canonical"], a["how"]) for a in aliases] == [("lx-1", "APM0001", "name")]


def test_the_same_cmdb_id_matches_whatever_the_name(client):
    cmdb(client)
    report = load(client, "halo", [system("HALO-17", "Payments (bank)", cmdbId="sys-pay")])
    assert [(m["to"], m["how"]) for m in report["matched"]] == [("APM0002", "CMDB ID")]
    assert ids(client) == ["APM0001", "APM0002", "APM0003"]


def test_a_source_that_writes_two_systems_means_two(client):
    load(client, "owners", [system("Reporting1", "Reporting"), system("Reporting2", "Reporting")])
    assert ids(client) == ["Reporting1", "Reporting2"]
    # ...and a third source naming "Reporting" matches neither, since two are held.
    report = load(client, "leanix", [system("lx-9", "Reporting")])
    assert "matched" not in report and "lx-9" in ids(client)


def test_similar_systems_are_for_a_steward_to_decide(client):
    cmdb(client)
    load(
        client,
        "leanix",
        [
            system("lx-1", "Oracle Fusion Cloud ERP", sendsDataToSystems=["lx-3"]),
            system("lx-3", "Bank Payment Gateway Service"),  # matches APM0002 by name at once
        ],
    )
    load(
        client,
        "owners",
        [
            {
                "type": "processes",
                "op": "upsert",
                "entity": {"id": "ApproveInvoices", "name": "Approve invoices", "runsOnSystems": ["lx-1"]},
            }
        ],
    )
    over = client.get(f"{API}/matching").json()
    [cand] = over["candidates"]
    assert (cand["a"]["id"], cand["b"]["id"]) == ("APM0001", "lx-1") and cand["similarity"] >= M.SIMILAR
    found = [f for f in client.get(f"{API}/findings").json()["findings"] if f["kind"] == "possible-duplicate"]
    assert len(found) == 1 and "may be the same" in found[0]["detail"]

    r = client.post(
        f"{API}/matching/decisions",
        json={"type": "systems", "a": "APM0001", "b": "lx-1", "verdict": "same", "keep": "APM0001"},
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["kept"] == "APM0001" and [w["source"] for w in out["rewritten"]] == ["owners", "leanix"]
    assert ids(client) == ["APM0001", "APM0002", "APM0003"]
    assert client.get(f"{API}/processes/ApproveInvoices").json()["runsOnSystems"] == ["APM0001"]
    erp = client.get(f"{API}/systems/APM0001").json()
    assert erp["sendsDataToSystems"] == ["APM0002"]  # LeanIX's declared flow, now on the kept system
    assert client.get(f"{API}/matching").json()["candidates"] == []
    assert not [
        f for f in client.get(f"{API}/findings").json()["findings"] if f["kind"] == "possible-duplicate"
    ]
    # LeanIX loads again with its own IDs: they match through the aliases.
    load(
        client,
        "leanix",
        [system("lx-1", "Oracle Fusion Cloud ERP"), system("lx-3", "Bank Payment Gateway Service")],
    )
    assert ids(client) == ["APM0001", "APM0002", "APM0003"]


def test_a_pair_decided_different_stays_two(client):
    cmdb(client)
    load(client, "leanix", [system("lx-1", "Oracle Fusion Cloud ERP")])
    r = client.post(
        f"{API}/matching/decisions",
        json={"type": "systems", "a": "APM0001", "b": "lx-1", "verdict": "different"},
    )
    assert r.status_code == 200, r.text
    over = client.get(f"{API}/matching").json()
    assert over["candidates"] == [] and over["different"] == [
        {"type": "systems", "a": "APM0001", "b": "lx-1"}
    ]
    bad = client.post(
        f"{API}/matching/decisions", json={"type": "systems", "a": "APM0001", "b": "nope", "verdict": "same"}
    )
    assert bad.status_code == 404
    bad = client.post(
        f"{API}/matching/decisions", json={"type": "people", "a": "x", "b": "y", "verdict": "same"}
    )
    assert bad.status_code == 422


def test_a_system_has_instances_with_their_own_owners_and_platforms(client):
    cmdb(client)
    load(
        client,
        "owners",
        [
            {"type": "roles", "op": "upsert", "entity": {"id": "FusionTestLead", "name": "Fusion test lead"}},
            {
                "type": "system-instances",
                "op": "upsert",
                "entity": {
                    "id": "FusionProd",
                    "name": "Oracle Fusion production",
                    "instanceOf": "APM0001",
                    "environment": "production",
                    "catalogPlatforms": ["oracle/fusion_prod"],
                },
            },
            {
                "type": "system-instances",
                "op": "upsert",
                "entity": {
                    "id": "FusionTest",
                    "name": "Oracle Fusion test",
                    "instanceOf": "APM0001",
                    "environment": "test",
                    "technicalOwner": "FusionTestLead",
                    "criticality": "low",
                    "catalogPlatforms": ["oracle/fusion_test"],
                },
            },
        ],
    )
    inst = {i["id"]: i for i in client.get(f"{API}/system-instances").json()}
    assert (
        inst["FusionTest"]["instanceOf"] == "APM0001"
        and inst["FusionTest"]["technicalOwner"] == "FusionTestLead"
    )
    bad = load(
        client,
        "owners",
        [
            {
                "type": "system-instances",
                "op": "upsert",
                "entity": {"id": "X", "name": "X", "environment": "staging"},
            }
        ],
        mode="merge",
        status=409,
    )
    assert bad["detail"]


def ds(platform, name, instance=None, upstreams=()):
    urn = f"urn:li:dataset:(urn:li:dataPlatform:{platform},{name},PROD)"
    e = {"urn": urn, "upstreamLineage": {"value": {"upstreams": [{"dataset": u} for u in upstreams]}}}
    if instance:
        e["dataPlatformInstance"] = {
            "value": {"instance": f"urn:li:dataPlatformInstance:(urn:li:dataPlatform:{platform},{instance})"}
        }
    return e


def test_an_instance_s_datasets_count_as_its_system_s():
    systems = [{"id": "Erp"}, {"id": "Lake", "catalogPlatforms": ["databricks"]}]
    instances = [
        {"id": "ErpProd", "instanceOf": "Erp", "catalogPlatforms": ["oracle/fusion_prod"]},
        {"id": "ErpTest", "instanceOf": "Erp", "catalogPlatforms": ["oracle/fusion_test"]},
    ]
    prod = ds("oracle", "ap.invoices", "fusion_prod")
    out = L.rollup(
        [
            prod,
            ds("oracle", "ap.invoices_copy", "fusion_test", [prod["urn"]]),
            ds("databricks", "bronze.ap", upstreams=[prod["urn"]]),
        ],
        systems,
        instances,
    )
    assert out["flows"] == {"Erp": {"Lake": 1}} and out["problems"] == []  # prod to test stays inside the ERP
    clash = L.rollup(
        [],
        systems,
        [{"id": "Other", "instanceOf": "Lake", "catalogPlatforms": ["oracle/fusion_prod"]}, *instances],
    )
    assert "both claim catalog platform oracle/fusion_prod" in clash["problems"][0]
