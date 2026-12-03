"""The governance settings administrators set (policy.py, Administration > Governance)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from test_auth import API, KEY, h, load_example, settings, token

from veromesh import auth, clock, meetings, notify, policy, provenance
from veromesh.api import create_app
from veromesh.config import Settings

ADMIN = h(token(roles=("VeroMesh.Admin",)))
READER = h(token(roles=("VeroMesh.Reader",)))
AGENT = h(token(roles=("VeroMesh.Agent",)))


@pytest.fixture
def client(service) -> TestClient:
    app = create_app(service, settings())
    app.state.verifier = auth.Verifier(settings(), key_for=lambda _t: KEY.public_key())
    return TestClient(app)


@pytest.fixture(autouse=True)
def back_to_built_in():
    yield
    policy.reset_rules()
    clock.configure("UTC")


def put(client, body, status=200):
    r = client.put(f"{API}/governance/settings", json=body, headers=ADMIN)
    assert r.status_code == status, r.text
    return r.json()


def changes(client):
    log = client.get(f"{API}/decisions", params={"kind": "configuration"}, headers=ADMIN).json()
    return [e for e in log if e.get("setting") == "governance"]


def test_the_starting_values_come_from_the_install(service):
    s = Settings(
        rdf_store="memory",
        auth_disabled=True,
        decision_requires_use_case=True,
        query_log="all",
        personal_fields="email,name",
        time_zone="America/New_York",
    )
    with TestClient(create_app(service, s)) as c:
        v = c.get(f"{API}/governance/settings").json()
        assert (v["requireUseCase"], v["queryLog"], v["personalFields"]) == (True, "all", ["email", "name"])
        assert v["agentPersonalFields"] is None and v["requireAttested"] is True
        assert v["timeZone"] == "America/New_York" and clock.zone_name() == "America/New_York"
        assert v["objectionBusinessDays"] == 5 and v["decisionNoticeDays"] == 14
        assert v["cadenceDays"] == {
            "default": 365,
            "ownershipFields": 180,
            "authorities": 90,
            "co-approvals": 90,
            "access-exceptions": 90,
            "people": 180,
            "roles": 180,
            "ai-use-cases": 365,
        }
        assert "id" not in v["peopleFields"] and "email" in v["peopleFields"]


def test_only_administrators_change_them_and_each_change_is_logged(client):
    assert client.get(f"{API}/governance/settings", headers=READER).status_code == 403
    assert (
        client.put(f"{API}/governance/settings", json={"queryLog": "all"}, headers=READER).status_code == 403
    )
    v = put(client, {"queryLog": "all", "unmappedImpact": "allow"})
    assert (v["queryLog"], v["unmappedImpact"]) == ("all", "allow")
    put(client, {"queryLog": "all"})  # no change: nothing logged
    [entry] = changes(client)
    assert entry["value"]["to"] == {"queryLog": "all", "unmappedImpact": "allow"}
    assert entry["value"]["from"] == {"queryLog": "agents", "unmappedImpact": "consult"}
    assert entry["subject"] == "oid-1"


@pytest.mark.parametrize(
    "body",
    [
        {"requireAttested": False},
        {"requireUseCase": "yes"},
        {"unmappedImpact": "refuse"},
        {"queryLog": "some"},
        {"personalFields": ["id"]},
        {"personalFields": "email"},
        {"agentPersonalFields": ["salary"]},
        {"timeZone": "Mars/Olympus"},
        {"objectionBusinessDays": 1},
        {"decisionNoticeDays": 0},
        {"cadenceDays": {"default": 3}},
        {"cadenceDays": {"vendors": 90}},
        {"nothing": 1},
    ],
)
def test_bad_values_are_refused(client, body):
    detail = put(client, body, 422)["detail"]
    assert detail
    if "requireAttested" in body:
        assert "VEROMESH_DECISION_REQUIRES_ATTESTED" in detail


def test_need_to_know_follows_the_setting(client):
    items = load_example(client)
    person = next(i["entity"] for i in items if i["type"] == "people" and i["entity"].get("email"))
    url = f"{API}/people/{person['id']}"
    assert "email" not in client.get(url, headers=READER).json()
    put(
        client,
        {"personalFields": ["employeeId", "name"], "agentPersonalFields": ["email", "name", "reportsTo"]},
    )
    reader = client.get(url, headers=READER).json()
    assert reader["email"] == person["email"] and "name" not in reader
    assert set(reader["withheld"]) <= {"employeeId", "name"}
    agent = client.get(url, headers=AGENT).json()
    assert "email" not in agent and "name" not in agent
    put(client, {"agentPersonalFields": None})  # agents as readers again
    assert client.get(url, headers=AGENT).json()["email"] == person["email"]


def test_query_logging_follows_the_setting(client):
    def reads():
        log = client.get(f"{API}/decisions", params={"kind": "query"}, headers=ADMIN).json()
        return [e for e in log if e["query"].startswith("/api/v1/people")]

    client.get(f"{API}/people", headers=READER)
    assert reads() == []  # "agents": a reader's read is not logged
    put(client, {"queryLog": "all"})
    client.get(f"{API}/people", headers=READER)
    assert len(reads()) == 1


def test_the_decision_check_rules_follow_the_setting(client):
    put(client, {"requireUseCase": True, "unmappedImpact": "allow"})
    app = client.app
    eff = app.state.policy.effective()
    assert (eff.decision_requires_use_case, eff.decision_unmapped_impact) == (True, "allow")
    assert eff.decision_requires_attested is True  # not set here


def test_the_owners_rules_follow_the_setting(client):
    put(client, {"objectionBusinessDays": 8, "decisionNoticeDays": 30, "cadenceDays": {"authorities": 60}})
    assert meetings.OBJECTION_DAYS == 8 and notify.DECISION_WINDOW_DAYS == 30
    assert provenance.cadence_days("authorities", "limitAmount") == 60
    assert provenance.cadence_days("people", "email") == 180  # the others as they were
    put(client, {"cadenceDays": {"ownershipFields": 90}})
    assert provenance.cadence_days("authorities", "limitAmount") == 60  # kept
    assert provenance.cadence_days("systems", "businessOwner") == 90
    assert client.get(f"{API}/governance", headers=READER).json()["cadenceDays"]["authorities"] == 60
    # the objection window must be longer than the reminder (Notices: 3 business days)
    assert "reminded after 3" in put(client, {"objectionBusinessDays": 3}, 422)["detail"]


def test_one_time_zone_for_the_install(client):
    put(client, {"timeZone": "America/Chicago"})
    assert clock.zone_name() == "America/Chicago"
    assert client.get(f"{API}/usage/settings", headers=ADMIN).json()["timeZone"] == "America/Chicago"
    client.put(f"{API}/usage/settings", json={"timeZone": "Europe/London"}, headers=ADMIN)
    assert clock.zone_name() == "Europe/London"
    assert client.get(f"{API}/governance/settings", headers=ADMIN).json()["timeZone"] == "Europe/London"


def test_another_copy_of_the_service_applies_a_change(client):
    put(client, {"objectionBusinessDays": 7})
    store = client.app.state.usage.store
    other = policy.Policy(store, None, settings(), ttl=0)
    policy.reset_rules()
    assert other.current()["objectionBusinessDays"] == 7 and meetings.OBJECTION_DAYS == 7


def test_the_customer_name_is_set_on_the_usage_page(client):
    s = client.put(f"{API}/usage/settings", json={"customerName": "Example Health"}, headers=ADMIN).json()
    assert s["customerName"] == "Example Health"
    assert client.get(f"{API}/usage", headers=ADMIN).json()["install"]["customer"] == "Example Health"


def test_administration_has_a_governance_tab(client):
    page = client.get("/admin/").text
    assert 'data-tab="governance"' in page and 'id="governance-form"' in page
    assert "/api/v1/governance/settings" in client.get("/admin/app.js").text


def test_need_to_know_without_the_policy_still_works():
    s = Settings(rdf_store="memory", personal_fields="email")
    assert auth.personal_fields("people", s) == frozenset({"email"})
