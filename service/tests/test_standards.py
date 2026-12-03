"""Standards export (issue #141): the model as OWL 2 / RDF and its vocabulary as SKOS."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from rdflib import Graph, URIRef
from rdflib.namespace import OWL, RDF, SKOS
from test_auth import API, KEY, h, load_example, settings, token

from veromesh import auth, entities, standards
from veromesh.api import create_app

STEWARD = h(token(roles=("VeroMesh.Steward",)))
READER = h(token(roles=("VeroMesh.Reader",)))


@pytest.fixture
def client(service) -> TestClient:
    app = create_app(service, settings())
    app.state.verifier = auth.Verifier(settings(), key_for=lambda _t: KEY.public_key())
    c = TestClient(app)
    load_example(c)
    return c


def parse(text: str, fmt: str = "turtle") -> Graph:
    return Graph().parse(data=text, format=fmt)


@pytest.mark.parametrize(
    ("fmt", "media", "rdflib_name"),
    [
        ("turtle", "text/turtle", "turtle"),
        ("jsonld", "application/ld+json", "json-ld"),
        ("xml", "application/rdf+xml", "xml"),
        ("nt", "application/n-triples", "nt"),
    ],
)
def test_the_model_exports_in_every_format(client, fmt, media, rdflib_name):
    r = client.get(f"{API}/export/model", params={"format": fmt}, headers=STEWARD)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith(media)
    assert "attachment" in r.headers["content-disposition"]
    g = parse(r.text, rdflib_name)
    erp = URIRef(settings().instance_base + "Erp")
    assert (erp, RDF.type, entities.TYPES["systems"].cls) in g
    assert (erp, RDF.type, OWL.NamedIndividual) in g
    assert any(g.subjects(RDF.type, OWL.Ontology))


def test_every_format_holds_the_same_model(client):
    graphs = {
        f: parse(client.get(f"{API}/export/model", params={"format": f}, headers=STEWARD).text, n)
        for f, n in (("turtle", "turtle"), ("jsonld", "json-ld"), ("xml", "xml"), ("nt", "nt"))
    }
    sizes = {f: len(g) for f, g in graphs.items()}
    assert len(set(sizes.values())) == 1, sizes


def test_need_to_know_applies(client):
    personal = auth.personal_fields("people", settings(), auth.Caller("r", frozenset({"VeroMesh.Reader"})))
    if not personal:
        pytest.skip("no personal fields hidden from a reader")
    full = parse(client.get(f"{API}/export/model", headers=STEWARD).text)
    seen = parse(client.get(f"{API}/export/model", headers=READER).text)
    assert len(seen) < len(full)
    props = {
        E.prop
        for E in entities.TYPES["people"].cols
        if E.prop is not None and entities.field_key(E) in personal
    }
    people = set(seen.subjects(RDF.type, entities.TYPES["people"].cls))
    assert people
    assert not any((p, prop, None) in seen for p in people for prop in props)


def test_the_ontology_comes_along_on_request(client):
    bare = parse(client.get(f"{API}/export/model", headers=STEWARD).text)
    full = parse(client.get(f"{API}/export/model", params={"ontology": "true"}, headers=STEWARD).text)
    org = URIRef("https://veromesh.ai/ontology/org")
    assert (org, RDF.type, OWL.Ontology) not in bare
    assert (org, RDF.type, OWL.Ontology) in full
    assert (entities.TYPES["systems"].cls, RDF.type, OWL.Class) in full


def test_the_vocabulary_is_skos(client):
    r = client.get(f"{API}/export/vocabulary", headers=STEWARD)
    assert r.status_code == 200
    g = parse(r.text)
    schemes = set(g.subjects(RDF.type, SKOS.ConceptScheme))
    base = settings().instance_base
    assert URIRef(base + "vocabulary/entity-types") in schemes
    assert URIRef(base + "vocabulary/capabilities") in schemes
    # Every concept is in a scheme and has a label; each entity type matches its OWL class.
    for c in g.subjects(RDF.type, SKOS.Concept):
        assert (c, SKOS.inScheme, None) in g and (c, SKOS.prefLabel, None) in g
    systems = URIRef(base + "vocabulary/entity-types/systems")
    assert (systems, SKOS.exactMatch, entities.TYPES["systems"].cls) in g
    # A list of allowed values becomes its own scheme.
    assert any("objectives/level" in str(s) for s in schemes)


def test_hierarchies_use_broader_and_narrower():
    from veromesh.provenance import Resolved

    def r(t, i, **v):
        return Resolved(type=t, id=i, values={"name": i, **v}, claims=[], proposals={})

    key = entities.field_key(entities.TYPES["capabilities"].col("Parent capability"))
    resolved = {
        ("capabilities", "Finance"): r("capabilities", "Finance"),
        ("capabilities", "Payables"): r("capabilities", "Payables", **{key: "Finance"}),
    }
    g = standards.vocabulary(resolved, "urn:x:")
    fin, pay = URIRef("urn:x:Finance"), URIRef("urn:x:Payables")
    assert (pay, SKOS.broader, fin) in g and (fin, SKOS.narrower, pay) in g
    assert (fin, SKOS.topConceptOf, URIRef("urn:x:vocabulary/capabilities")) in g
    assert (pay, SKOS.topConceptOf, None) not in g


def test_a_bad_format_is_refused(client):
    for path in ("model", "vocabulary"):
        r = client.get(f"{API}/export/{path}", params={"format": "csv"}, headers=STEWARD)
        assert r.status_code == 422
        assert "turtle" in json.dumps(r.json())
