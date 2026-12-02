"""The model as a graph (graph.py): the export endpoint, the Model map's data and its palette."""

from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest
from fastapi.testclient import TestClient
from test_auth import API, KEY, h, load_example, settings, token

from veromesh import auth, graph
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


def nodes(g):
    return {n["data"]["id"]: n["data"] for n in g["elements"]["nodes"]}


def edges(g):
    return [e["data"] for e in g["elements"]["edges"]]


def test_the_model_view_counts_each_type_and_each_kind_of_reference(client):
    g = client.get(f"{API}/graph/model", headers=READER).json()
    ns = nodes(g)
    assert set(ns) == set(graph.node_types())
    assert {"co-approvals", "impacts", "column-bindings"}.isdisjoint(ns)
    assert ns["systems"]["count"] >= 2 and ns["people"]["count"] >= 1
    assert all(e["source"] in ns and e["target"] in ns for e in edges(g))
    instance_of = [e for e in edges(g) if e["source"] == "system-instances" and e["field"] == "instanceOf"]
    assert instance_of and instance_of[0]["target"] == "systems" and instance_of[0]["count"] >= 1


def test_the_entity_view_is_one_entity_and_its_neighbours(client):
    one = client.get(f"{API}/graph", params={"focus": "systems/Erp", "depth": 1}, headers=STEWARD).json()
    ns = nodes(one)
    erp = ns["systems/Erp"]
    assert erp["distance"] == 0 and erp["type"] == "systems" and erp["label"] == "ERP"
    assert erp["attestation"] in {"attested", "unconfirmed", "disputed", "expired"}
    assert all(n["distance"] <= 1 for n in ns.values()) and len(ns) > 1
    assert all(e["source"] in ns and e["target"] in ns for e in edges(one))
    assert any("systems/Erp" in (e["source"], e["target"]) for e in edges(one))
    # Further out holds more, and nodes at the edge say how many neighbours are not shown.
    two = nodes(
        client.get(f"{API}/graph", params={"focus": "systems/Erp", "depth": 2}, headers=STEWARD).json()
    )
    assert set(ns) < set(two)
    assert any(n["more"] for n in ns.values() if n["distance"] == 1)
    assert client.get(f"{API}/graph", params={"focus": "systems/Nope"}, headers=STEWARD).status_code == 404
    assert client.get(f"{API}/graph", params={"focus": "Erp"}, headers=STEWARD).status_code == 422


def test_types_domains_and_limit_narrow_it(client):
    g = client.get(f"{API}/graph", params={"type": "systems,system-instances"}, headers=STEWARD).json()
    assert {n["type"] for n in nodes(g).values()} == {"systems", "system-instances"}
    assert client.get(f"{API}/graph", params={"type": "impacts"}, headers=STEWARD).status_code == 422
    d = client.get(f"{API}/graph", params={"domain": "systems"}, headers=STEWARD).json()
    assert {n["type"] for n in nodes(d).values()} <= {"systems", "system-instances"}
    assert client.get(f"{API}/graph", params={"domain": "nope"}, headers=STEWARD).status_code == 404
    small = client.get(f"{API}/graph", params={"limit": 3}, headers=STEWARD).json()
    assert len(nodes(small)) == 3 and small["data"]["truncated"] is True


def test_need_to_know_holds_on_the_map(client):
    mine = nodes(client.get(f"{API}/graph", params={"type": "people"}, headers=STEWARD).json())
    theirs = client.get(f"{API}/graph", params={"type": "people"}, headers=READER).json()
    dana = nodes(theirs)["people/DanaExample"]
    assert "attr_email" not in dana and "email" in dana["withheld"]
    assert "attr_email" in mine["people/DanaExample"]
    assert not [e for e in edges(theirs) if e["field"] == "reportsTo"]
    assert "reportsTo" not in {
        e["field"] for e in edges(client.get(f"{API}/graph/model", headers=READER).json())
    }


@pytest.mark.parametrize("fmt", ["graphml", "gexf"])
def test_exports_for_desktop_tools_are_well_formed(client, fmt):
    r = client.get(f"{API}/graph", params={"focus": "systems/Erp", "format": fmt}, headers=STEWARD)
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    root = ET.fromstring(r.content)
    tags = {el.tag.split("}")[-1] for el in root.iter()}
    assert {"node", "edge"} <= tags
    m = client.get(f"{API}/graph/model", params={"format": fmt}, headers=READER)
    ET.fromstring(m.content)
    assert client.get(f"{API}/graph/model", params={"format": "dot"}, headers=READER).status_code == 422


def test_the_palette_is_veromesh_until_an_administrator_changes_it(client):
    p = client.get(f"{API}/graph/palette", headers=READER).json()
    assert p["types"]["people"] == "#4ECBA0" and p["background"] == "#0D0F14"
    assert set(p["types"]) == set(graph.node_types()) and p["shapes"]["systems"]
    assert client.put(f"{API}/graph/palette", json={"edge": "#FFFFFF"}, headers=STEWARD).status_code == 403
    for bad in (
        {"edge": "white"},
        {"types": {"people": "#12345"}},
        {"types": {"nope": "#123456"}},
        {"glow": "#123456"},
    ):
        assert client.put(f"{API}/graph/palette", json=bad, headers=ADMIN).status_code == 422, bad
    p = client.put(f"{API}/graph/palette", json={"types": {"people": "#123456"}}, headers=ADMIN).json()
    p = client.put(
        f"{API}/graph/palette", json={"types": {"roles": "#654321"}, "edge": "#ABCDEF"}, headers=ADMIN
    ).json()
    assert (p["types"]["people"], p["types"]["roles"], p["edge"]) == ("#123456", "#654321", "#ABCDEF")
    assert client.get(f"{API}/graph/palette", headers=READER).json()["types"]["people"] == "#123456"
    p = client.put(f"{API}/graph/palette", json={"reset": True}, headers=ADMIN).json()
    assert (
        p == client.get(f"{API}/graph/palette", headers=READER).json() and p["types"]["people"] == "#4ECBA0"
    )
    log = client.get(f"{API}/decisions", params={"kind": "configuration"}, headers=ADMIN).json()
    assert len([e for e in log if e.get("setting") == graph.PALETTE_SETTING]) == 3


def test_the_pages_carry_the_map_and_its_bundled_libraries(client):
    page = client.get("/steward/").text
    assert 'data-tab="map"' in page and "/common/vendor/graph.min.js" in page and "/steward/map.js" in page
    assert '<script src="http' not in page  # nothing fetched from the internet
    assert 'data-tab="mapcolours"' in client.get("/admin/").text
    js = client.get("/common/vendor/graph.min.js")
    assert js.status_code == 200 and "VMGraph" in js.text
    assert client.get("/steward/map.js").status_code == 200


def test_every_bundled_browser_library_is_listed_and_allowed():
    """graph.min.js holds only the runtime packages of vendor/graph's lock file, each with its
    licence text beside the bundle and an allowed licence (docs/licensing.md)."""
    import json
    import re
    from pathlib import Path

    here = Path(__file__).resolve().parents[1]
    lock = json.loads((here / "vendor/graph/package-lock.json").read_text())
    runtime = {
        p.removeprefix("node_modules/"): v["version"]
        for p, v in lock["packages"].items()
        if p.startswith("node_modules/") and not v.get("dev")
    }
    text = (here / "src/veromesh/static/common/vendor/graph.LICENSES.txt").read_text()
    listed = {m[0]: (m[1], m[2]) for m in re.findall(r"^=== (\S+) (\S+) \((.+)\)$", text, re.M)}
    assert {k: v for k, (v, _) in listed.items()} == runtime
    assert {lic for _, lic in listed.values()} <= {"MIT", "ISC", "BSD-2-Clause", "BSD-3-Clause", "Apache-2.0"}
    table = (here.parent / "THIRD_PARTY_LICENSES.md").read_text()
    assert all(name in table for name in ("cytoscape", "sigma", "graphology"))
