"""Unstructured content (issue #147): documents read for candidate facts, assessed for fit, and
proposed as a document source's claims, ranked below every system of record and the workbook."""

from __future__ import annotations

import io

import docx
import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from test_auth import API, KEY, h, load_example, settings, token

from veromesh import auth, documents
from veromesh.api import create_app

ADMIN = h(token(roles=("VeroMesh.Admin",)))
STEWARD = h(token(roles=("VeroMesh.Steward",)))


@pytest.fixture
def client(service) -> TestClient:
    app = create_app(service, settings())
    app.state.verifier = auth.Verifier(settings(), key_for=lambda _t: KEY.public_key())
    c = TestClient(app)
    load_example(c)
    return c


def kpi_workbook() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "KPIs"
    ws.append(["Finance KPI register"])
    ws.append([])
    ws.append(["KPI", "Definition", "Unit", "Owner", "Target"])
    ws.append(
        [
            "Duplicate payment rate",
            "Invoices paid twice, per thousand",
            "per 1000",
            "Accounts payable manager",
            "1",
        ]
    )
    ws.append(["Days payable outstanding", "Average days to pay suppliers", "days", "Controller", "45"])
    notes = wb.create_sheet("Notes")
    notes.append(["Meeting", "Date"])
    notes.append(["Q3 review", "2026-10-01"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def capability_doc() -> bytes:
    d = docx.Document()
    d.add_heading("Business capabilities", 1)
    t = d.add_table(rows=1, cols=3)
    for c, v in zip(t.rows[0].cells, ("Capability", "Owner", "Description"), strict=True):
        c.text = v
    for row in (
        ("Cash management", "Controller", "Managing cash positions"),
        ("Supplier onboarding", "Procurement lead", "Vetting new suppliers"),
    ):
        for c, v in zip(t.add_row().cells, row, strict=True):
            c.text = v
    d.add_paragraph("System notes")
    for line in ("System: Treasury workstation", "Criticality: high", "Business owner: Controller"):
        d.add_paragraph(line)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


MARKDOWN = b"""# Objectives

| Objective | Owner | Level |
| --- | --- | --- |
| Pay suppliers on time | Accounts payable manager | function |

KPI: Invoice cycle time
Unit: days
Owner: Accounts payable manager
"""


def post(client, data: bytes, filename: str, who=ADMIN, **params):
    params = {"source": "finance-docs", "filename": filename, **params}
    return client.post(f"{API}/import/documents", params=params, content=data, headers=who)


def test_every_kind_of_file_is_read_and_placed(client):
    got = post(client, kpi_workbook(), "kpis.xlsx", preview="true").json()
    kpis = {c["entity"]["name"]: c for c in got["candidates"]}
    assert set(kpis) == {"Duplicate payment rate", "Days payable outstanding"}
    dup = kpis["Duplicate payment rate"]
    assert dup["type"] == "kpis" and dup["status"] == "updates DuplicatePaymentRate"
    assert dup["entity"]["ownerRole"] == "ApManager"  # the owner named in words, found by name
    assert any("Target" in n for n in dup["notes"])  # a heading the model does not have
    assert [u["where"] for u in got["unplaced"]] == ["sheet Notes"]

    got = post(client, capability_doc(), "caps.docx", preview="true").json()
    placed = {(c["type"], c["entity"]["name"]) for c in got["candidates"]}
    assert placed == {
        ("capabilities", "Cash management"),
        ("capabilities", "Supplier onboarding"),
        ("systems", "Treasury workstation"),
    }
    onboarding = next(c for c in got["candidates"] if c["entity"]["name"] == "Supplier onboarding")
    assert (
        any("Procurement lead" in n for n in onboarding["notes"]) and "ownerRole" not in onboarding["entity"]
    )
    treasury = next(c for c in got["candidates"] if c["type"] == "systems")
    assert treasury["entity"]["criticality"] == "high" and treasury["fit"] >= 0.9

    got = post(client, MARKDOWN, "okrs.md", preview="true").json()
    assert {(c["type"], c["entity"]["name"]) for c in got["candidates"]} == {
        ("objectives", "Pay suppliers on time"),
        ("kpis", "Invoice cycle time"),
    }
    assert "changeset" not in got


def test_loaded_candidates_rank_below_the_workbook_and_wait_for_attestation(client):
    before = client.get(f"{API}/kpis/DuplicatePaymentRate", headers=ADMIN).json()
    got = post(client, kpi_workbook(), "kpis.xlsx").json()
    assert got["loaded"] == 2
    cs = got["changeset"]
    assert client.post(f"{API}/changesets/{cs}/validate", headers=ADMIN).json()["valid"]
    assert client.post(f"{API}/changesets/{cs}/commit", headers=ADMIN).status_code == 200
    # The workbook still decides what it holds; the document only adds what it lacks.
    after = client.get(f"{API}/kpis/DuplicatePaymentRate", headers=ADMIN).json()
    assert after["definition"] == before["definition"]
    dpo = client.get(f"{API}/kpis/DaysPayableOutstanding", headers=ADMIN).json()
    assert dpo["name"] == "Days payable outstanding"
    sources = {s["source"]: s for s in client.get(f"{API}/sources", headers=ADMIN).json()}
    assert sources["finance-docs"]["category"] == "document"


def test_only_the_chosen_candidates_are_loaded(client):
    got = post(client, capability_doc(), "caps.docx", only="2").json()
    assert got["loaded"] == 1
    v = client.post(f"{API}/changesets/{got['changeset']}/validate", headers=ADMIN).json()
    assert v["summary"]["upserts"] == 1


def test_documents_are_for_administrators_and_need_their_own_source(client):
    assert post(client, MARKDOWN, "okrs.md", who=STEWARD, preview="true").status_code == 403
    assert post(client, MARKDOWN, "okrs.pdf", preview="true").status_code == 422
    assert post(client, b"not a workbook", "broken.xlsx", preview="true").status_code == 422
    r = post(client, MARKDOWN, "okrs.md", source="p2p")
    assert r.status_code == 422 and "source of their own" in r.json()["detail"]


def test_a_block_with_nothing_to_place_is_listed():
    blocks = documents.read("x.md", b"Lunch: Thursday\nPlace: Canteen\n")
    got = documents.assess(blocks, {})
    assert got["candidates"] == [] and got["unplaced"][0]["headings"] == ["Lunch", "Place"]
