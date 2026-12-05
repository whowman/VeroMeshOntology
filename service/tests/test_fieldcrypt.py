"""Field-level encryption of personal data (issue #35): personal fields are stored sealed in every
graph and staged changeset, read back in the clear through the API, matched at sign-in by a blind
index, and the data key is wrapped by a pluggable key-encryption key."""

from __future__ import annotations

import base64
import json
import secrets

import httpx
import pytest
from cryptography.exceptions import InvalidTag
from fastapi.testclient import TestClient

from veromesh import decisions as D
from veromesh import fieldcrypt as FC
from veromesh import provenance as prov
from veromesh.api import create_app
from veromesh.config import Settings

API = "/api/v1"
KEK = base64.b64encode(secrets.token_bytes(32)).decode()


@pytest.fixture(autouse=True)
def _off_afterwards():
    yield
    FC.use(None)


def sealed_settings(**kw) -> Settings:
    return Settings(rdf_store="memory", auth_disabled=True, field_encryption="local", **kw)


def load_example(client) -> None:
    items = client.get(f"{API}/examples/procure-to-pay").json()["items"]
    cs = client.post(f"{API}/changesets", json={"source": "p2p"}).json()["id"]
    client.post(f"{API}/changesets/{cs}/items", json={"items": items})
    assert client.post(f"{API}/changesets/{cs}/commit").status_code == 200


def stored_emails(store) -> list[str]:
    rows = store.query("SELECT ?o WHERE { GRAPH ?g { ?s <https://veromesh.ai/ontology/org#email> ?o } }")[
        "results"
    ]["bindings"]
    return [b["o"]["value"] for b in rows]


def people(client) -> list[dict]:
    got = client.get(f"{API}/people").json()
    return got["items"] if isinstance(got, dict) else got


def test_the_cipher_is_deterministic_and_bound_to_its_field():
    c = FC.Cipher(secrets.token_bytes(96), ["people.email"])
    a = c.seal("people.email", "Dana@Example.com")
    assert a == c.seal("people.email", "Dana@Example.com") and a.startswith("vmenc:1:people.email:")
    assert c.seal("people.email", a) == a  # sealing twice changes nothing
    assert c.open(a) == "Dana@Example.com"
    # The blind index ignores case; the ciphertext does not.
    b = c.seal("people.email", "dana@example.com")
    assert a != b and a.split(":")[3] == b.split(":")[3]
    # A token moved to another field does not open.
    moved = a.replace("people.email", "people.name")
    with pytest.raises(InvalidTag):
        c.open(moved)
    assert c.seal_entity("people", {"id": "x", "email": ["a@b.c"], "name": "A"})["name"] == "A"


def test_personal_fields_are_stored_sealed_and_read_in_the_clear(service, monkeypatch):
    monkeypatch.setenv("VEROMESH_FIELD_KEK", KEK)
    client = TestClient(create_app(service, sealed_settings(), decision_log=D.MemoryLog()))
    load_example(client)
    emails = stored_emails(service.store)
    assert emails and all(e.startswith("vmenc:1:people.email:") for e in emails)
    # Claims and the effective model hold no address in the clear either.
    dump = json.dumps(service.store.query("SELECT ?o WHERE { GRAPH ?g { ?s ?p ?o } }"))
    plain = [p["email"] for p in people(client) if p.get("email")]
    assert plain and "@" in plain[0] and not any(p in dump for p in plain)
    # The API, the steward screen and MCP see exactly what they saw before.
    dana = client.get(f"{API}/people/DanaExample").json()
    assert dana.get("email") is None or "@" in dana["email"]
    # Sign-in matching by email, in any case, through the blind index.
    holder = next(p for p in people(client) if p.get("email"))
    assert prov.person_matching(service.store, "email", holder["email"].upper()) == holder["id"]
    # A second load with the same values changes nothing: tokens are deterministic.
    cs = client.post(f"{API}/changesets", json={"source": "p2p"}).json()["id"]
    client.post(
        f"{API}/changesets/{cs}/items",
        json={"items": client.get(f"{API}/examples/procure-to-pay").json()["items"]},
    )
    staged = json.dumps(service.store.query("SELECT ?o WHERE { GRAPH ?g { ?s ?p ?o } }"))
    assert not any(p in staged for p in plain)  # staged items are sealed too
    report = client.post(f"{API}/changesets/{cs}/commit").json()
    assert (
        "conflicts" not in json.dumps(report.get("summary", {})) or report["summary"].get("conflicts", 0) == 0
    )
    assert client.get(f"{API}/admin/field-encryption").json()["wrappedBy"].startswith("local:")


def test_restart_rotation_and_a_wrong_key(service, monkeypatch):
    monkeypatch.setenv("VEROMESH_FIELD_KEK", KEK)
    client = TestClient(create_app(service, sealed_settings(), decision_log=D.MemoryLog()))
    load_example(client)
    before = stored_emails(service.store)
    # Rotate: a new wrapping key, the old one kept to unwrap; nothing is re-encrypted.
    new = base64.b64encode(secrets.token_bytes(32)).decode()
    monkeypatch.setenv("VEROMESH_FIELD_KEK", new)
    monkeypatch.setenv("VEROMESH_FIELD_KEK_PREVIOUS", KEK)
    client = TestClient(create_app(service, sealed_settings(), decision_log=D.MemoryLog()))
    r = client.post(f"{API}/admin/field-encryption/rewrap")
    assert r.status_code == 200, r.text
    assert stored_emails(service.store) == before
    # After the rewrap the old key is no longer needed.
    monkeypatch.delenv("VEROMESH_FIELD_KEK_PREVIOUS")
    client = TestClient(create_app(service, sealed_settings(), decision_log=D.MemoryLog()))
    assert any("@" in (p.get("email") or "") for p in people(client))
    # The wrong key stops the start rather than making a new one over sealed data.
    monkeypatch.setenv("VEROMESH_FIELD_KEK", KEK)
    with pytest.raises(FC.KeyError_):
        create_app(service, sealed_settings(), decision_log=D.MemoryLog())


def test_sealing_what_was_stored_before_encryption(service, monkeypatch):
    client = TestClient(
        create_app(
            service,
            Settings(rdf_store="memory", auth_disabled=True, field_encryption="off"),
            decision_log=D.MemoryLog(),
        )
    )
    load_example(client)
    plain = [p["email"] for p in people(client) if p.get("email")]
    assert any("@" in e for e in stored_emails(service.store))
    monkeypatch.setenv("VEROMESH_FIELD_KEK", KEK)
    log = D.MemoryLog()
    client = TestClient(create_app(service, sealed_settings(), decision_log=log))
    r = client.post(f"{API}/admin/field-encryption/seal-existing")
    assert r.status_code == 200, r.text
    assert r.json()["triples"] and r.json()["claims"]
    dump = json.dumps(service.store.query("SELECT ?o WHERE { GRAPH ?g { ?s ?p ?o } }"))
    assert not any(p in dump for p in plain)
    assert sorted(p["email"] for p in people(client) if p.get("email")) == sorted(plain)
    assert any(e.get("setting") == "field-encryption" for e in log.find())


def test_unknown_or_unencryptable_fields_stop_the_start(service, monkeypatch):
    monkeypatch.setenv("VEROMESH_FIELD_KEK", KEK)
    with pytest.raises(FC.KeyError_, match="only text fields"):
        create_app(service, sealed_settings(encrypted_fields="people.reportsTo"))
    with pytest.raises(FC.KeyError_, match="no field"):
        create_app(service, sealed_settings(encrypted_fields="people.shoeSize"))


def test_openbao_transit_wraps_the_key():
    keys: dict[str, bytes] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.headers["X-Vault-Token"] == "t"
        body = json.loads(req.content)
        op = req.url.path.split("/")[-2]
        if op == "encrypt":
            ct = f"vault:v1:{len(keys)}"
            keys[ct] = base64.b64decode(body["plaintext"])
            return httpx.Response(200, json={"data": {"ciphertext": ct}})
        if op == "decrypt":
            return httpx.Response(
                200, json={"data": {"plaintext": base64.b64encode(keys[body["ciphertext"]]).decode()}}
            )
        if op == "rewrap":
            ct = body["ciphertext"].replace("v1", "v2")
            keys[ct] = keys[body["ciphertext"]]
            return httpx.Response(200, json={"data": {"ciphertext": ct}})
        return httpx.Response(404)

    w = FC.OpenBaoWrapper(
        "https://bao:8200",
        "veromesh-fields",
        "t",
        None,
        http=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    dek = secrets.token_bytes(96)
    wrapped = w.wrap(dek)
    assert w.unwrap(wrapped) == dek and w.unwrap(w.rewrap(wrapped)) == dek


def test_azure_key_vault_wraps_the_key(tmp_path):
    token = tmp_path / "token"
    token.write_text("federated")
    store: dict[str, bytes] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "login.microsoftonline.com":
            assert b"client_assertion=federated" in req.content
            return httpx.Response(200, json={"access_token": "a", "expires_in": 3600})
        assert req.headers["Authorization"] == "Bearer a"
        body = json.loads(req.content)
        if req.url.path.endswith("/wrapkey"):
            store["w"] = FC._unb64(body["value"])
            return httpx.Response(
                200, json={"kid": "https://v.vault.azure.net/keys/k/abc", "value": FC._b64(b"wrapped")}
            )
        if req.url.path.endswith("/unwrapkey"):
            assert req.url.path.startswith("/keys/k/abc")
            return httpx.Response(200, json={"value": FC._b64(store["w"])})
        return httpx.Response(404)

    env = {"AZURE_TENANT_ID": "t", "AZURE_CLIENT_ID": "c", "AZURE_FEDERATED_TOKEN_FILE": str(token)}
    w = FC.AzureKeyVaultWrapper(
        "https://v.vault.azure.net/keys/k", http=httpx.Client(transport=httpx.MockTransport(handler)), env=env
    )
    dek = secrets.token_bytes(96)
    assert w.unwrap(w.wrap(dek)) == dek


def test_the_command_line_seals_what_was_stored_in_the_clear(monkeypatch, capsys):
    monkeypatch.setenv("VEROMESH_RDF_STORE", "memory")
    monkeypatch.setenv("VEROMESH_FIELD_ENCRYPTION", "local")
    monkeypatch.setenv("VEROMESH_FIELD_KEK", KEK)
    from veromesh.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setattr("veromesh.config.get_settings", lambda: Settings())
    assert FC.main(["seal-existing"]) == 0
    assert '"sealed"' in capsys.readouterr().out
    assert FC.main(["status"]) == 0 and '"on": true' in capsys.readouterr().out
    assert FC.main(["nonsense"]) == 2
