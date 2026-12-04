"""/health reports how long since the last signed-in request (for switching a dev install off when idle)."""

from __future__ import annotations

import time

from fastapi.testclient import TestClient
from test_auth import KEY, h, settings, token

from veromesh import auth
from veromesh.api import create_app


def test_health_counts_only_signed_in_requests(service):
    app = create_app(service, settings())
    app.state.verifier = auth.Verifier(settings(), key_for=lambda _t: KEY.public_key())
    c = TestClient(app)
    app.state.last_activity = time.time() - 3600
    assert c.get("/health").json()["idleSeconds"] >= 3599  # a health check is not activity
    c.get("/health", headers=h(token()))  # nor is one that carries a token
    assert c.get("/health").json()["idleSeconds"] >= 3599
    c.get("/api/v1/graph/aspects", headers=h(token(roles=("VeroMesh.Reader",))))
    assert c.get("/health").json()["idleSeconds"] <= 2
