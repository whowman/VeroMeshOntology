"""Schema changes wait for the data product owner (issue #145), and change impact marks what is
certain and what only likely (issue #144)."""

from __future__ import annotations

import test_decide
from test_contracts import CONTRACT
from test_decide import API

ctx = test_decide.ctx  # the procure-to-pay example in source p2p, sign-in off
FIELD = "supplier-invoices-contract.invoices.supplier_iban"


def load(client, body: bytes = CONTRACT) -> None:
    r = client.post(f"{API}/import/contracts", params={"source": "contracts"}, content=body)
    assert r.status_code == 200, r.text
    assert client.post(f"{API}/changesets/{r.json()['changeset']}/commit").status_code == 200


def test_a_schema_change_waits_for_the_data_product_owner(ctx):
    client, log, _ = ctx
    load(client)  # a new contract is not a change: in force at once
    assert client.get(f"{API}/contract-fields/{FIELD}").json()["logicalType"] == "string"
    assert client.get(f"{API}/proposals").json() == []

    changed = CONTRACT.replace(b"version: 1.1.0", b"version: 2.0.0").replace(
        b"      - name: supplier_iban\n        logicalType: string\n        required: true",
        b"      - name: supplier_iban\n        logicalType: integer\n        required: false",
    )
    load(client, changed)
    got = client.get(f"{API}/contract-fields/{FIELD}").json()
    assert (got["logicalType"], got["required"]) == ("string", True)  # the promise in force stays
    assert client.get(f"{API}/data-contracts/supplier-invoices-contract").json()["version"] == "1.1.0"
    waiting = {(p["type"], p["field"]): p for p in client.get(f"{API}/proposals").json()}
    assert set(waiting) == {
        ("contract-fields", "logicalType"),
        ("contract-fields", "required"),
        ("data-contracts", "version"),
    }
    # Asked: whoever fills the data product's owner role (Supplier invoices: the AP manager).
    assert all(p["attestBy"] == ["DanaExample"] for p in waiting.values())
    # Making a field optional is not let through early: in a schema it can break a consumer.
    assert waiting[("contract-fields", "required")]["inForce"] is True

    r = client.post(
        f"{API}/proposals/contract-fields/{FIELD}/logicalType",
        json={"verdict": "attested", "attester": "DanaExample", "role": "ApManager"},
    )
    assert r.status_code == 201, r.text
    assert client.get(f"{API}/contract-fields/{FIELD}").json()["logicalType"] == "integer"
    assert client.get(f"{API}/contract-fields/{FIELD}").json()["required"] is True  # still waiting
    assert any(e["kind"] == "attestation" and e["entityId"] == FIELD for e in log.find())


def test_change_impact_marks_certain_and_likely(ctx):
    client, _, _ = ctx
    out = client.get(f"{API}/impact/data-products/SupplierInvoices").json()
    down = {d["id"]: d for d in out["downstream"]}
    # Nothing is attested yet: every effect is likely, and says why.
    assert down["SupplierPayments"]["certainty"] == "likely"
    assert any("not attested" in b for b in down["SupplierPayments"]["because"])
    assert out["certain"] == 0 and out["likely"] > 0

    # The AP manager attests that Supplier invoices feed Supplier payments.
    r = client.post(
        f"{API}/data-products/SupplierInvoices/attestations",
        json={
            "verdict": "attested",
            "attester": "DanaExample",
            "role": "ApManager",
            "fields": ["feedsDataProducts"],
        },
    )
    assert r.status_code == 201, r.text
    out = client.get(f"{API}/impact/data-products/SupplierInvoices").json()
    assert {d["id"]: d["certainty"] for d in out["downstream"]}["SupplierPayments"] == "certain"

    # A change to the bank account number only: Supplier payments does not record holding it.
    out = client.get(
        f"{API}/impact/data-products/SupplierInvoices", params={"elements": "SupplierBankAccount"}
    ).json()
    sp = {d["id"]: d for d in out["downstream"]}["SupplierPayments"]
    assert sp["certainty"] == "likely" and any("not recorded as holding" in b for b in sp["because"])
    agent = {a["id"]: a for a in out["agents"]}["InvoiceAssistant"]
    assert agent["certainty"] == "likely" and any("whole data product" in b for b in agent["because"])
    # The same, named by a contract field.
    load(client)
    by_field = client.get(
        f"{API}/impact/data-products/SupplierInvoices", params={"contractFields": FIELD}
    ).json()
    assert by_field["elements"] == ["SupplierBankAccount"]
