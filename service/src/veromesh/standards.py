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
separate.

Import reads the same standards back in as changeset items, so what comes in goes through the
usual checks, keeps its source and waits for its owners' attestation like any connector's:

- individuals of the meta-model's classes, or of the customer's own classes declared as
  subclasses (``rdfs:subClassOf``) or equivalents (``owl:equivalentClass``) of them;
- a SKOS concept scheme as a hierarchy of one type (a business capability map, objectives or
  processes), each concept under its ``skos:broader``;
- everything else (classes, properties and concepts that fit no type) is reported, not loaded,
  for a steward to place.
"""

from __future__ import annotations

import re
from collections import Counter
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


# ---------------------------------------------------------------------------- import

#: Types a SKOS concept scheme may be read as: each concept an entity, its broader the parent.
SKOS_AS = {"capabilities": "Parent capability", "objectives": "Parent objective", "processes": None}
PARSE = {"turtle": "turtle", "jsonld": "json-ld", "xml": "xml", "nt": "nt"}
OURS = (str(E.ORG), str(E.VMO), "https://veromesh.ai/ontology/")
STANDARD = (str(RDF), str(RDFS), str(OWL), str(SKOS), str(DCTERMS), "http://www.w3.org/2001/XMLSchema#")


def parse(text: str, fmt: str) -> Graph:
    if fmt not in PARSE:
        raise ValueError(f"format is one of: {', '.join(PARSE)}.")
    try:
        return Graph().parse(data=text, format=PARSE[fmt])
    except Exception as exc:  # noqa: BLE001 - any parser error is the sender's to fix
        raise ValueError(f"That is not valid {fmt}: {str(exc)[:300]}") from exc


def _id(base: str, iri) -> str:
    """An entity ID from an IRI: its local name, made to fit VeroMesh's ID rules."""
    raw = E.local_id(base, iri)
    rid = re.sub(r"[^A-Za-z0-9._-]+", "-", raw).strip("-.")[:128] or "item"
    return rid if re.match(r"^[A-Za-z0-9]", rid) else "x" + rid[:127]


def _text(g: Graph, s, *props) -> str | None:
    """The first of ``props`` that ``s`` has, in English (or untagged) if there is one."""
    for p in props:
        vals = list(g.objects(s, p))
        for o in vals:
            if (getattr(o, "language", None) or "en").startswith("en"):
                return str(o)
        if vals:
            return str(vals[0])
    return None


def _class_map(g: Graph) -> tuple[dict, dict]:
    """Each class in ``g`` (the meta-model's own, or a customer class declared a subclass or
    equivalent of one) with the type it maps to; and the customer classes that were mapped."""
    known = {sheet.cls: t for t, sheet in E.TYPES.items() if sheet.cls is not None}
    for c in E.POLICY_TYPES.values():
        known[c] = "policies"
    theirs: dict = {}
    changed = True
    while changed:
        changed = False
        for sub, sup in [*g.subject_objects(RDFS.subClassOf), *g.subject_objects(OWL.equivalentClass)]:
            for a, b in ((sub, sup), (sup, sub)) if (sub, OWL.equivalentClass, sup) in g else ((sub, sup),):
                if b in known and a not in known and isinstance(a, URIRef):
                    known[a] = known[b]
                    theirs[str(a)] = known[b]
                    changed = True
    return known, theirs


def read(g: Graph, base: str, *, skos_as: str | None = None) -> dict:
    """Changeset items for what in ``g`` fits the meta-model, and a report of what does not."""
    if skos_as is not None and skos_as not in SKOS_AS:
        raise ValueError(f"skosAs is one of: {', '.join(SKOS_AS)}.")
    known, theirs = _class_map(g)
    items: list[dict] = []
    taken: set = set()
    mapped: Counter = Counter()
    for t in E.TYPES:
        if E.TYPES[t].cls is None and t != "policies":
            continue
        classes = [c for c, tt in known.items() if tt == t]
        subjects = sorted(
            {s for c in classes for s in g.subjects(RDF.type, c) if isinstance(s, URIRef)}, key=str
        )
        for s in subjects:
            if s in taken:
                continue
            ent = E.to_entity(g, s, t, base)
            ent = {k: v for k, v in ent.items() if v not in (None, "", [])}
            if E.TYPES[t].keyed:
                ent["id"] = _id(base, s)
            else:
                ent.pop("id", None)  # rows without their own ID (impacts): generated from content
            if not ent.get("name"):
                name = _text(g, s, SKOS.prefLabel, RDFS.label, DCTERMS.title)
                if name:
                    ent["name"] = name
            items.append({"type": t, "op": "upsert", "entity": ent})
            taken.add(s)
            mapped[t] += 1
    concepts = [c for c in g.subjects(RDF.type, SKOS.Concept) if isinstance(c, URIRef) and c not in taken]
    if skos_as:
        header = SKOS_AS[skos_as]
        parent = E.field_key(E.TYPES[skos_as].col(header)) if header else None
        definition = next((E.field_key(c) for c in E.TYPES[skos_as].cols if c.prop == SKOS.definition), None)
        for c in sorted(concepts, key=str):
            ent = {"id": _id(base, c), "name": _text(g, c, SKOS.prefLabel, RDFS.label) or _id(base, c)}
            note = _text(g, c, SKOS.definition, SKOS.scopeNote)
            if note and definition:
                ent[definition] = note
            up = next(iter(g.objects(c, SKOS.broader)), None)
            if up is None:
                up = next((x for x in g.subjects(SKOS.narrower, c)), None)
            if up is not None and parent:
                ent[parent] = _id(base, up)
            items.append({"type": skos_as, "op": "upsert", "entity": ent})
            taken.add(c)
            mapped[skos_as] += 1
        concepts = []
    # What fits no type: classes (with how many individuals each has), properties the meta-model
    # does not have (not loaded, even on entities that were), and SKOS concepts when no type was
    # chosen for them.
    declared = {c for c in g.subjects(RDF.type, OWL.Class)} | {c for c in g.subjects(RDF.type, RDFS.Class)}
    used = {o for s, o in g.subject_objects(RDF.type) if s not in taken}
    unmapped_classes = []
    for c in sorted(declared | used, key=str):
        if not isinstance(c, URIRef) or c in known or str(c).startswith(STANDARD) or str(c).startswith(OURS):
            continue
        n = sum(1 for _ in g.subjects(RDF.type, c))
        unmapped_classes.append(
            {"iri": str(c), "label": _text(g, c, RDFS.label, SKOS.prefLabel), "individuals": n}
        )
    props = Counter(
        str(p) for _, p, _ in g if not str(p).startswith(STANDARD) and not str(p).startswith(OURS)
    )
    return {
        "items": items,
        "mapped": dict(mapped),
        "classesMapped": theirs,
        "unmapped": {
            "classes": unmapped_classes,
            "properties": [{"iri": p, "uses": n} for p, n in props.most_common(200)],
            "concepts": len(concepts),
            "schemes": [str(x) for x in g.subjects(RDF.type, SKOS.ConceptScheme)] if concepts else [],
        },
    }
