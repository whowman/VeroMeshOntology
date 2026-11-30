"""A DataHub Actions action: tell VeroMesh when a dataset's lineage changes.

DataHub Actions (Apache-2.0) reads DataHub's change stream. With this action in a pipeline
(``veromesh-lineage.yaml``), every change to a dataset's ``upstreamLineage`` or
``dataPlatformInstance`` aspect, and every lineage change event, is gathered for a few seconds
and sent to VeroMesh as one ``POST /api/v1/catalog/lineage/changed`` with the datasets'
URNs. VeroMesh rolls the lineage up to system flows once the changes settle (service
``lineage.py``), so an ingestion run touching thousands of datasets causes one roll-up.

Config (the ``action.config`` of the pipeline)::

    url: https://veromesh.example.com          # VeroMesh's API
    token_url: https://login.microsoftonline.com/<tenant>/oauth2/v2.0/token
    client_id: <the app registration with VeroMesh's connector role>
    client_secret_env: VEROMESH_CLIENT_SECRET   # the secret, from this environment variable
    scope: api://<veromesh app>/.default
    batch_seconds: 10                           # how long to gather changes (default 10)

Without ``token_url`` the request is sent without a token (a development install with
sign-in off).
"""

from __future__ import annotations

import logging
import os
import threading
import time

import requests

try:  # the DataHub Actions framework, where this runs
    from datahub_actions.action.action import Action
except ImportError:  # pragma: no cover — tests use their own stand-in
    Action = object  # type: ignore[assignment,misc]

log = logging.getLogger("veromesh.lineage_action")

ASPECTS = {"upstreamLineage", "dataPlatformInstance"}


def lineage_urn(event_type: str, event: dict) -> str | None:
    """The dataset whose lineage this event changes, or None for events that do not matter."""
    if str(event.get("entityType", "")).lower() != "dataset":
        return None
    if event_type == "MetadataChangeLogEvent_v1" and event.get("aspectName") in ASPECTS:
        return event.get("entityUrn")
    if event_type == "EntityChangeEvent_v1" and str(event.get("category", "")).upper() == "LINEAGE":
        return event.get("entityUrn")
    return None


class Token:
    """An OAuth client-credentials token for VeroMesh, renewed before it expires."""

    def __init__(
        self, token_url: str | None, client_id: str | None, secret: str | None, scope: str | None
    ) -> None:
        self.token_url, self.client_id, self.secret, self.scope = token_url, client_id, secret, scope
        self._token: str | None = None
        self._expires = 0.0

    def header(self) -> dict:
        if not self.token_url:
            return {}
        if self._token is None or time.time() > self._expires - 60:
            r = requests.post(
                self.token_url,
                data={
                    "grant_type": "client_credentials",
                    "client_id": self.client_id,
                    "client_secret": self.secret,
                    "scope": self.scope,
                },
                timeout=30,
            )
            r.raise_for_status()
            body = r.json()
            self._token, self._expires = (
                body["access_token"],
                time.time() + float(body.get("expires_in", 300)),
            )
        return {"Authorization": f"Bearer {self._token}"}


class LineageChanged(Action):
    """Gathers lineage changes and tells VeroMesh, at most once every ``batch_seconds``."""

    def __init__(self, config: dict, post=requests.post) -> None:
        self.url = str(config["url"]).rstrip("/") + "/api/v1/catalog/lineage/changed"
        secret = os.environ.get(config.get("client_secret_env") or "VEROMESH_CLIENT_SECRET")
        self.token = Token(config.get("token_url"), config.get("client_id"), secret, config.get("scope"))
        self.batch = float(config.get("batch_seconds", 10))
        self._post = post
        self._pending: set[str] = set()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="veromesh-lineage", daemon=True)
        self._thread.start()

    @classmethod
    def create(cls, config_dict: dict, ctx=None) -> LineageChanged:
        return cls(config_dict)

    def act(self, event) -> None:
        """One event from DataHub's change stream (an EventEnvelope)."""
        body = event.event.to_obj() if hasattr(event.event, "to_obj") else dict(event.event)
        urn = lineage_urn(event.event_type, body)
        if urn:
            with self._lock:
                self._pending.add(urn)

    def flush(self) -> int:
        """Send what has gathered; returns how many datasets were reported."""
        with self._lock:
            urns, self._pending = sorted(self._pending), set()
        if not urns:
            return 0
        try:
            r = self._post(self.url, json={"urns": urns}, headers=self.token.header(), timeout=30)
            r.raise_for_status()
        except Exception as e:  # noqa: BLE001 — keep them for the next try
            log.warning("could not tell VeroMesh about %d lineage changes: %s", len(urns), e)
            with self._lock:
                self._pending.update(urns)
            return 0
        return len(urns)

    def _loop(self) -> None:
        while not self._stop.wait(self.batch):
            self.flush()

    def close(self) -> None:
        self._stop.set()
        self.flush()
