"""The install's governance settings, set by administrators (Administration > Governance).

These used to be environment variables (Helm values) or constants in the code. They are
decisions about governance, not about infrastructure, so an administrator sets them, each
change goes on the decision log, and every copy of the service applies them within a few
seconds without a restart. The environment variables still give the starting values, so an
install keeps its settings until an administrator changes them.

- **The decision check:** whether an agent needs a current approved AI use case for the
  action (``requireUseCase``), and what an action with no mapped impact gets: the owners
  of its process consulted, or allowed (``unmappedImpact``). Whether the facts behind an
  agent's authority must be attested (``requireAttested``) is shown but not set here: it is
  off only for demonstrations on unreviewed data (``VEROMESH_DECISION_REQUIRES_ATTESTED``).
- **Need to know:** the People fields readers do not see (``personalFields``), and agents
  (``agentPersonalFields``; null: the same as readers).
- **Query logging:** whose reads go on the decision log: ``agents``, ``all`` or ``off``.
- **Time zone:** the calendar people reason in (validity dates, per-day limits, measures
  periods, the usage report's month), an IANA name. Kept with the usage settings.
- **Owners' attestations:** the business days owners have to object to what a steward
  recorded for them in a meeting (``objectionBusinessDays``), how often each kind of fact
  must be attested again (``cadenceDays``), and for how many days owners are told of a
  decision waiting for them (``decisionNoticeDays``).
"""

from __future__ import annotations

import copy
import json
import logging
import threading
import time
from typing import Any

from . import clock, meetings, notify, provenance
from .entities import FIELDS, PERSONAL_FIELDS

log = logging.getLogger("veromesh.policy")

SETTING = "governance"
TIME_ZONE = "time-zone"  # the usage settings' key: one time zone for the install
IMPACT = ("consult", "allow")
QUERY_LOG = ("agents", "all", "off")

# What the code shipped with, so an install (or a test) can always go back to it.
BUILT_IN = {
    "objectionBusinessDays": meetings.OBJECTION_DAYS,
    "decisionNoticeDays": notify.DECISION_WINDOW_DAYS,
    "cadenceDays": {
        "default": provenance.DEFAULT_CADENCE_DAYS,
        "ownershipFields": provenance.OWNERSHIP_CADENCE_DAYS,
        **provenance.CADENCE_DAYS,
    },
}
CADENCE_KEYS = tuple(BUILT_IN["cadenceDays"])


def people_fields() -> list[str]:
    return [k for k in FIELDS["people"] if k != "id"]


def _fields(raw: str | None) -> list[str] | None:
    if raw is None:
        return None
    return sorted(x.strip() for x in raw.split(",") if x.strip())


def _int(name: str, v: Any, lo: int, hi: int) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise ValueError(f"{name} must be a whole number from {lo} to {hi}.")
    return v


def _field_list(name: str, v: Any) -> list[str]:
    allowed = set(people_fields())
    if not isinstance(v, list) or any(not isinstance(x, str) or x not in allowed for x in v):
        raise ValueError(f"{name} must be a list of People fields from {', '.join(people_fields())}.")
    return sorted(set(v))


class Policy:
    """The governance settings: defaults from the environment, changes from administrators."""

    def __init__(self, settings_store, decision_log, cfg, ttl: float = 5.0) -> None:
        self.store, self.log, self.cfg, self.ttl = settings_store, decision_log, cfg, ttl
        self._lock = threading.Lock()
        self._read_at = 0.0
        self._value: dict | None = None
        self._applied: str | None = None
        self._effective = cfg

    # ------------------------------------------------------------ values

    def defaults(self) -> dict:
        c = self.cfg
        people = _fields(c.personal_fields)
        return {
            "requireUseCase": c.decision_requires_use_case,
            "unmappedImpact": c.decision_unmapped_impact,
            "queryLog": c.query_log,
            "personalFields": people if people is not None else sorted(PERSONAL_FIELDS.get("people", ())),
            "agentPersonalFields": _fields(c.agent_personal_fields),
            "timeZone": c.time_zone,
            **copy.deepcopy(BUILT_IN),
        }

    def _read(self) -> dict:
        stored = (self.store.setting(SETTING) if self.store is not None else None) or {}
        out = {**self.defaults(), **{k: v for k, v in stored.items() if k != "cadenceDays"}}
        out["cadenceDays"] = {**out["cadenceDays"], **(stored.get("cadenceDays") or {})}
        tz = self.store.setting(TIME_ZONE) if self.store is not None else None
        if tz:
            out["timeZone"] = tz
        return out

    def current(self, fresh: bool = False) -> dict:
        """The settings in force (read again at most every ``ttl`` seconds), applied."""
        with self._lock:
            if fresh or self._value is None or time.monotonic() - self._read_at > self.ttl:
                try:
                    self._value = self._read()
                except Exception:  # noqa: BLE001 — keep the last values while the store is away
                    if self._value is None:
                        raise
                    log.exception("could not read the governance settings")
                self._read_at = time.monotonic()
                stamp = json.dumps(self._value, sort_keys=True)
                if stamp != self._applied:
                    self._apply(self._value)
                    self._applied = stamp
            return self._value

    def effective(self):
        """The service's Settings with the governance settings in force."""
        self.current()
        return self._effective

    def view(self) -> dict:
        """The settings, with what an administrator needs to set them."""
        return {
            **self.current(),
            "requireAttested": self.cfg.decision_requires_attested,
            "peopleFields": people_fields(),
            "peopleFieldLabels": {k: FIELDS["people"][k].header for k in people_fields()},
            "builtIn": copy.deepcopy(BUILT_IN),
        }

    # ------------------------------------------------------------ changing them

    def check(self, body: dict) -> dict:
        """The changes in ``body``, checked (ValueError says what is wrong)."""
        if not isinstance(body, dict):
            raise ValueError("Send the settings to change as an object.")
        out: dict[str, Any] = {}
        for k, v in body.items():
            if k == "requireAttested":
                raise ValueError(
                    "requireAttested is set only in the install (VEROMESH_DECISION_REQUIRES_ATTESTED), "
                    "for demonstrations on unreviewed data."
                )
            if k == "requireUseCase":
                if not isinstance(v, bool):
                    raise ValueError("requireUseCase must be true or false.")
            elif k == "unmappedImpact":
                if v not in IMPACT:
                    raise ValueError("unmappedImpact must be 'consult' (the process owners) or 'allow'.")
            elif k == "queryLog":
                if v not in QUERY_LOG:
                    raise ValueError("queryLog must be 'agents', 'all' or 'off'.")
            elif k == "personalFields":
                v = _field_list(k, v)
            elif k == "agentPersonalFields":
                v = None if v is None else _field_list(k, v)
            elif k == "timeZone":
                from .usage import check_time_zone

                v = check_time_zone(str(v))
            elif k == "objectionBusinessDays":
                v = _int(k, v, 2, 20)
            elif k == "decisionNoticeDays":
                v = _int(k, v, 1, 90)
            elif k == "cadenceDays":
                if not isinstance(v, dict) or set(v) - set(CADENCE_KEYS):
                    raise ValueError(f"cadenceDays takes {', '.join(CADENCE_KEYS)}.")
                v = {kk: _int(f"cadenceDays.{kk}", vv, 7, 1825) for kk, vv in v.items()}
            else:
                raise ValueError(f"There is no governance setting '{k}'.")
            out[k] = v
        days = out.get("objectionBusinessDays")
        if days is not None and self.store is not None:
            reminder = notify.check_settings(self.store.setting(notify.SETTING) or {})["reminderBusinessDays"]
            if reminder >= days:
                raise ValueError(
                    f"Owners are reminded after {reminder} business days (Notices): give them more than that "
                    "to object, or change the reminder first."
                )
        return out

    def put(self, body: dict, *, by: str | None = None, decision_log=None) -> dict:
        changes = self.check(body)
        if self.store is None:
            raise ValueError("This install keeps no settings.")
        before = self.current(fresh=True)
        if "timeZone" in changes:
            self.store.put_setting(TIME_ZONE, changes["timeZone"])
        stored = self.store.setting(SETTING) or {}
        rest = {k: v for k, v in changes.items() if k != "timeZone"}
        if "cadenceDays" in rest:
            rest["cadenceDays"] = {**(stored.get("cadenceDays") or {}), **rest["cadenceDays"]}
        self.store.put_setting(SETTING, {**stored, **rest})
        after = self.current(fresh=True)
        changed = {k: after[k] for k in changes if after[k] != before.get(k)}
        dl = decision_log if decision_log is not None else self.log
        if changed and dl is not None:
            dl.append(
                {
                    "kind": "configuration",
                    "setting": SETTING,
                    "value": {"to": changed, "from": {k: before.get(k) for k in changed}},
                    "outcome": "changed",
                    "subject": by or "unknown",
                }
            )
        return self.view()

    # ------------------------------------------------------------ applying them

    def _apply(self, v: dict) -> None:
        apply_rules(v)
        try:
            clock.configure(v["timeZone"])
        except ValueError:
            log.exception("the time zone setting is not a time zone")
        agent = v["agentPersonalFields"]
        self._effective = self.cfg.model_copy(
            update={
                "decision_requires_use_case": v["requireUseCase"],
                "decision_unmapped_impact": v["unmappedImpact"],
                "query_log": v["queryLog"],
                "personal_fields": ",".join(v["personalFields"]),
                "agent_personal_fields": None if agent is None else ",".join(agent),
                "time_zone": v["timeZone"],
            }
        )


def apply_rules(v: dict) -> None:
    """Put the rules that live in the code's modules in force (one install per process)."""
    meetings.OBJECTION_DAYS = v["objectionBusinessDays"]
    notify.DECISION_WINDOW_DAYS = v["decisionNoticeDays"]
    cad = v["cadenceDays"]
    provenance.DEFAULT_CADENCE_DAYS = cad["default"]
    provenance.OWNERSHIP_CADENCE_DAYS = cad["ownershipFields"]
    provenance.CADENCE_DAYS.clear()
    provenance.CADENCE_DAYS.update({k: n for k, n in cad.items() if k not in ("default", "ownershipFields")})


def reset_rules() -> None:
    """Back to the rules the code shipped with (tests)."""
    apply_rules(copy.deepcopy(BUILT_IN))
