"""The galaxy (galaxy.py): importance, the layout kept per model version and view, and its API."""

from __future__ import annotations

import struct

import numpy as np
import pytest
from fastapi.testclient import TestClient
from test_auth import API, KEY, h, load_example, settings, token

from veromesh import auth, galaxy, graph
from veromesh.api import create_app

ADMIN = h(token(roles=("VeroMesh.Admin",)))
STEWARD = h(token(roles=("VeroMesh.Steward",)))
READER = h(token(roles=("VeroMesh.Reader",)))


@pytest.fixture
def client(service) -> TestClient:
    app = create_app(service, settings())
    app.state.verifier = auth.Verifier(settings(), key_for=lambda _t: KEY.public_key())
    c = TestClient(app)
    load_example(c)
    return c


def header(c, who=STEWARD, **params):
    r = c.get(f"{API}/graph/galaxy", params={"wait": True, **params}, headers=who)
    assert r.status_code == 200, r.text
    return r.json()


def nodes(c, hd, who=STEWARD):
    """The packed nodes, decoded as the browser does."""
    raw = c.get(f"{API}/graph/galaxy/{hd['version']}/nodes.bin", headers=who).content
    n = hd["count"]
    assert len(raw) == 15 * n
    p2 = (
        np.frombuffer(raw, "<u2", 2 * n, 0).reshape(n, 2) / 65535 * hd["bounds2"]["span"]
        + hd["bounds2"]["min"]
    )
    p3 = (
        np.frombuffer(raw, "<u2", 3 * n, 4 * n).reshape(n, 3) / 65535 * hd["bounds3"]["span"]
        + hd["bounds3"]["min"]
    )
    b = np.frombuffer(raw, np.uint8, 5 * n, 10 * n).reshape(5, n)
    return {
        "pos2": p2,
        "pos3": p3,
        "importance": b[0],
        "type": b[1],
        "status": b[2],
        "findings": b[3],
        "star": b[4],
    }


def labels(c, hd, who=STEWARD):
    return c.get(
        f"{API}/graph/galaxy/{hd['version']}/labels", params={"count": hd["count"]}, headers=who
    ).json()["labels"]


def test_every_entity_is_a_planet_in_a_solar_system(client):
    hd = header(client)
    g = client.get(f"{API}/graph/model", params={"format": "json"}, headers=STEWARD).json()
    model = {n["id"]: n["count"] for n in g["nodes"]}
    assert hd["count"] == sum(model.values()) and hd["types"] == graph.node_types()
    systems = hd["systems"]
    assert sum(s["count"] for s in systems) == hd["count"]
    assert [s["start"] for s in systems] == sorted(s["start"] for s in systems)
    nd = nodes(client, hd)
    # Each system's star comes first in its range, wears the star flag and sits at the centre.
    for s in systems:
        if s["name"] == "Not connected":
            continue
        a = s["start"]
        assert nd["star"][a] == 1
        assert np.allclose(nd["pos2"][a], (s["x"], s["y"]), atol=hd["bounds2"]["span"] / 30000)
        inside = np.hypot(*(nd["pos2"][a : a + s["count"]] - (s["x"], s["y"])).T)
        assert inside.max() <= s["radius"] + 1e-6 * hd["bounds2"]["span"] + 1
    names = labels(client, hd)
    assert "ERP" in names and len(names) == hd["count"]
    # Types decode to the header's list; statuses to its statuses.
    assert set(nd["type"]) <= set(range(len(hd["types"])))
    assert {hd["statuses"][s] for s in nd["status"]} <= {"attested", "unconfirmed", "disputed", "expired"}


def test_importance_follows_what_depends_on_it_by_default(client):
    hd = header(client)
    nd, names = nodes(client, hd), labels(client, hd)
    imp = dict(zip(names, nd["importance"], strict=True))
    # The ERP is referred to by many (capabilities, instances, data products...); a KPI by few.
    assert imp["ERP"] > imp["On-time payment rate"]
    assert nd["importance"].max() == 255  # the most depended-on entity
    star = hd["systems"][0]
    assert imp[star["name"]] == 255


def test_a_type_can_follow_its_own_rule_mixed_with_dependents(client):
    before = header(client)
    rules = {
        "types": {
            "systems": {"rule": "value", "field": "criticality", "weight": 1},
            "people": {"rule": "inbound", "from": "people", "field": "reportsTo", "weight": 0.5},
        },
        "systemSize": 50,
    }
    r = client.put(f"{API}/graph/importance", json=rules, headers=ADMIN)
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["types"]["systems"] == {"rule": "value", "field": "criticality", "weight": 1.0}
    assert got["types"]["roles"] == {"rule": "dependents", "weight": 0.0}
    assert got["systemSize"] == 50
    after = header(client)
    assert after["version"] != before["version"] and after["layout"]["systemSize"] == 50
    nd, names = nodes(client, after), labels(client, after)
    rows = client.get(f"{API}/systems", headers=STEWARD).json()
    crit = {s["name"]: s.get("criticality") for s in rows}
    order = ["low", "medium", "high", "critical"]
    for name, c in crit.items():
        if c:
            k = names.index(name)
            assert abs(nd["importance"][k] - round(order.index(c.rsplit("/", 1)[-1]) / 3 * 255)) <= 1
    # Reset: dependents again.
    assert client.put(f"{API}/graph/importance", json={"reset": True}, headers=ADMIN).status_code == 200
    assert header(client)["version"] == before["version"]
    log = client.get(f"{API}/decisions", params={"kind": "configuration"}, headers=ADMIN).json()
    assert len([e for e in log if e.get("setting") == galaxy.IMPORTANCE_SETTING]) == 2


@pytest.mark.parametrize(
    "bad",
    [
        {"types": {"nope": {"rule": "dependents"}}},
        {"types": {"systems": {"rule": "loudness"}}},
        {"types": {"systems": {"rule": "value", "field": "name"}}},
        {"types": {"systems": {"rule": "inbound", "from": "people", "field": "email"}}},
        {"types": {"systems": {"rule": "value", "field": "criticality", "weight": 2}}},
        {"systemSize": 5},
        {"colour": "red"},
    ],
)
def test_importance_settings_are_checked(client, bad):
    assert client.put(f"{API}/graph/importance", json=bad, headers=ADMIN).status_code == 422


def test_only_administrators_set_importance(client):
    r = client.put(f"{API}/graph/importance", json={"systemSize": 50}, headers=STEWARD)
    assert r.status_code == 403
    opts = client.get(f"{API}/graph/importance", headers=READER).json()["options"]
    assert any(o["from"] == "people" and o["field"] == "reportsTo" for o in opts["people"]["inbound"])
    assert any(o["field"] == "criticality" and o["kind"] == "ranked" for o in opts["systems"]["value"])


def test_one_planet_and_its_references(client):
    hd = header(client)
    names = labels(client, hd)
    erp = names.index("ERP")
    d = client.get(f"{API}/graph/galaxy/{hd['version']}/nodes/{erp}", headers=STEWARD).json()
    assert d["node"]["label"] == "ERP" and d["node"]["type"] == "systems" and d["node"]["index"] == erp
    assert 0 < d["node"]["importance"] <= 1 and d["node"]["system"]
    assert d["total"] == len(d["references"]) > 0
    for r in d["references"]:
        assert names[r["index"]] == r["name"] and r["direction"] in ("in", "out")
    assert (
        client.get(f"{API}/graph/galaxy/{hd['version']}/nodes/{hd['count']}", headers=STEWARD).status_code
        == 404
    )
    hits = client.get(f"{API}/graph/galaxy/{hd['version']}/find", params={"q": "erp"}, headers=STEWARD).json()
    assert {"index": erp, "name": "ERP", "type": "systems", "id": "Erp"} in hits


def test_need_to_know_holds_in_the_galaxy(client):
    mine, theirs = header(client), header(client, READER)
    assert mine["version"] != theirs["version"]  # a different view: fewer references
    assert theirs["references"] < mine["references"]
    names = labels(client, theirs, READER)
    dana = names.index("Dana Example")
    d = client.get(f"{API}/graph/galaxy/{theirs['version']}/nodes/{dana}", headers=READER).json()
    assert "email" not in d["node"]["attributes"] and "email" in d["node"]["withheld"]
    assert not [r for r in d["references"] if r["field"] == "reportsTo"]
    # A reader cannot read the steward's view by its version.
    assert client.get(f"{API}/graph/galaxy/{mine['version']}/labels", headers=READER).status_code == 409


def test_after_an_edit_the_last_layout_is_served_while_the_new_one_is_built(client):
    first = header(client)
    cs = client.post(f"{API}/changesets", json={"source": "hr", "mode": "merge"}, headers=ADMIN).json()["id"]
    item = {"type": "people", "op": "upsert", "entity": {"id": "NewPerson", "name": "New Person"}}
    client.post(f"{API}/changesets/{cs}/items", json={"items": [item]}, headers=ADMIN)
    assert client.post(f"{API}/changesets/{cs}/commit", headers=ADMIN).status_code == 200
    quick = client.get(f"{API}/graph/galaxy", headers=STEWARD).json()
    assert quick["stale"] is True and quick["version"] == first["version"]
    fresh = header(client)
    assert fresh["stale"] is False and fresh["count"] == first["count"] + 1
    # The previous version still answers (a browser that loaded it can finish), then ages out.
    assert client.get(f"{API}/graph/galaxy/{first['version']}/labels", headers=STEWARD).status_code == 200


def test_the_layout_is_the_same_for_the_same_model():
    """Built twice from one model, every byte matches: an entity keeps its place."""
    from veromesh.provenance import Resolved

    def r(t, i, **v):
        return Resolved(type=t, id=i, values={"name": i, **v}, claims=[], proposals={})

    resolved = {("people", f"P{i}"): r("people", f"P{i}", reportsTo="P0" if i else None) for i in range(300)}
    resolved[("systems", "S")] = r("systems", "S")
    m = graph.Model(resolved)
    rules = {"types": {}, "systemSize": 100}
    a, b = galaxy.build(m, rules, "v", "x"), galaxy.build(m, rules, "v", "x")
    assert a.packed == b.packed
    assert a.header["systems"][0]["name"] == "P0" and a.header["systems"][-1]["name"] == "Not connected"
    n = a.count
    star = np.frombuffer(a.packed, np.uint8, n, 14 * n)
    assert star.sum() == len(a.header["systems"]) - 1
    assert struct.unpack_from("<H", a.packed, 0) is not None


def test_the_page_draws_the_galaxy(client):
    page = client.get("/steward/").text
    assert '<option value="galaxy" selected>' in page and 'value="galaxy3d"' in page
    assert "/steward/galaxy.js" in page
    js = client.get("/common/vendor/graph.min.js").text
    assert "OrbitControls" in js and "MapControls" in js
    assert 'id="importance-form"' in client.get("/admin/").text
