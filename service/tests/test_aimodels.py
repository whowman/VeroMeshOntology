"""The AI model setting: where each model comes from, a warning (not a refusal) for models from
developers based in China, and the check of the endpoint."""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient
from test_auth import API, KEY, h, settings, token

from veromesh import aimodels, auth
from veromesh.api import create_app

ADMIN = h(token(roles=("VeroMesh.Admin",)))
READER = h(token(roles=("VeroMesh.Reader",)))


@pytest.mark.parametrize(
    ("name", "status", "family"),
    [
        ("openai/gpt-oss-20b", "reference", "gpt-oss"),
        ("granite3.3:8b", "reference", "Granite"),
        ("mistralai/Mistral-Small-3.2-24B-Instruct-2506", "allowed", "Mistral"),
        ("phi4", "allowed", "Phi"),
        ("llama3.1:8b", "review", "Llama"),
        ("gemma3:12b", "review", "Gemma"),
        ("Qwen/Qwen2.5-7B-Instruct", "caution", "Qwen"),
        ("deepseek-ai/DeepSeek-R1-Distill-Llama-8B", "caution", "DeepSeek"),  # placed by its base
        ("moonshotai/Kimi-K2-Instruct", "caution", "Kimi"),
        ("our-azure-deployment", "unknown", None),
    ],
)
def test_where_a_model_comes_from(name, status, family):
    c = aimodels.classify(name)
    assert (c["status"], c["family"]) == (status, family)
    assert ("warning" in c) == (status in ("caution", "review", "unknown"))


def test_the_reference_is_never_a_caution_model():
    assert all(aimodels.classify(r["model"])["status"] == "reference" for r in aimodels.REFERENCE)


@pytest.fixture
def client(service) -> TestClient:
    app = create_app(service, settings())
    app.state.verifier = auth.Verifier(settings(), key_for=lambda _t: KEY.public_key())
    return TestClient(app)


def test_a_caution_model_is_allowed_once_confirmed_and_logged(client):
    assert client.get(f"{API}/ai/model", headers=READER).status_code == 403
    body = {"endpoint": "https://gateway.example.com/v1", "model": "qwen2.5:7b", "enabled": True}
    r = client.put(f"{API}/ai/model", json=body, headers=ADMIN)
    assert r.status_code == 409 and r.json()["detail"]["needsConfirm"]
    assert "China" in r.json()["detail"]["warning"]
    r = client.put(f"{API}/ai/model", json={**body, "confirm": True}, headers=ADMIN)
    assert r.status_code == 200
    got = r.json()
    assert got["classification"]["status"] == "caution" and got["confirmedBy"] and not got["keySet"]
    log = client.get(f"{API}/decisions", params={"kind": "configuration"}, headers=ADMIN).json()
    items = log["items"] if isinstance(log, dict) else log
    entry = next(e for e in items if e.get("setting") == "ai-model")
    assert entry["value"]["modelStatus"] == "caution" and "China" in entry["value"]["warning"]
    # Switching to a reference model needs no confirmation and clears the old one.
    got = client.put(f"{API}/ai/model", json={"model": "gpt-oss-20b"}, headers=ADMIN).json()
    assert got["classification"]["status"] == "reference" and "confirmedBy" not in got


def test_bad_settings_are_refused(client):
    for body in ({"endpoint": "not a url"}, {"nope": 1}, {"enabled": True}):
        assert client.put(f"{API}/ai/model", json=body, headers=ADMIN).status_code == 422


def test_the_check_lists_models_and_asks_one_question():
    def answer(req: httpx.Request) -> httpx.Response:
        assert req.headers["authorization"] == "Bearer k"
        if req.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "gpt-oss-20b"}, {"id": "deepseek-r1:8b"}]})
        return httpx.Response(200, json={"model": "gpt-oss-20b", "choices": [{"message": {"content": "OK"}}]})

    out = aimodels.probe("https://gw.example.com", "gpt-oss-20b", "k", transport=httpx.MockTransport(answer))
    assert out["reachable"] and out["answer"]["ok"] and out["answer"]["reply"] == "OK"
    assert {m["model"]: m["status"] for m in out["models"]} == {
        "deepseek-r1:8b": "caution",
        "gpt-oss-20b": "reference",
    }
    down = aimodels.probe(
        "https://gw.example.com",
        "x",
        None,
        transport=httpx.MockTransport(lambda r: httpx.Response(401, text="no")),
    )
    assert not down["reachable"] and "401" in down["error"]
