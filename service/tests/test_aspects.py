"""Saved aspects (queries of the Model map, kept to open again) and Group by (one solar system per
value of a field, the department read through the owner role)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from test_auth import API, KEY, h, load_example, settings, token

from veromesh import auth
from veromesh.api import create_app

ADMIN = h(token(roles=("VeroMesh.Admin",)))
READER = h(token(roles=("VeroMesh.Reader",)))
OTHER = h(token(sub="someone-else", oid="oid-2", roles=("VeroMesh.Reader",)))
CRITICAL = {"name": "Critical systems", "query": {"type": "systems", "where": ["criticality:critical"]}}


@pytest.fixture
def client(service) -> TestClient:
    app = create_app(service, settings())
    app.state.verifier = auth.Verifier(settings(), key_for=lambda _t: KEY.public_key())
    c = TestClient(app)
    load_example(c)
    return c


def version(c, who=READER) -> str:
    return c.get(f"{API}/graph/galaxy", params={"wait": True}, headers=who).json()["version"]


def test_an_aspect_is_kept_and_worked_out_afresh(client):
    a = client.post(f"{API}/graph/aspects", json=CRITICAL, headers=READER).json()
    assert a["mine"] and a["mayChange"] and a["usable"] and not a["shared"]
    v = version(client)
    got = client.get(f"{API}/graph/galaxy/{v}/aspects/{a['id']}", headers=READER).json()
    assert got["total"] == 2
    # A system marked critical after saving is in it next time: the query is kept, not a list.
    cs = client.post(f"{API}/changesets", json={"source": "cmdb", "mode": "merge"}, headers=ADMIN).json()[
        "id"
    ]
    client.post(
        f"{API}/changesets/{cs}/items",
        json={
            "items": [
                {
                    "type": "systems",
                    "op": "upsert",
                    "entity": {"id": "Treasury", "name": "Treasury workstation", "criticality": "critical"},
                }
            ]
        },
        headers=ADMIN,
    )
    assert client.post(f"{API}/changesets/{cs}/commit", headers=ADMIN).status_code == 200
    v = version(client)
    assert client.get(f"{API}/graph/galaxy/{v}/aspects/{a['id']}", headers=READER).json()["total"] == 3


def test_own_aspects_are_private_and_only_administrators_share(client):
    mine = client.post(f"{API}/graph/aspects", json=CRITICAL, headers=READER).json()
    assert (
        client.post(f"{API}/graph/aspects", json={**CRITICAL, "shared": True}, headers=READER).status_code
        == 403
    )
    shared = client.post(
        f"{API}/graph/aspects", json={**CRITICAL, "name": "Critical (shared)", "shared": True}, headers=ADMIN
    ).json()
    seen = {a["id"] for a in client.get(f"{API}/graph/aspects", headers=OTHER).json()}
    assert shared["id"] in seen and mine["id"] not in seen
    v = version(client, OTHER)
    assert client.get(f"{API}/graph/galaxy/{v}/aspects/{mine['id']}", headers=OTHER).status_code == 404
    # Only an administrator changes or removes a shared one; each is on the decision log.
    assert (
        client.put(
            f"{API}/graph/aspects/{shared['id']}", json={"name": "Mine now"}, headers=READER
        ).status_code
        == 403
    )
    assert client.delete(f"{API}/graph/aspects/{shared['id']}", headers=READER).status_code == 403
    assert client.delete(f"{API}/graph/aspects/{mine['id']}", headers=OTHER).status_code == 403
    assert client.delete(f"{API}/graph/aspects/{mine['id']}", headers=READER).status_code == 200
    assert client.delete(f"{API}/graph/aspects/{shared['id']}", headers=ADMIN).status_code == 200
    log = client.get(f"{API}/decisions", params={"kind": "configuration"}, headers=ADMIN).json()
    items = log["items"] if isinstance(log, dict) else log
    assert sum(1 for e in items if e.get("setting") == "graph-aspects") == 2


def test_an_aspect_on_a_personal_field_is_not_run_for_who_may_not_see_it(client):
    hidden = auth.personal_fields("people")
    if not hidden:
        pytest.skip("no personal fields hidden from a reader")
    f = sorted(hidden)[0]
    body = {"name": "By personal", "query": {"type": "people", "where": [f"{f}:x"]}, "shared": True}
    a = client.post(f"{API}/graph/aspects", json=body, headers=ADMIN).json()
    listed = next(x for x in client.get(f"{API}/graph/aspects", headers=READER).json() if x["id"] == a["id"])
    assert not listed["usable"] and "personal" in listed["refused"]
    v = version(client)
    assert client.get(f"{API}/graph/galaxy/{v}/aspects/{a['id']}", headers=READER).status_code == 403


def test_bad_aspects_are_refused(client):
    for body in (
        {"name": "", "query": {"type": "systems"}},
        {"name": "x", "query": {}},
        {"name": "x", "query": {"nope": 1}},
        {"name": "x", "query": {"type": "systems"}, "depth": 9},
    ):
        assert client.post(f"{API}/graph/aspects", json=body, headers=READER).status_code == 422


def test_group_by_a_field_and_by_department_through_the_owner_role(client):
    v = version(client)
    opts = client.get(f"{API}/graph/groupings", headers=READER).json()
    assert {"criticality", "businessOwner", "department"} <= {o["field"] for o in opts["systems"]}
    r = client.get(
        f"{API}/graph/galaxy/{v}/groups", params={"type": "systems", "field": "criticality"}, headers=READER
    ).json()
    assert {g["label"]: g["count"] for g in r["groups"]} == {"critical": 2, "high": 1}
    # Give the controller a department: KPIs owned by the controller's role group under it.
    cs = client.post(f"{API}/changesets", json={"source": "hr", "mode": "merge"}, headers=ADMIN).json()["id"]
    people = client.get(f"{API}/people", headers=ADMIN).json()
    people = people["items"] if isinstance(people, dict) else people
    holder = next(p for p in people if "Controller" in (p.get("rolesFilled") or []))
    client.post(
        f"{API}/changesets/{cs}/items",
        json={
            "items": [
                {
                    "type": "people",
                    "op": "upsert",
                    "entity": {"id": holder["id"], "name": holder["name"], "department": "Finance"},
                }
            ]
        },
        headers=ADMIN,
    )
    assert client.post(f"{API}/changesets/{cs}/commit", headers=ADMIN).status_code == 200
    v = version(client)
    r = client.get(
        f"{API}/graph/galaxy/{v}/groups", params={"type": "kpis", "field": "department"}, headers=READER
    ).json()
    counts = {g["label"]: g["count"] for g in r["groups"]}
    assert counts.get("Finance", 0) >= 1 and sum(counts.values()) == 2
    assert (
        client.get(
            f"{API}/graph/galaxy/{v}/groups", params={"type": "kpis", "field": "nope"}, headers=READER
        ).status_code
        == 422
    )
