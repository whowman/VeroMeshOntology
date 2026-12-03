"""Help: a page for every panel of both screens, and a hover description on every control."""

from __future__ import annotations

import re
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient
from test_auth import KEY, settings

from veromesh import auth
from veromesh.api import create_app

SCREENS = ("steward", "admin")


@pytest.fixture
def client(service) -> TestClient:
    app = create_app(service, settings())
    app.state.verifier = auth.Verifier(settings(), key_for=lambda _t: KEY.public_key())
    return TestClient(app)


def tabs(page: str) -> list[str]:
    return re.findall(r'<section id="tab-([a-z0-9-]+)" class="tab"', page)


class Controls(HTMLParser):
    """Form controls and buttons, and whether each (or a label, fieldset or details around it)
    carries a description to show on hover."""

    WRAPS = ("label", "fieldset", "details")
    VOID = ("input", "br", "img", "meta", "link", "option", "hr")

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[tuple[str, dict]] = []
        self.bare: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("input", "select", "textarea", "button") and a.get("type") != "submit":
            described = "title" in a or any(t in self.WRAPS and "title" in at for t, at in self.stack)
            if not described:
                self.bare.append(
                    f"{tag} {a.get('id') or a.get('class') or a.get('data-tab')} (line {self.getpos()[0]})"
                )
        if tag not in self.VOID:
            self.stack.append((tag, a))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break


def test_every_panel_has_a_help_page(client):
    r = client.get("/help/")
    assert r.status_code == 200
    help_page = r.text
    ids = set(re.findall(r'<section id="([a-z0-9-]+)" class="help-page"', help_page))
    assert "start" in ids and "words" in ids
    for screen in SCREENS:
        panels = tabs(client.get(f"/{screen}/").text)
        assert panels, screen
        for tab in panels:
            assert f"{screen}-{tab}" in ids, f"No help page for the {screen} panel {tab}"
            assert f'href="#{screen}-{tab}"' in help_page, f"{screen}-{tab} is not in the contents"
    assert client.get("/help/help.css").status_code == 200
    assert client.get("/help/help.js").status_code == 200


def test_every_control_has_a_description(client):
    for screen in SCREENS:
        p = Controls()
        p.feed(client.get(f"/{screen}/").text)
        assert not p.bare, f"Controls on /{screen}/ with no hover description: {p.bare}"


def test_the_screens_open_help_beside_each_panel(client):
    vm = client.get("/common/vm.js").text
    assert "const VMHelp" in vm and "/help/" in vm and "help-btn" in vm
    css = client.get("/steward/app.css").text
    assert ".help-drawer" in css and ".help-btn" in css


def test_every_model_field_is_described(client):
    """The hover text on the Model map and the facts comes from the schema: none may be empty."""
    from test_galaxy import STEWARD

    fields = client.get("/api/v1/graph/fields", headers=STEWARD).json()
    assert fields
    for t, info in fields.items():
        assert info["help"], t
        for f in info["fields"]:
            assert f["help"], f"{t}.{f['field']} has no description"
