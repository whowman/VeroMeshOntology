"""Change routing (Phase 3, the Delivery Plan's Gate 3): a proposed change to a data product is
traced to everyone it reaches, and its owners are consulted or informed by how material it is.

A change is proposed by a person (usually the data product's owner or steward), a pipeline or an
agent: the data product, what changes (a summary, and optionally the business data elements or
contract fields it touches), and whether it breaks what consumers rely on. VeroMesh works out the
impact (decide.data_change_impact: every downstream data product, KPI, objective, capability and
agent, each certain or likely) and routes it:

- a **breaking** change consults the owners **certain** to be affected (they must approve before it
  goes ahead) and informs those only **likely** to be; with ``consultLikely`` set, likely ones are
  consulted too;
- a change that is **not breaking** informs them all (``consultNonBreaking`` consults instead).

The proposer's own roles are neither consulted nor informed. The change is a decision on the log
(``basis.change``), so it reuses everything decisions have: notices by email or a Teams card with
Approve and Reject, answers as overrides, the status, and the proposer's report of what was done.
Rules are an administrator's setting (``change-routing``), on the decision log when changed.
"""

from __future__ import annotations

from typing import Any

from . import decide
from .rdf_store import RDFStore

SETTING = "change-routing"
DEFAULTS = {"consultLikely": False, "consultNonBreaking": False}
MAX_SUMMARY = 1_000


def rules(stored: dict | None) -> dict:
    return {**DEFAULTS, **{k: bool(v) for k, v in (stored or {}).items() if k in DEFAULTS}}


def check_rules(body: dict) -> dict:
    extra = set(body) - set(DEFAULTS)
    if extra:
        raise ValueError(
            f"Not a change-routing rule: {', '.join(sorted(extra))}. The rules: {', '.join(DEFAULTS)}."
        )
    if not all(isinstance(v, bool) for v in body.values()):
        raise ValueError("Each rule is true or false.")
    return body


def plan(
    store: RDFStore,
    base: str,
    product: str,
    *,
    summary: str,
    breaking: bool,
    elements: list[str] | None,
    proposer_roles: list[str],
    settings: dict,
) -> dict:
    """The impact and who is consulted or informed, before anything is written."""
    summary = (summary or "").strip()
    if not summary:
        raise ValueError("Say what changes (summary).")
    if len(summary) > MAX_SUMMARY:
        raise ValueError(f"Keep the summary under {MAX_SUMMARY} characters.")
    impact = decide.data_change_impact(store, base, product, elements=elements)
    consult, inform = [], []
    mine = set(proposer_roles)
    for e in impact["notify"]:
        if e["role"] in mine:
            continue
        material = (breaking and (e["certainty"] == "certain" or settings["consultLikely"])) or (
            not breaking and settings["consultNonBreaking"]
        )
        (consult if material else inform).append(e)
    return {"impact": impact, "consult": consult, "inform": inform}


def _effects(impact: dict) -> list[dict]:
    out = []
    for t in ("downstream", "kpis", "objectives", "capabilities", "agents", "systems"):
        for x in impact.get(t) or []:
            out.append(
                {
                    "type": "data-products" if t == "downstream" else t,
                    "id": x["id"],
                    "name": x["name"],
                    "certainty": x["certainty"],
                }
            )
    return out


def entry(
    planned: dict,
    *,
    summary: str,
    breaking: bool,
    subject: str,
    proposer: str | None,
    contract_fields: list[str] | None,
) -> dict:
    """The decision-log entry for a proposed change."""
    impact = planned["impact"]
    consult = [
        {k: v for k, v in c.items() if k != "certainty"} | {"certainty": c["certainty"]}
        for c in planned["consult"]
    ]
    change: dict[str, Any] = {
        "dataProduct": impact["dataProduct"]["id"],
        "dataProductName": impact["dataProduct"]["name"],
        "summary": summary.strip(),
        "breaking": breaking,
        "elements": impact.get("elements") or [],
        "certain": impact["certain"],
        "likely": impact["likely"],
        "effects": _effects(impact)[:500],
    }
    if contract_fields:
        change["contractFields"] = contract_fields
    reasons = [
        f"{'A breaking' if breaking else 'A'} change to {impact['dataProduct']['name']}: {summary.strip()}",
        f"It reaches {reach(impact['certain'], impact['likely'])}.",
    ]
    if consult:
        reasons.append(f"Consulted: {', '.join(c['roleName'] for c in consult)}.")
    out = {
        "kind": "decision",
        "outcome": "consult" if consult else "allow",
        "subject": subject,
        "reasons": reasons,
        "consult": consult,
        "basis": {"change": change, "inform": planned["inform"]},
        "note": summary.strip()[:300],
    }
    if proposer:
        out["principal"] = proposer
    return out


def reach(certain: int, likely: int) -> str:
    """'1 thing for certain and 4 more likely'."""
    return f"{certain} thing{'' if certain == 1 else 's'} for certain and {likely} more likely"


def is_change(d: dict) -> bool:
    return d.get("kind") == "decision" and isinstance((d.get("basis") or {}).get("change"), dict)
