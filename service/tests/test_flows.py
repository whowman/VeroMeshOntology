"""System-to-system flows: observed from lineage, declared, and where they differ."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from veromesh.api import create_app
from veromesh.config import Settings

API = "/api/v1"


@pytest.fixture
def client(service):
    with TestClient(create_app(service, Settings(rdf_store="memory", auth_disabled=True))) as c:
        items = c.get(f"{API}/examples/procure-to-pay").json()["items"]
        cs = c.post(f"{API}/changesets", json={"source": "p2p"}).json()["id"]
        c.post(f"{API}/changesets/{cs}/items", json={"items": items})
        assert c.post(f"{API}/changesets/{cs}/commit").status_code == 200
        yield c


def edit(c, *changes):
    """Change fields of example entities, as the example's own source."""
    items = {
        (i["type"], i["entity"].get("id")): i for i in c.get(f"{API}/examples/procure-to-pay").json()["items"]
    }
    out = []
    for ch in changes:
        base = items[(ch["type"], ch["id"])]["entity"]
        out.append({"type": ch["type"], "op": "upsert", "entity": {**base, **ch["values"]}})
    cs = c.post(f"{API}/changesets", json={"source": "p2p", "mode": "merge"}).json()["id"]
    r = c.post(f"{API}/changesets/{cs}/items", json={"items": out})
    assert r.status_code in (200, 201), r.text
    r = c.post(f"{API}/changesets/{cs}/commit")
    assert r.status_code == 200, r.text


def flows(c, **q):
    r = c.get(f"{API}/flows", params=q)
    assert r.status_code == 200, r.text
    return r.json()


def kinds(c):
    return {
        (f["kind"], f["about"]["from"], f["about"]["to"])
        for f in c.get(f"{API}/findings").json()["findings"]
        if "flow" in f["kind"]
    }


def test_the_example_flow_is_observed_and_declared(client):
    f = flows(client)
    assert [(x["from"], x["to"], x["declared"]) for x in f["observed"]] == [("Erp", "PaymentGateway", True)]
    assert f["observed"][0]["via"][0]["from"] == "SupplierInvoices" and f["observed"][0]["via"][0][
        "sources"
    ] == ["p2p"]
    assert [(x["from"], x["to"], x["observed"]) for x in f["declared"]] == [("Erp", "PaymentGateway", True)]
    assert set(f["covered"]) == {"Erp", "PaymentGateway"} and f["mismatches"] == []
    assert kinds(client) == set()


def test_a_flow_lineage_shows_and_nothing_declares_goes_to_the_sender(client):
    edit(
        client,
        {
            "op": "upsert",
            "type": "data-products",
            "id": "SupplierPayments",
            "values": {"runsOnSystems": ["Erp", "PaymentGateway", "AgentPlatform"]},
        },
    )
    f = flows(client, system="AgentPlatform")
    assert [(x["from"], x["to"], x["declared"]) for x in f["observed"]] == [("Erp", "AgentPlatform", False)]
    m = f["mismatches"][0]
    assert (m["kind"], m["ownerRole"]) == (
        "undeclared-flow",
        "ErpPlatformLead",
    ) and "SupplierInvoices → SupplierPayments" in m["detail"]
    found = [x for x in client.get(f"{API}/findings").json()["findings"] if x["kind"] == "undeclared-flow"]
    assert found[0]["ownerRole"] == "ErpPlatformLead" and found[0]["subject"]["id"] == "Erp"


def test_a_declared_flow_lineage_contradicts_is_reported_only_where_lineage_reaches(client):
    edit(
        client,
        {
            "op": "upsert",
            "type": "systems",
            "id": "PaymentGateway",
            "values": {"sendsDataToSystems": ["Erp"]},
        },
    )
    edit(
        client,
        {
            "op": "upsert",
            "type": "systems",
            "id": "Erp",
            "values": {"sendsDataToSystems": ["PaymentGateway", "AgentPlatform"]},
        },
    )
    f = flows(client)
    by = {(x["from"], x["to"]): x["observed"] for x in f["declared"]}
    assert by == {
        ("Erp", "PaymentGateway"): True,
        ("Erp", "AgentPlatform"): None,
        ("PaymentGateway", "Erp"): False,
    }
    assert kinds(client) == {("declared-flow-not-observed", "PaymentGateway", "Erp")}


def test_a_flow_to_a_retired_system(client):
    edit(
        client,
        {"op": "upsert", "type": "systems", "id": "PaymentGateway", "values": {"lifecycle": "retired"}},
    )
    assert ("flow-with-retired-system", "Erp", "PaymentGateway") in kinds(client)


def test_the_systems_sheet_has_the_declared_flows(client):
    types = {t["type"]: t for t in client.get(f"{API}/schema").json()}
    fields = {f["key"]: f for f in types["systems"]["fields"]}
    assert (
        fields["sendsDataToSystems"]["label"] == "Sends data to systems"
        and fields["sendsDataToSystems"]["multi"]
    )
