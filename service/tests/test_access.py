"""A person's access beyond their role (issue #150): what comes with the roles they fill, what
goes beyond them with its reason, and a finding where an extra has none."""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from test_auth import API, KEY, h, load_example, settings, token

from veromesh import auth, clock
from veromesh.api import create_app

ADMIN = h(token(roles=("VeroMesh.Admin",)))
READER = h(token(roles=("VeroMesh.Reader",)))


@pytest.fixture
def client(service) -> TestClient:
    app = create_app(service, settings())
    app.state.verifier = auth.Verifier(settings(), key_for=lambda _t: KEY.public_key())
    c = TestClient(app)
    load_example(c)
    return c


def load(c, source: str, items: list[dict]) -> None:
    cs = c.post(f"{API}/changesets", json={"source": source, "mode": "merge"}, headers=ADMIN).json()["id"]
    c.post(f"{API}/changesets/{cs}/items", json={"items": items}, headers=ADMIN)
    r = c.post(f"{API}/changesets/{cs}/commit", headers=ADMIN)
    assert r.status_code == 200, r.text


def setup(c):
    today = clock.today()
    # The accounts payable manager's role needs the ERP; Dana also has the payment gateway
    # (explained: covering leave), the agent platform (exception ended) and nothing else.
    load(
        c,
        "p2p",
        [
            {
                "type": "roles",
                "op": "upsert",
                "entity": {
                    "id": "ApManager",
                    "name": "Accounts payable manager",
                    "needsAccessToSystems": ["Erp"],
                },
            }
        ],
    )
    load(
        c,
        "iam",
        [
            {
                "type": "people",
                "op": "upsert",
                "entity": {
                    "id": "DanaExample",
                    "name": "Dana Example",
                    "hasAccessToSystems": ["Erp", "PaymentGateway", "AgentPlatform"],
                },
            },
            {
                "type": "access-exceptions",
                "op": "upsert",
                "entity": {
                    "person": "DanaExample",
                    "system": "PaymentGateway",
                    "reason": "Covering the treasury analyst's leave",
                    "approvedByRole": "Controller",
                    "until": (today + timedelta(days=30)).isoformat(),
                },
            },
            {
                "type": "access-exceptions",
                "op": "upsert",
                "entity": {
                    "person": "DanaExample",
                    "system": "AgentPlatform",
                    "reason": "Year-end close",
                    "until": (today - timedelta(days=3)).isoformat(),
                },
            },
        ],
    )


def test_access_is_split_into_from_roles_and_beyond(client):
    setup(client)
    a = client.get(f"{API}/people/DanaExample/access", headers=READER).json()
    assert a["known"] is True
    assert [x["system"] for x in a["fromRoles"]] == ["Erp"]
    assert a["fromRoles"][0]["roles"] == ["ApManager"]
    beyond = {x["system"]: x for x in a["beyondRoles"]}
    assert beyond["PaymentGateway"]["status"] == "explained"
    assert beyond["PaymentGateway"]["exception"]["reason"] == "Covering the treasury analyst's leave"
    assert beyond["AgentPlatform"]["status"] == "expired"
    assert a["notGranted"] == []
    assert client.get(f"{API}/people/Nobody/access", headers=READER).status_code == 404


def test_access_beyond_role_without_a_current_reason_is_a_finding(client):
    setup(client)
    found = client.get(f"{API}/findings", headers=ADMIN).json()
    items = found["findings"] if isinstance(found, dict) else found
    mine = [f for f in items if f["kind"] == "access-beyond-role"]
    # Only the expired exception: the explained extra is not a finding.
    assert [(f["subject"]["id"], f["about"]["system"], f["about"]["expired"]) for f in mine] == [
        ("DanaExample", "AgentPlatform", True)
    ]
    assert mine[0]["source"] == "iam"
    # An extra with no exception at all is unexplained.
    load(
        client,
        "iam",
        [
            {
                "type": "people",
                "op": "upsert",
                "entity": {
                    "id": "DanaExample",
                    "name": "Dana Example",
                    "hasAccessToSystems": ["Erp", "PaymentGateway", "AgentPlatform", "Erp"],
                },
            }
        ],
    )
    load(
        client,
        "iam",
        [
            {
                "type": "people",
                "op": "upsert",
                "entity": {
                    "id": "LeeExample",
                    "name": "Lee Example",
                    "hasAccessToSystems": ["PaymentGateway"],
                },
            }
        ],
    )
    found = client.get(f"{API}/findings", headers=ADMIN).json()
    items = found["findings"] if isinstance(found, dict) else found
    lee = [f for f in items if f["kind"] == "access-beyond-role" and f["subject"]["id"] == "LeeExample"]
    assert lee and lee[0]["about"] == {"system": "PaymentGateway", "expired": False}
    assert "no recorded reason" in lee[0]["detail"]


def test_what_the_roles_need_but_the_person_lacks(client):
    load(
        client,
        "p2p",
        [
            {
                "type": "roles",
                "op": "upsert",
                "entity": {
                    "id": "ApManager",
                    "name": "Accounts payable manager",
                    "needsAccessToSystems": ["Erp", "PaymentGateway"],
                },
            }
        ],
    )
    load(
        client,
        "iam",
        [
            {
                "type": "people",
                "op": "upsert",
                "entity": {"id": "DanaExample", "name": "Dana Example", "hasAccessToSystems": ["Erp"]},
            }
        ],
    )
    a = client.get(f"{API}/people/DanaExample/access", headers=READER).json()
    assert [x["system"] for x in a["notGranted"]] == ["PaymentGateway"]


def test_an_exception_needs_its_reason(client):
    cs = client.post(f"{API}/changesets", json={"source": "iam", "mode": "merge"}, headers=ADMIN).json()["id"]
    client.post(
        f"{API}/changesets/{cs}/items",
        json={
            "items": [
                {
                    "type": "access-exceptions",
                    "op": "upsert",
                    "entity": {"person": "DanaExample", "system": "Erp"},
                }
            ]
        },
        headers=ADMIN,
    )
    v = client.post(f"{API}/changesets/{cs}/validate", headers=ADMIN).json()
    assert not v["valid"]
