"""deploy/datahub-actions/veromesh_lineage_action.py: lineage changes in DataHub's change
stream, gathered and sent to VeroMesh as one request."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "veromesh_lineage_action", ROOT / "deploy" / "datahub-actions" / "veromesh_lineage_action.py"
)
A = importlib.util.module_from_spec(spec)
spec.loader.exec_module(A)

DS = "urn:li:dataset:(urn:li:dataPlatform:databricks,lake.bronze.ap_invoices,PROD)"


def mcl(aspect, urn=DS, entity="dataset"):
    return SimpleNamespace(
        event_type="MetadataChangeLogEvent_v1",
        event=SimpleNamespace(to_obj=lambda: {"entityType": entity, "entityUrn": urn, "aspectName": aspect}),
    )


def ece(category, urn=DS):
    return SimpleNamespace(
        event_type="EntityChangeEvent_v1",
        event={"entityType": "dataset", "entityUrn": urn, "category": category},
    )


class Post:
    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    def __call__(self, url, json, headers, timeout):
        if self.fail:
            raise ConnectionError("VeroMesh unreachable")
        self.sent.append((url, json, headers))
        return SimpleNamespace(raise_for_status=lambda: None)


@pytest.fixture
def action():
    post = Post()
    a = A.LineageChanged({"url": "https://veromesh.example.com/", "batch_seconds": 3600}, post=post)
    yield a, post
    a._stop.set()


def test_only_lineage_changes_to_datasets_are_sent(action):
    a, post = action
    for e in (
        mcl("upstreamLineage"),
        mcl("dataPlatformInstance", urn=DS.replace("bronze", "silver")),
        mcl("upstreamLineage"),  # the same dataset again: once
        mcl("ownership"),  # not lineage
        mcl("upstreamLineage", entity="dashboard"),
        ece("LINEAGE", urn=DS.replace("bronze", "gold")),
        ece("TAG"),
    ):
        a.act(e)
    assert a.flush() == 3
    url, body, headers = post.sent[0]
    assert url == "https://veromesh.example.com/api/v1/catalog/lineage/changed"
    assert body["urns"] == sorted(body["urns"]) and len(body["urns"]) == 3 and headers == {}
    assert a.flush() == 0 and len(post.sent) == 1  # nothing new: nothing sent


def test_a_failed_send_is_kept_for_the_next_one(action):
    a, post = action
    post.fail = True
    a.act(mcl("upstreamLineage"))
    assert a.flush() == 0
    post.fail = False
    assert a.flush() == 1 and post.sent[0][1]["urns"] == [DS]


def test_with_sign_in_it_sends_a_client_credentials_token(monkeypatch):
    monkeypatch.setenv("VEROMESH_CLIENT_SECRET", "s3cret")
    got = {}

    def token_post(url, data, timeout):
        got.update(data)
        return SimpleNamespace(
            raise_for_status=lambda: None, json=lambda: {"access_token": "tok", "expires_in": 3600}
        )

    monkeypatch.setattr(A.requests, "post", token_post)
    post = Post()
    a = A.LineageChanged(
        {
            "url": "https://vm",
            "token_url": "https://login/token",
            "client_id": "app",
            "scope": "api://vm/.default",
        },
        post=post,
    )
    a.act(mcl("upstreamLineage"))
    a.flush()
    a._stop.set()
    assert got == {
        "grant_type": "client_credentials",
        "client_id": "app",
        "client_secret": "s3cret",
        "scope": "api://vm/.default",
    }
    assert post.sent[0][2] == {"Authorization": "Bearer tok"}
