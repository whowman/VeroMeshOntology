"""ServiceNow CMDB: the data flows it records between applications become declared flows."""

from __future__ import annotations

from test_servicenow_ea import API, USERS, ref, servicenow

from veromesh_connectors.cli import main

CMDB = ["servicenow", "import", "--url", "http://testserver/servicenow"]


def app(sid, number, name, **kw):
    return {
        "sys_id": sid,
        "number": number,
        "name": name,
        "owned_by": ref("u-lee"),
        "install_status": "1",
        **kw,
    }


def rel(parent, child, kind="Sends data to::Receives data from"):
    return {"parent": ref(parent), "child": ref(child), "type": {"display_value": kind, "value": "t"}}


def test_declared_flows_come_from_sends_data_to_relationships(http, monkeypatch):
    apps = [
        app("a1", "APM1", "ERP"),
        app("a2", "APM2", "Bank payment gateway"),
        app("a3", "APM3", "Data warehouse"),
    ]
    rels = [
        rel("a1", "a2"),
        rel("a1", "a3"),
        rel("a1", "a2"),  # the same flow twice
        rel("a2", "a3", "Depends on::Used by"),  # not a data flow
        rel("a3", "ci-elsewhere"),  # to a CI that is not a business application
    ]
    sn = servicenow([], USERS, apps=apps, rels=rels)
    monkeypatch.setenv("SERVICENOW_USER", "u")
    monkeypatch.setenv("SERVICENOW_PASSWORD", "p")
    assert main([*API, *CMDB], http=http, source_http=sn) == 0
    systems = {s["id"]: s for s in http.get("/api/v1/systems", params={"source": "servicenow"}).json()}
    assert systems["APM1"]["sendsDataToSystems"] == ["APM2", "APM3"]
    assert not systems["APM2"]["sendsDataToSystems"] and not systems["APM3"]["sendsDataToSystems"]
    flows = http.get("/api/v1/flows").json()
    assert [(f["from"], f["to"], f["sources"]) for f in flows["declared"]] == [
        ("APM1", "APM2", ["servicenow"]),
        ("APM1", "APM3", ["servicenow"]),
    ]
