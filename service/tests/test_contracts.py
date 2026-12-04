"""Data contracts from ODCS v3 documents: fields bound to business data elements, checked, and
findings for the data product's owner."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from test_auth import API, KEY, h, load_example, settings, token

from veromesh import auth, contracts
from veromesh.api import create_app

ADMIN = h(token(roles=("VeroMesh.Admin",)))
READER = h(token(roles=("VeroMesh.Reader",)))

CONTRACT = b"""
apiVersion: v3.0.2
kind: DataContract
id: supplier-invoices-contract
name: Supplier invoices
version: 1.1.0
status: active
dataProduct: Supplier invoices
schema:
  - name: invoices
    physicalName: ap_invoices
    properties:
      - name: invoice_id
        logicalType: string
        required: true
        unique: true
      - name: supplier_iban
        logicalType: string
        required: true
        classification: restricted
        authoritativeDefinitions:
          - type: businessDefinition
            url: urn:li:glossaryTerm:Classification.BankAccountNumber
      - name: payee_account
        logicalType: string
        classification: internal
        customProperties:
          - property: dataElement
            value: SupplierBankAccount
      - name: amount
        logicalType: number
        classification: secret
"""


@pytest.fixture
def client(service) -> TestClient:
    app = create_app(service, settings())
    app.state.verifier = auth.Verifier(settings(), key_for=lambda _t: KEY.public_key())
    c = TestClient(app)
    load_example(c)
    return c


def test_only_odcs_v3_contracts_are_read():
    for bad in (
        b"- just\n- a list",
        b"kind: DataContract\napiVersion: v2.2.0\nid: x",
        b"apiVersion: v3.0.0\nkind: Table\nid: x",
        b"apiVersion: v3.0.0\nkind: DataContract",
    ):
        with pytest.raises(ValueError):
            contracts.parse(bad)


def test_a_contract_is_previewed_with_its_bindings_and_problems(client):
    r = client.post(
        f"{API}/import/contracts",
        params={"source": "contracts", "preview": True},
        content=CONTRACT,
        headers=ADMIN,
    )
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["contract"]["dataProduct"] == "SupplierInvoices" and got["contract"]["status"] == "active"
    f = {x["field"]: x for x in got["fields"]}
    assert (
        f["invoices.supplier_iban"]["dataElement"] == "SupplierBankAccount"
        and f["invoices.supplier_iban"]["boundBy"] == "authoritative definition"
    )
    assert f["invoices.supplier_iban"]["problems"] == []
    assert f["invoices.payee_account"]["boundBy"] == "custom property"
    assert any("below its element's Restricted" in p for p in f["invoices.payee_account"]["problems"])
    assert f["invoices.invoice_id"]["problems"] == ["bound to no data element"]
    assert any("classification 'secret'" in p for p in f["invoices.amount"]["problems"])
    assert (got["bound"], got["unbound"]) == (2, 2)
    # Nothing was loaded.
    held = client.get(f"{API}/data-contracts", headers=ADMIN).json()
    assert not (held.get("items") if isinstance(held, dict) else held)


def test_a_loaded_contract_is_in_the_model_and_its_problems_are_findings(client):
    r = client.post(
        f"{API}/import/contracts", params={"source": "contracts"}, content=CONTRACT, headers=ADMIN
    ).json()
    assert client.post(f"{API}/changesets/{r['changeset']}/validate", headers=ADMIN).json()["valid"]
    assert client.post(f"{API}/changesets/{r['changeset']}/commit", headers=ADMIN).status_code == 200
    fields = client.get(f"{API}/contract-fields", headers=ADMIN).json()
    fields = fields["items"] if isinstance(fields, dict) else fields
    assert {x["field"] for x in fields} == {
        "invoices.invoice_id",
        "invoices.supplier_iban",
        "invoices.payee_account",
        "invoices.amount",
    }
    fs = client.get(f"{API}/findings", headers=ADMIN).json()
    fs = fs["findings"] if isinstance(fs, dict) else fs
    kinds = {(x["kind"], x["subject"]["id"]) for x in fs if x["kind"].startswith("contract-")}
    assert ("contract-less-sensitive", "supplier-invoices-contract.invoices.payee_account") in kinds
    assert ("contract-field-unbound", "supplier-invoices-contract.invoices.invoice_id") in kinds
    less = next(x for x in fs if x["kind"] == "contract-less-sensitive")
    assert less["severity"] == "high" and less["ownerRole"] == "ApManager"


def test_a_contract_for_no_known_product_is_refused(client):
    body = CONTRACT.replace(b"dataProduct: Supplier invoices", b"dataProduct: Nothing like it")
    assert (
        client.post(
            f"{API}/import/contracts",
            params={"source": "contracts", "preview": True},
            content=body,
            headers=ADMIN,
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"{API}/import/contracts",
            params={"source": "contracts", "preview": True},
            content=CONTRACT,
            headers=READER,
        ).status_code
        == 403
    )
