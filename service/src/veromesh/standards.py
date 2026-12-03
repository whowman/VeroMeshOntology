"""Standards export (issue #141): the organizational model as W3C standards, so other tools can
read it without VeroMesh.

- The model: every entity of the effective model as OWL 2 individuals of the meta-model's classes,
  in RDF (Turtle, JSON-LD, RDF/XML or N-Triples), with the meta-model's own OWL ontology alongside
  on request. Need to know applies: personal fields the caller has no need for are left out.
- The vocabulary: SKOS concept schemes. The entity types (each a concept matched to its OWL
  class), every list of allowed values (an objective's level, a policy's type), and the model's own
  hierarchies: the business capability map (each capability under its parent) and the objectives
  (each under the objective it rolls up to).

What VeroMesh holds is the organizational context layer (who owns what, what they are trying to
achieve, what depends on it), not a taxonomy of data entities; a customer's semantic layer stays
separate. Import (classes, properties and SKOS concepts into the meta-model's types) is next.
"""

from __future__ import annotations

from pathlib import Path

from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import DCTERMS, OWL, RDF, RDFS, SKOS

from . import entities as E

FORMATS = {
    "turtle": ("turtle", "text/turtle", "ttl"),
    "jsonld": ("json-ld", "application/ld+json", "jsonld"),
    "xml": ("xml", "application/rdf+xml", "rdf"),
    "nt": ("nt", "application/n-triples", "nt"),
}
#: The meta-model's own OWL files, sent with the model on request (``ontology=true``).
ONTOLOGY_FILES = ("veromesh-core.ttl", "veromesh-org.ttl")
#: Hierarchies in the model that read naturally as SKOS: type, the field naming the parent.
HIERARCHIES = {"capabilities": "Parent capability", "objectives": "Parent objective"}


def check_format(fmt: str) -> tuple[str, str, str]:
    if fmt not in FORMATS:
        raise ValueError(f"format is one of: {', '.join(FORMATS)}.")
    return FORMATS[fmt]


def _bind(g: Graph, base: str) -> Graph:
    g.bind("org", E.ORG)
    g.bind("vmo", E.VMO)
    g.bind("skos", SKOS)
    g.bind("owl", OWL)
    g.bind("dcterms", DCTERMS)
    g.bind("inst", Namespace(base))
    return g


def model(resolved: dict, base: str, hidden, *, ontology_dir: str | None = None) -> Graph:
    """The effective model as OWL 2 individuals. ``hidden(type) -> fields`` the caller may not see;
    ``ontology_dir``: add the meta-model's ontology too."""
    index = {rid: t for (t, rid) in resolved}
    g = _bind(Graph(), base)
    doc = URIRef(base + "model")
    g.add((doc, RDF.type, OWL.Ontology))
    g.add((doc, RDFS.label, Literal("Organizational model (VeroMesh export)")))
    g.add((doc, OWL.imports, URIRef(str(E.ORG).rstrip("#"))))
    for (t, rid), r in sorted(resolved.items()):
        if t not in E.TYPES:
            continue
        drop = hidden(t)
        values = {k: v for k, v in r.values.items() if k not in drop}
        conv = E.to_triples(t, {"id": rid, **values}, base, index.get, partial=True)
        for triple in conv.triples:
            g.add(triple)
        g.add((conv.subject, RDF.type, OWL.NamedIndividual))
    if ontology_dir:
        for name in ONTOLOGY_FILES:
            f = Path(ontology_dir) / name
            if f.exists():
                g.parse(f, format="turtle")
    return g


def _label(r) -> str | None:
    v = r.values.get("name") or r.values.get("label")
    return str(v) if v else None


def vocabulary(resolved: dict, base: str) -> Graph:
    """SKOS concept schemes: the entity types, each list of allowed values, and the model's
    capability map and objectives as hierarchies."""
    g = _bind(Graph(), base)
    voc = Namespace(base + "vocabulary/")

    def scheme(key: str, label: str, note: str = "") -> URIRef:
        s = voc[key]
        g.add((s, RDF.type, SKOS.ConceptScheme))
        g.add((s, SKOS.prefLabel, Literal(label, lang="en")))
        if note:
            g.add((s, SKOS.definition, Literal(note, lang="en")))
        return s

    def concept(iri: URIRef, sch: URIRef, label: str, *, note: str = "", top: bool = True) -> URIRef:
        g.add((iri, RDF.type, SKOS.Concept))
        g.add((iri, SKOS.inScheme, sch))
        g.add((iri, SKOS.prefLabel, Literal(label, lang="en")))
        if note:
            g.add((iri, SKOS.definition, Literal(note, lang="en")))
        if top:
            g.add((iri, SKOS.topConceptOf, sch))
            g.add((sch, SKOS.hasTopConcept, iri))
        return iri

    types = scheme("entity-types", "Entity types", "The kinds of entity in the organizational model.")
    for t, sheet in E.TYPES.items():
        c = concept(voc[f"entity-types/{t}"], types, sheet.name, note=sheet.help)
        if sheet.cls is not None:
            g.add((c, SKOS.exactMatch, sheet.cls))
        for col in sheet.cols:
            if col.kind not in ("str_enum", "iri_enum") or not col.values:
                continue
            key = f"{t}/{E.field_key(col)}"
            sch = scheme(key, f"{sheet.name}: {col.header}", col.help)
            values = col.values.items() if isinstance(col.values, dict) else ((v, None) for v in col.values)
            for value, iri in values:
                vc = concept(voc[f"{key}/{_slug(value)}"], sch, str(value))
                if iri is not None:
                    g.add((vc, SKOS.exactMatch, iri))

    for t, header in HIERARCHIES.items():
        sheet = E.TYPES[t]
        parent = E.field_key(sheet.col(header))
        sch = scheme(t, sheet.name, sheet.help)
        for (tt, rid), r in sorted(resolved.items()):
            if tt != t:
                continue
            up = r.values.get(parent)
            up = up[0] if isinstance(up, list) and up else up
            c = concept(E.iri_for(base, rid), sch, _label(r) or rid, top=not up)
            if up:
                g.add((c, SKOS.broader, E.iri_for(base, str(up))))
                g.add((E.iri_for(base, str(up)), SKOS.narrower, c))
    return g


def _slug(v) -> str:
    return "".join(ch if ch.isalnum() else "-" for ch in str(v)).strip("-").lower() or "value"


def serialize(g: Graph, fmt: str) -> tuple[str, str, str]:
    """``(text, media type, file extension)``."""
    name, media, ext = check_format(fmt)
    return g.serialize(format=name), media, ext
