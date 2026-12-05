"""Change routing (Gate 3): a proposed change to a data product is traced to what it reaches, its
owners consulted or informed by how material it is, and the outcome logged."""

from __future__ import annotations

import test_decide
from test_decide import API

ctx = test_decide.ctx  # the procure-to-pay example in source p2p, sign-in off

CHANGE = {
    "dataProduct": "SupplierInvoices",
    "summary": "Rename invoice_amount to amount_gross",
    "breaking": True,
    "person": "DanaExample",  # the AP manager, who owns Supplier invoices
}


def attest_feed(client) -> None:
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


def test_a_breaking_change_consults_those_certain_to_be_affected(ctx):
    client, log, _ = ctx
    downstream_owner = client.get(f"{API}/data-products/SupplierPayments").json()["ownerRole"]

    # Nothing downstream attested yet: those effects are only likely, so their owners are informed.
    # Whoever runs the systems the changing product itself lives on is certain to be affected.
    plan = client.post(f"{API}/changes/preview", json=CHANGE).json()
    assert downstream_owner in {e["role"] for e in plan["inform"]}
    assert {c["role"] for c in plan["consult"]} == {"ErpPlatformLead"}
    assert "ApManager" not in {e["role"] for e in plan["inform"]}  # the proposer's own role

    # Once the feed is attested, Supplier payments is certainly affected: its owner is consulted.
    attest_feed(client)
    plan = client.post(f"{API}/changes/preview", json=CHANGE).json()
    assert downstream_owner in {c["role"] for c in plan["consult"]}
    assert all(c["certainty"] == "certain" for c in plan["consult"])

    r = client.post(f"{API}/changes", json=CHANGE)
    assert r.status_code == 201, r.text
    change = r.json()["change"]
    assert change["outcome"] == "consult" and change["principal"] == "DanaExample"
    assert change["basis"]["change"]["breaking"] and change["basis"]["change"]["effects"]
    st = client.get(f"{API}/decisions/{change['id']}/status").json()
    assert st["status"] == "pending" and downstream_owner in st["waitingFor"]

    # It is listed, and the consulted owner approves it like any decision waiting for them.
    listed = client.get(f"{API}/changes", params={"dataProduct": "SupplierInvoices"}).json()
    assert listed[0]["id"] == change["id"] and listed[0]["status"]["status"] == "pending"
    approver = next(c for c in change["consult"] if c["role"] == downstream_owner)["people"][0]["id"]
    for c in change["consult"]:
        for p in c["people"][:1]:
            r = client.post(
                f"{API}/decisions/{change['id']}/overrides",
                json={"verdict": "approved", "role": c["role"], "person": p["id"]},
            )
            assert r.status_code == 201, r.text
    assert approver
    st = client.get(f"{API}/decisions/{change['id']}/status").json()
    assert st["status"] == "approved" and st["mayAct"]

    # The proposer says it was done; it is all on the log.
    r = client.post(f"{API}/decisions/{change['id']}/outcome", json={"outcome": "done"})
    assert r.status_code == 201, r.text
    assert client.get(f"{API}/decisions/{change['id']}/status").json()["done"] == "done"
    kinds = [e["kind"] for e in log.find() if e.get("refersTo") == change["id"] or e["id"] == change["id"]]
    assert kinds.count("decision") == 1 and "override" in kinds and "outcome" in kinds


def test_a_change_that_breaks_nothing_informs_and_goes_ahead(ctx):
    client, _, _ = ctx
    attest_feed(client)
    r = client.post(
        f"{API}/changes", json={**CHANGE, "breaking": False, "summary": "Add a column for the due date"}
    )
    assert r.status_code == 201
    out = r.json()
    assert out["change"]["outcome"] == "allow" and out["status"]["mayAct"] and out["inform"]


def test_the_rules_are_an_administrators_setting(ctx):
    client, log, _ = ctx
    assert client.get(f"{API}/changes/settings").json() == {
        "consultLikely": False,
        "consultNonBreaking": False,
    }
    assert client.put(f"{API}/changes/settings", json={"nope": True}).status_code == 422
    assert client.put(f"{API}/changes/settings", json={"consultLikely": True}).status_code == 200
    plan = client.post(f"{API}/changes/preview", json=CHANGE).json()
    assert plan["consult"] and any(c["certainty"] == "likely" for c in plan["consult"])
    assert any(e.get("setting") == "change-routing" for e in log.find(kind="configuration"))


def test_a_change_needs_a_summary_and_a_known_product(ctx):
    client, _, _ = ctx
    assert client.post(f"{API}/changes/preview", json={**CHANGE, "summary": " "}).status_code == 422
    assert client.post(f"{API}/changes/preview", json={**CHANGE, "dataProduct": "Nothing"}).status_code in (
        404,
        422,
    )


def test_the_notice_says_what_changes_and_what_it_reaches():
    from veromesh.notify import DecisionNotice, decision_text

    d = {
        "id": "dec-1",
        "kind": "decision",
        "outcome": "consult",
        "basis": {
            "change": {
                "dataProduct": "SupplierInvoices",
                "dataProductName": "Supplier invoices",
                "summary": "Rename invoice_amount",
                "breaking": True,
                "certain": 2,
                "likely": 3,
            }
        },
    }
    n = DecisionNotice(
        decision=d,
        person="Lee",
        person_name="Lee",
        email=None,
        role="R",
        role_name="ERP platform lead",
        why=["runs ERP, where Supplier invoices lives"],
        action_name="Change to Supplier invoices",
        agent_name="",
        principal_name="Dana Example",
        held_call=None,
        status={"status": "pending"},
        link=None,
    )
    subject, body = decision_text(n)
    assert subject == "Approval needed: a change to Supplier invoices"
    assert "Dana Example proposes this change" in body and "A breaking change to Supplier invoices" in body
    assert "2 things for certain and 3 more likely" in body and "one rejection stops it" in body
