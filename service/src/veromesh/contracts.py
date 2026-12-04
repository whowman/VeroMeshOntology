"""Data contracts: what a data product promises its consumers, imported from Open Data
Contract Standard (ODCS) documents, each field bound to the business data element it carries.

ODCS (v3) describes a contract as objects in ``schema``, each with ``properties``: a name, a
``logicalType``, ``required``, a ``classification``, and links outward. VeroMesh keeps one
*data contract* per version (by the document's ``id``) for one data product, and one *contract
field* per property (``object.property``, nested properties joined with dots). A field is bound to
a data element by, in order:

1. a custom property ``dataElement`` (or ``businessElement``) naming the element's ID or name;
2. an ``authoritativeDefinitions`` link (``businessDefinition`` or ``glossaryTerm``) that is one
   of the element's catalog terms, or ends with its ID;
3. a tag that is one of the element's catalog terms (``urn:li:tag:X`` and the tag ``X``) or its ID;
4. the property's ``businessName`` matching the element's name.

Fields that bind to nothing, that carry an element the data product does not list as one it
contains, or that the contract classifies as less sensitive than the element are findings for the
data product's owner (findings.py: ``contract-field-unbound``, ``contract-element-not-in-product``,
``contract-less-sensitive``).
"""

from __future__ import annotations

import re
from typing import Any

import yaml

from . import entities as E

LOGICAL_TYPES = ("string", "number", "integer", "date", "timestamp", "time", "boolean", "object", "array")
STATUSES = ("proposed", "draft", "active", "deprecated", "retired")
#: Sensitivity, lowest first; ODCS classifications are matched to these by name.
LEVELS = ("Public", "Internal", "Confidential", "Restricted")
ELEMENT_KEYS = ("dataelement", "businesselement", "veromeshdataelement", "data_element", "business_element")
MAX_FIELDS = 5_000


def _slug(s: str) -> str:
    out = re.sub(r"[^A-Za-z0-9._-]+", "-", str(s)).strip("-._")
    return out[:120] or "contract"


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(s or "").lower())


def parse(data: bytes) -> dict:
    """An ODCS v3 document (YAML or JSON), checked enough to read: refused with a reason otherwise."""
    try:
        doc = yaml.safe_load(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise ValueError(f"Not a YAML or JSON document: {str(exc)[:200]}") from exc
    if not isinstance(doc, dict):
        raise ValueError("An ODCS contract is a YAML mapping with apiVersion, kind, id and schema.")
    if str(doc.get("kind", "")).lower() != "datacontract":
        raise ValueError("Not an ODCS data contract: kind should be DataContract.")
    api = str(doc.get("apiVersion", ""))
    if not api.startswith("v3"):
        raise ValueError(
            f"ODCS {api or 'without apiVersion'}: VeroMesh reads ODCS v3 (apiVersion v3.x). Convert older contracts with the ODCS tools first."
        )
    if not doc.get("id"):
        raise ValueError("The contract has no id: ODCS v3 requires one.")
    if not isinstance(doc.get("schema") or [], list):
        raise ValueError("schema is a list of objects, each with its properties.")
    return doc


def _properties(obj: dict, prefix: str, depth: int = 0):
    for p in obj.get("properties") or []:
        if not isinstance(p, dict) or not p.get("name"):
            continue
        name = f"{prefix}.{p['name']}"
        yield name, p
        if depth < 3 and p.get("properties"):
            yield from _properties(p, name, depth + 1)
        items = p.get("items")
        if depth < 3 and isinstance(items, dict) and items.get("properties"):
            yield from _properties(items, name, depth + 1)


def _elements(resolved: dict) -> list[dict]:
    out = []
    for (t, rid), r in resolved.items():
        if t == "data-elements":
            v = r.values
            terms = v.get("catalogTerms") or []
            terms = terms if isinstance(terms, list) else [terms]
            out.append(
                {
                    "id": rid,
                    "name": v.get("name") or rid,
                    "terms": [str(x) for x in terms],
                    "sensitivity": v.get("sensitivity"),
                }
            )
    return out


def _custom(p: dict) -> dict[str, str]:
    out = {}
    for c in p.get("customProperties") or []:
        if isinstance(c, dict) and c.get("property") is not None:
            out[_norm(c["property"])] = str(c.get("value") or "")
    return out


def bind(p: dict, elements: list[dict]) -> tuple[str | None, str | None]:
    """The data element a property carries, and how it was found (see the module notes)."""
    by_id = {e["id"]: e for e in elements}
    by_name = {_norm(e["name"]): e for e in elements}
    custom = _custom(p)
    for k in ELEMENT_KEYS:
        v = custom.get(_norm(k))
        if v:
            hit = by_id.get(v) or by_name.get(_norm(v))
            if hit:
                return hit["id"], "custom property"
    for d in p.get("authoritativeDefinitions") or []:
        if not isinstance(d, dict) or str(d.get("type", "")).lower() not in (
            "businessdefinition",
            "glossaryterm",
        ):
            continue
        url = str(d.get("url") or "")
        for e in elements:
            if url in e["terms"] or any(url.rstrip("/").endswith(sep + e["id"]) for sep in ("/", "#", ":")):
                return e["id"], "authoritative definition"
    for tag in p.get("tags") or []:
        tag = str(tag)
        for e in elements:
            if tag == e["id"] or tag in e["terms"] or f"urn:li:tag:{tag}" in e["terms"]:
                return e["id"], "tag"
    bn = p.get("businessName")
    if bn and _norm(bn) in by_name:
        return by_name[_norm(bn)]["id"], "business name"
    return None, None


def _product(doc: dict, resolved: dict, hint: str | None) -> str:
    products = {rid: r.values for (t, rid), r in resolved.items() if t == "data-products"}
    want = hint or doc.get("dataProduct")
    if not want:
        raise ValueError(
            "Which data product is this contract for? Give dataProduct (its ID), or set dataProduct in the contract."
        )
    if want in products:
        return want
    for rid, v in products.items():
        if _norm(v.get("name")) == _norm(want) or v.get("catalogUrn") == want:
            return rid
    raise ValueError(f"No data product '{want}' in the model: give dataProduct as the ID of one.")


def level(s: Any) -> int | None:
    """A sensitivity (or an ODCS classification) as a rank, lowest first; None if not one."""
    if s is None:
        return None
    word = str(s).rsplit("#", 1)[-1].rsplit("/", 1)[-1].lower()
    for i, name in enumerate(LEVELS):
        if word == name.lower():
            return i
    return None


def read(doc: dict, resolved: dict, data_product: str | None = None) -> dict:
    """The contract and its fields as changeset items, with each field's binding and the problems
    found, against the model as it stands."""
    product = _product(doc, resolved, data_product)
    contains = set(resolved[("data-products", product)].values.get("containsDataElements") or [])
    elements = _elements(resolved)
    by_id = {e["id"]: e for e in elements}
    cid = _slug(doc["id"])
    status = str(doc.get("status") or "").lower() or None
    contract = {
        "id": cid,
        "name": doc.get("name") or doc.get("dataProduct") or doc["id"],
        "dataProduct": product,
        "odcsId": str(doc["id"]),
    }
    if doc.get("version"):
        contract["version"] = str(doc["version"])
    notes: list[str] = []
    if status in STATUSES:
        contract["status"] = status
    elif status:
        notes.append(f"Status '{status}' is not one of ODCS's ({', '.join(STATUSES)}): left out.")
    fields, report = [], []
    for obj in doc.get("schema") or []:
        if not isinstance(obj, dict) or not obj.get("name"):
            continue
        for name, p in _properties(obj, obj["name"]):
            if len(fields) >= MAX_FIELDS:
                notes.append(f"More than {MAX_FIELDS} fields: the rest left out.")
                break
            element, how = bind(p, elements)
            f: dict[str, Any] = {"id": _slug(f"{cid}.{name}"), "dataContract": cid, "field": name}
            problems = []
            if element:
                f["dataElement"] = element
                if element not in contains:
                    problems.append("its data product does not list this element as one it contains")
            else:
                problems.append("bound to no data element")
            lt = str(p.get("logicalType") or "").lower()
            if lt in LOGICAL_TYPES:
                f["logicalType"] = lt
            elif lt:
                problems.append(f"logical type '{lt}' is not one of ODCS's")
            if p.get("required") is not None:
                f["required"] = bool(p.get("required"))
            cls = p.get("classification")
            lv = level(cls)
            if lv is not None:
                f["classification"] = LEVELS[lv]
                el = level(by_id[element]["sensitivity"]) if element else None
                if el is not None and lv < el:
                    problems.append(f"classified {LEVELS[lv]}, below its element's {LEVELS[el]}")
            elif cls:
                problems.append(f"classification '{cls}' is not one of {', '.join(LEVELS)}")
            fields.append(f)
            report.append({"field": name, "dataElement": element, "boundBy": how, "problems": problems})
    for f in [contract, *fields]:
        if not E.ID_PATTERN.match(f["id"]):
            raise ValueError(f"'{f['id']}' cannot be an ID: shorten the contract's id or field names.")
    items = [{"type": "data-contracts", "op": "upsert", "entity": contract}]
    items += [{"type": "contract-fields", "op": "upsert", "entity": f} for f in fields]
    return {
        "contract": contract,
        "fields": report,
        "bound": sum(1 for r in report if r["dataElement"]),
        "unbound": sum(1 for r in report if not r["dataElement"]),
        "notes": notes,
        "items": items,
    }


def problems(resolved: dict) -> list[dict]:
    """Contract fields that need their data product's owner: unbound, carrying an element the
    product does not contain, or classified below their element's sensitivity."""
    out = []
    for (t, fid), r in resolved.items():
        if t != "contract-fields":
            continue
        v = r.values
        c = resolved.get(("data-contracts", v.get("dataContract") or ""))
        if not c or (c.values.get("status") in ("retired",)):
            continue
        dp = c.values.get("dataProduct")
        prod = resolved.get(("data-products", dp or ""))
        owner = c.values.get("ownerRole") or (prod.values.get("ownerRole") if prod else None)
        base = {
            "field": fid,
            "fieldName": v.get("field"),
            "contract": c.values.get("name") or v.get("dataContract"),
            "dataProduct": dp,
            "ownerRole": owner,
        }
        el = v.get("dataElement")
        if not el:
            out.append({**base, "kind": "contract-field-unbound", "severity": "info"})
            continue
        if prod and el not in (prod.values.get("containsDataElements") or []):
            out.append(
                {**base, "kind": "contract-element-not-in-product", "severity": "medium", "element": el}
            )
        er = resolved.get(("data-elements", el))
        lf, le = level(v.get("classification")), level(er.values.get("sensitivity") if er else None)
        if lf is not None and le is not None and lf < le:
            out.append(
                {
                    **base,
                    "kind": "contract-less-sensitive",
                    "severity": "high",
                    "element": el,
                    "classified": LEVELS[lf],
                    "elementSensitivity": LEVELS[le],
                }
            )
    return out
