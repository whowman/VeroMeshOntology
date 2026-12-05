"""How systems relate to data (issue #146) and the relationships VeroMesh infers (issue #143): the
KPI triangle, a KPI's department through its owner role, and the systems a change to a data
element reaches."""

from __future__ import annotations

import test_decide
from test_decide import API

ctx = test_decide.ctx  # the procure-to-pay example in source p2p, sign-in off


def merge(client, source: str, items: list[dict]) -> None:
    cs = client.post(f"{API}/changesets", json={"source": source, "mode": "merge"}).json()["id"]
    r = client.post(f"{API}/changesets/{cs}/items", json={"items": items})
    assert r.status_code == 200, r.text
    r = client.post(f"{API}/changesets/{cs}/commit")
    assert r.status_code == 200, r.text


def system(client, sid: str, **fields) -> dict:
    s = client.get(f"{API}/systems/{sid}").json()
    return {"type": "systems", "op": "upsert", "entity": {"id": sid, "name": s["name"], **fields}}


def finance_controller(client) -> None:
    people = client.get(f"{API}/people").json()
    people = people["items"] if isinstance(people, dict) else people
    holder = next(p for p in people if "Controller" in (p.get("rolesFilled") or []))
    merge(
        client,
        "hr",
        [
            {
                "type": "people",
                "op": "upsert",
                "entity": {"id": holder["id"], "name": holder["name"], "department": "Finance"},
            }
        ],
    )


def test_the_catalog_infers_where_an_element_is_held_and_owners_state_the_rest(ctx):
    client, _, _ = ctx
    # Once the ERP says its datasets are on the sap platform, the column binding shows it holding
    # the bank account, before anyone states anything.
    merge(client, "cmdb", [system(client, "Erp", catalogPlatforms=["sap"])])
    rows = client.get(f"{API}/data-elements/SupplierBankAccount/systems").json()
    erp = next(r for r in rows if r["system"] == "Erp")
    assert erp["inferred"] and erp["kinds"] == ["holds"] and "erp.lfbk" in erp["via"]
    got = client.get(f"{API}/inferred/data-elements/SupplierBankAccount").json()
    assert {"Held in system"} <= {r["relation"] for r in got}

    # The ERP's owner states it creates the element; the gateway consumes it.
    merge(
        client,
        "cmdb",
        [
            system(client, "Erp", createsDataElements=["SupplierBankAccount"]),
            system(client, "PaymentGateway", consumesDataElements=["SupplierBankAccount"]),
        ],
    )
    rows = {r["system"]: r for r in client.get(f"{API}/data-elements/SupplierBankAccount/systems").json()}
    assert rows["Erp"]["kinds"] == ["creates"] and not rows["Erp"]["inferred"]
    assert rows["PaymentGateway"]["kinds"] == ["consumes"]
    back = client.get(f"{API}/systems/PaymentGateway/data-elements").json()
    assert [r["element"] for r in back] == ["SupplierBankAccount"]
    assert client.get(f"{API}/systems/Nope/data-elements").status_code == 404


def test_systems_that_disagree_about_where_data_is_created_are_findings(ctx):
    client, _, _ = ctx

    def kinds() -> set[str]:
        got = client.get(f"{API}/findings", params={"ownerRole": "Controller"}).json()["findings"]
        return {f["kind"] for f in got if (f.get("subject") or {}).get("id") == "SupplierBankAccount"}

    # A critical element no system creates.
    assert "element-created-nowhere" in kinds()
    merge(
        client,
        "cmdb",
        [
            system(client, "PaymentGateway", createsDataElements=["SupplierBankAccount"]),
            system(client, "AgentPlatform", createsDataElements=["SupplierBankAccount"]),
        ],
    )
    got = kinds()
    assert "element-created-nowhere" not in got
    # Two creators, and the authoritative source (the ERP) neither creates nor manages it.
    assert {"element-created-twice", "source-not-creator"} <= got
    f = next(
        f for f in client.get(f"{API}/findings").json()["findings"] if f["kind"] == "element-created-twice"
    )
    assert f["ownerRole"] == "Controller"


def test_the_kpi_triangle_infers_department_and_capability(ctx):
    client, _, _ = ctx
    rows = {r["kpi"]: r for r in client.get(f"{API}/inferred/kpi-triangle").json()}
    # Capability through the objective it measures; no department until someone has one.
    dup = rows["DuplicatePaymentRate"]
    assert [c["id"] for c in dup["capabilities"]] == ["AccountsPayable"]
    assert dup["capabilities"][0]["inferred"] and "Pay" in dup["capabilities"][0]["via"]
    assert dup["department"] is None and not dup["complete"]

    finance_controller(client)
    dup = {r["kpi"]: r for r in client.get(f"{API}/inferred/kpi-triangle").json()}["DuplicatePaymentRate"]
    assert dup["department"]["value"] == "Finance" and dup["department"]["inferred"] and dup["complete"]
    panel = client.get(f"{API}/inferred/kpis/DuplicatePaymentRate").json()
    assert {(r["relation"], r["value"]) for r in panel} >= {("Department", "Finance")}
    assert any(r["relation"] == "Capability measured" and r["id"] == "AccountsPayable" for r in panel)

    # A stated capability replaces the inferred one.
    kpi = client.get(f"{API}/kpis/DuplicatePaymentRate").json()
    kpi = {
        k: v
        for k, v in kpi.items()
        if k in ("id", "name", "definition", "unit", "ownerRole", "computedFromDataProducts")
    }
    merge(
        client,
        "p2p",
        [
            {
                "type": "kpis",
                "op": "upsert",
                "entity": {
                    **kpi,
                    "healthOfCapabilities": ["AccountsPayable"],
                    "healthThreshold": 0.5,
                    "betterWhen": "lower",
                },
            }
        ],
    )
    dup = {r["kpi"]: r for r in client.get(f"{API}/inferred/kpi-triangle").json()}["DuplicatePaymentRate"]
    assert dup["capabilities"][0]["inferred"] is False
    assert client.get(f"{API}/inferred/kpis/Nope").status_code == 404


def test_a_change_to_an_element_reaches_the_systems_that_use_it(ctx):
    client, _, _ = ctx
    merge(
        client,
        "cmdb",
        [
            system(client, "Erp", catalogPlatforms=["sap"]),
            system(client, "PaymentGateway", consumesDataElements=["SupplierBankAccount"]),
        ],
    )
    plan = client.post(
        f"{API}/changes/preview",
        json={
            "dataProduct": "SupplierInvoices",
            "summary": "Bank account becomes IBAN only",
            "breaking": True,
            "person": "DanaExample",
            "elements": ["SupplierBankAccount"],
        },
    ).json()
    systems = (
        {s["id"]: s for s in plan["impact"]["systems"]}
        if "impact" in plan
        else {s["id"]: s for s in plan["systems"]}
    )
    assert systems["PaymentGateway"]["uses"] == ["consumes"]
    assert systems["PaymentGateway"]["certainty"] == "likely"  # stated but not yet attested
    assert systems["Erp"]["uses"] == ["holds"] and systems["Erp"]["certainty"] == "likely"
