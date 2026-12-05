"""HTTP API for the Veromesh ontology service."""

# No `from __future__ import annotations` here: FastAPI must resolve the
# dependency aliases defined inside create_app() at runtime.

import logging
import threading
import time
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated

import numpy as np
from datahub.configuration.common import OperationalError
from fastapi import Body, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.staticfiles import StaticFiles
from mcp.server.fastmcp.server import StreamableHTTPASGIApp
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool
from starlette.routing import Route

from . import (
    __version__,
    access,
    aimodels,
    aspects,
    auth,
    branding,
    catalog,
    changes,
    changesets,
    clock,
    contracts,
    coverage,
    decide,
    decisions,
    documents,
    domains,
    entities,
    fidelity,
    fieldcrypt,
    findings,
    flows,
    followup,
    galaxy,
    gateway,
    gcsetup,
    graph,
    groups,
    incremental,
    inferred,
    licence,
    lineage,
    matching,
    mcp_server,
    meetings,
    modelmeasures,
    notify,
    policy,
    proposals,
    publish,
    querylog,
    standards,
    suggest,
    systemdata,
    teams,
    usage,
    validation,
)
from . import provenance as prov
from .config import Settings, get_settings
from .datahub import DataHubPort, DataHubSdkPort
from .rdf_store import StoreRequestError, make_store
from .service import NotFound, VeromeshService

log = logging.getLogger("veromesh.api")


class ClassOut(BaseModel):
    iri: str
    label: str | None
    definition: str | None
    parents: list[str]
    graph: str | None


class SuggestionsIn(BaseModel):
    items: list[dict]  # [{dataElement, column}]
    note: str | None = None


class CatalogPublishIn(BaseModel):
    ids: list[str] | None = None  # only these data products; default all


class BindingIn(BaseModel):
    datahub_urn: str
    class_iri: str


class ReportedColumn(BaseModel):
    column: str  # the DataHub schema-field URN
    dataset: str | None = None
    fieldPath: str | None = None
    terms: list[str] = []


class ColumnsReportIn(BaseModel):
    columns: list[ReportedColumn]


class PublishIn(BaseModel):
    graph: str
    name: str | None = None


class SparqlIn(BaseModel):
    query: str


class ChangesetIn(BaseModel):
    source: str
    mode: str = "replace"
    kind: str = "api"
    description: str | None = None
    file: str | None = None
    connector: str | None = None
    idempotencyKey: str | None = None


class ItemsIn(BaseModel):
    items: list[dict]


class SourceIn(BaseModel):
    category: str
    ownerRole: str | None = None
    description: str | None = None
    # Domain -> the source this one takes it from (e.g. AP limits copied from Workday levels).
    derivedFrom: dict[str, str] | None = None
    # People this source holds can sign in to or act in its system (an ITSM's active users or
    # agent seats). Default: identity and ERP sources do, others do not.
    grantsAccess: bool | None = None
    # The declared fidelity rating (high, medium, low), used until the source is measured.
    fidelity: str | None = None


class ProposalVerdictIn(BaseModel):
    verdict: str  # attested (accept the change) | disputed (keep the value in force)
    attester: str | None = None  # as for AttestationIn
    role: str
    source: str | None = None  # when more than one source proposes a change to the field
    note: str | None = None


class AttestationIn(BaseModel):
    verdict: str  # attested | disputed
    # With sign-in, the signed-in person (leave it out); with sign-in off, their person ID.
    attester: str | None = None
    role: str  # role ID the person acts in, which they must fill
    fields: list[str] | None = None
    source: str | None = None
    note: str | None = None


class MeetingIn(BaseModel):
    name: str
    heldOn: str  # YYYY-MM-DD
    link: str | None = None  # minutes, recording or the calendar entry
    chair: str | None = None  # person ID
    createdBy: str | None = None  # with sign-in off: the steward's person ID


class PrereadIn(BaseModel):
    people: list[str]


class RecordedItem(BaseModel):
    type: str
    id: str
    owner: str  # the person attesting, who was at the meeting
    role: str  # the owner or steward role they act in
    fields: list[str] | None = None
    note: str | None = None


class MeetingRecordIn(BaseModel):
    items: list[RecordedItem]
    recordedBy: str | None = None  # with sign-in off: the steward's person ID


class CheckIn(BaseModel):
    action: str  # action ID, e.g. ApproveSupplierInvoice
    amount: str | float | None = None
    currency: str | None = None
    about: str | None = None  # person ID the action is about (promoted, given a raise, hired, let go)
    value: str | float | None = None  # what it amounts to when not money: percent, grade steps, headcount
    note: str | None = None
    # Only with sign-in off, or for an administrator testing a check on an agent's behalf:
    agent: str | None = None
    onDate: str | None = None  # YYYY-MM-DD; default today


class OverrideIn(BaseModel):
    verdict: str  # approved | rejected
    role: str | None = None  # the consulted role you answer as, when you fill several
    note: str | None = None
    person: str | None = None  # only with sign-in off: who is answering


class ChangeIn(BaseModel):
    dataProduct: str
    summary: str
    breaking: bool = True
    elements: list[str] | None = None  # business data element IDs the change touches
    contractFields: list[str] | None = None  # or contract field IDs, read as their elements
    person: str | None = None  # only with sign-in off: who proposes it


class OutcomeIn(BaseModel):
    outcome: str  # done | not_done
    note: str | None = None


class CorrectionIn(BaseModel):
    values: dict
    attester: str | None = None  # as for AttestationIn
    role: str
    note: str | None = None


def build_service(settings: Settings, datahub: DataHubPort | None = None) -> VeromeshService:
    return VeromeshService(
        make_store(settings.rdf_store, settings.rdf_store_read_fallback),
        datahub or DataHubSdkPort(settings.datahub_gms_url, settings.datahub_token),
        bindings_graph=settings.bindings_graph,
        glossary_root_name=settings.glossary_root_name,
    )


def create_app(
    service: VeromeshService | None = None,
    settings: Settings | None = None,
    decision_log: decisions.DecisionLog | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI):
        s = settings or get_settings()
        auth.personal_fields("people", s)  # a need-to-know setting naming no People field stops the start
        if s.agent_personal_fields is not None:
            auth._field_list(s.agent_personal_fields)
        # Refuse to serve with sign-in neither configured nor explicitly turned off.
        auth.check_config(s)
        if s.decision_log == "memory" and not s.auth_disabled:
            log.warning(
                "The decision log is in memory: decisions are lost on restart. Set VEROMESH_DECISION_LOG."
            )
        validation.start_worker(s.ontology_dir)  # so the first edit does not wait for it
        gcsetup.after_startup()  # libraries loaded: full collections need not visit them again
        if s.warm_on_start:
            threading.Thread(target=warm_planner, args=(app, s), name="veromesh-warm", daemon=True).start()
        governed(app)  # the governance settings in force before the first request or job
        job = (
            usage.Job(lambda: (governed(app), usage_of(app))[1], s.usage_interval_s).start()
            if s.usage_job
            else None
        )
        notices = (
            usage.Job(lambda: (governed(app), notifier_of(app))[1], s.notify_interval_s, delay=90.0).start()
            if s.notify_job
            else None
        )
        held = (
            usage.Job(lambda: gateway_of(app), s.gateway_interval_s, delay=30.0).start()
            if s.gateway_job
            else None
        )
        app.state.lineage_job = lineage.Job(lambda: lineage_of(app)).start() if s.lineage_job else None
        try:
            async with app.state.mcp.session_manager.run(), app.state.gateway_mcp.run():
                yield
        finally:
            for j in (job, notices, held, app.state.lineage_job):
                if j is not None:
                    j.stop()

    app = FastAPI(
        lifespan=lifespan,
        title="VeroMesh API",
        version=__version__,
        description="Organizational ontology, model changesets and DataHub bindings.",
        docs_url=None,
        redoc_url=None,
    )
    app.state.service = service
    app.state.settings = settings
    # Field-level encryption (issue #35): the data key is unwrapped before the first request,
    # and responses leave with sealed fields opened (need to know has already applied).
    app.add_middleware(fieldcrypt.Unseal)
    if service is not None:
        fieldcrypt.start(service.store, settings or get_settings())
    app.state.decision_log = decision_log
    app.state.usage = None
    app.state.planner = "not started"

    def warm_planner(a: FastAPI, c: Settings) -> None:
        """Build the planner state edits and checks share, so the first of them after a
        start does not build it (about 30 s at 20,000 people, minutes at 500,000). An edit
        that arrives meanwhile waits for this build rather than starting another."""
        a.state.planner = "warming"
        t0 = time.perf_counter()
        try:
            if a.state.service is None:
                a.state.service = build_service(c)
            incremental.warm(a.state.service.store, c.instance_base)
        except Exception:  # the first edit or check builds it instead
            a.state.planner = "not warmed"
            log.exception("Could not build the planner state at startup")
            return
        a.state.planner = "ready"
        log.info("Planner state ready %.1f s after startup", time.perf_counter() - t0)

    def usage_of(a: FastAPI) -> usage.Usage:
        """The install's usage reports (built on first use, kept with the app)."""
        if a.state.usage is None:
            c = a.state.settings or get_settings()
            if a.state.decision_log is None:
                a.state.decision_log = decisions.make_log(c.decision_log)
            if a.state.service is None:
                a.state.service = build_service(c)

            def model():
                return a.state.service.store, c.instance_base

            u = usage.Usage(usage.make_store(c.decision_log), a.state.decision_log, c, model)
            u.licensing = licence.Licensing(u, c)
            a.state.usage = u
        return a.state.usage

    def policy_of(a: FastAPI) -> policy.Policy:
        """The governance settings administrators set (built on first use, kept with the app)."""
        if getattr(a.state, "policy", None) is None:
            a.state.policy = policy.Policy(
                usage_of(a).store, a.state.decision_log, a.state.settings or get_settings()
            )
        return a.state.policy

    def governed(a: FastAPI) -> Settings:
        """The settings with the governance settings in force (the environment's if unreadable)."""
        try:
            return policy_of(a).effective()
        except Exception:  # noqa: BLE001 — the settings store is away: serve with the install's
            log.exception("could not read the governance settings")
            return a.state.settings or get_settings()

    def notifier_of(a: FastAPI) -> notify.Notifier:
        """Notices to owners (built on first use, kept with the app)."""
        if getattr(a.state, "notifier", None) is None:
            u = usage_of(a)
            c = a.state.settings or get_settings()
            channels: dict[str, notify.Channel] = {"email": notify.EmailChannel(u.mail, c)}
            n = notify.Notifier(
                a.state.service.store, a.state.decision_log, u.store, channels, c.public_url, c.instance_base
            )
            if c.teams_app_id and c.teams_tenant_id:
                bot = teams.Teams(c, a.state.service.store, c.instance_base, a.state.decision_log, u.store, n)
                bot.after_answer = lambda did: gateway_of(a).release(did)  # a held tool call goes through
                channels["teams"] = bot
            a.state.notifier = n
        return a.state.notifier

    def lineage_of(a: FastAPI) -> lineage.Lineage:
        """DataHub's lineage rolled up to system flows (built on first use, kept with the app)."""
        if getattr(a.state, "lineage", None) is None:
            c = a.state.settings or get_settings()
            svc_ = a.state.service
            a.state.lineage = lineage.Lineage(
                svc_.store,
                lambda: svc_.datahub.datasets_with_lineage(),
                base=c.instance_base,
                ontology_dir=c.ontology_dir,
                settings_store=usage_of(a).store,
                decision_log=a.state.decision_log,
                settle=c.lineage_debounce_s,
            )
        return a.state.lineage

    def gateway_of(a: FastAPI) -> gateway.Gateway:
        """The MCP gateway (built on first use, kept with the app)."""
        if getattr(a.state, "gateway", None) is None:
            u = usage_of(a)
            g = gateway.Gateway(u.store, a.state.decision_log)
            g.after_hold = lambda _did: tell_owners(a.state.settings or get_settings())  # the owners hear now
            a.state.gateway = g
        return a.state.gateway

    # When someone (a person or an agent, signed in) last asked anything: /health reports how
    # long ago, so a dev install can be switched off when no one has used it for a while
    # (deploy/azure/power.yaml). Health checks and unsigned requests do not count.
    app.state.last_activity = time.time()

    @app.middleware("http")
    async def note_activity(request: Request, call_next):
        if request.headers.get("authorization") and request.url.path != "/health":
            request.app.state.last_activity = time.time()
        return await call_next(request)

    @app.middleware("http")
    async def read_only_after_expiry(request: Request, call_next):
        """After the licence's grace period (or 30 days unlicensed), writes that load or
        change the model are refused; reads, decision checks, attestations and the rest go on."""
        if licence.blocked(request.method, request.url.path):
            try:
                st = usage_of(request.app).licensing.status()
            except Exception:  # noqa: BLE001 — licensing never takes the product down
                log.exception("licence status unavailable; the request goes on")
                st = {"readOnly": False}
            if st["readOnly"]:
                return JSONResponse(
                    status_code=403,
                    content={"detail": f"licence expired: {st['message']}", "licence": st["stage"]},
                )
        return await call_next(request)

    branding.install(app, Path((settings or get_settings()).branding_dir))
    # Dates people reason about follow the customer's calendar (clock.py).
    clock.configure((settings or get_settings()).time_zone)
    # The steward screen: plain HTML and JavaScript, signed in in the browser (sign-in config below).
    app.mount(
        "/steward",
        StaticFiles(directory=Path(__file__).parent / "static" / "steward", html=True),
        name="steward",
    )
    # Administration: the install's licence and usage reports (administrators; the page asks
    # the API, which checks the role). Both screens share /common.
    app.mount(
        "/admin",
        StaticFiles(directory=Path(__file__).parent / "static" / "admin", html=True),
        name="admin",
    )
    # Help: one page per panel of both screens (/help/#steward-map), opened beside each panel.
    app.mount(
        "/help",
        StaticFiles(directory=Path(__file__).parent / "static" / "help", html=True),
        name="help",
    )
    app.mount("/common", StaticFiles(directory=Path(__file__).parent / "static" / "common"), name="common")

    def svc(request: Request) -> VeromeshService:
        if request.app.state.service is None:
            built = build_service(get_settings())
            fieldcrypt.start(built.store, get_settings())
            request.app.state.service = built
        return request.app.state.service

    Svc = Annotated[VeromeshService, Depends(svc)]

    def cfg(request: Request) -> Settings:
        return governed(request.app)

    Cfg = Annotated[Settings, Depends(cfg)]

    def dlog(request: Request, c: Cfg) -> decisions.DecisionLog:
        if request.app.state.decision_log is None:
            request.app.state.decision_log = decisions.make_log(c.decision_log)
        return request.app.state.decision_log

    Log = Annotated[decisions.DecisionLog, Depends(dlog)]

    def caller(
        request: Request, c: Cfg, creds: Annotated[HTTPAuthorizationCredentials | None, Depends(auth.bearer)]
    ) -> auth.Caller:
        return auth.current_caller(request, creds, c)

    Who = Annotated[auth.Caller, Depends(caller)]

    def need(roles: tuple[str, ...]):
        """Route dependency: the caller holds admin or one of ``roles``. Reads by agents are
        logged with their stated purpose (querylog.py)."""

        def check(request: Request, who: Who, c: Cfg) -> auth.Caller:
            auth.forbid(who, *roles)
            if request.method == "GET" and querylog.wanted(who, c.query_log):
                s = svc(request)
                q = request.url.path + (f"?{request.url.query}" if request.url.query else "")
                querylog.record(
                    dlog(request, c),
                    s.store,
                    c.instance_base,
                    who,
                    query=q,
                    purpose=request.headers.get(querylog.HEADER),
                )
            return who

        return [Depends(check)]

    @app.exception_handler(NotFound)
    async def _not_found(_: Request, exc: NotFound):
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(prov.NotYourRole)
    async def _not_your_role(_: Request, exc: prov.NotYourRole):
        return JSONResponse(status_code=403, content={"detail": str(exc)})

    @app.exception_handler(PermissionError)
    async def _not_allowed(_: Request, exc: PermissionError):
        return JSONResponse(status_code=403, content={"detail": str(exc)})

    @app.exception_handler(decisions.InvalidEntry)
    async def _bad_entry(_: Request, exc: decisions.InvalidEntry):
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.exception_handler(ValueError)
    @app.exception_handler(SyntaxError)  # pyoxigraph raises SyntaxError on bad Turtle/SPARQL
    async def _bad_request(_: Request, exc: Exception):
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.exception_handler(StoreRequestError)
    async def _store_error(_: Request, exc: StoreRequestError):
        # 400 from the store = the caller sent invalid Turtle or SPARQL; anything else is ours.
        status = 400 if exc.status == 400 else 502
        return JSONResponse(status_code=status, content={"detail": str(exc)})

    @app.exception_handler(OperationalError)
    async def _datahub_error(_: Request, exc: OperationalError):
        return JSONResponse(status_code=502, content={"detail": f"DataHub request failed: {exc}"})

    @app.get("/api/v1/sign-in/config", tags=["sign-in"])
    def sign_in_config(c: Cfg) -> dict:
        """For the steward screen in the browser: how to sign in (no secrets)."""
        if c.auth_disabled:
            return {"disabled": True}
        out = {
            "disabled": False,
            "issuer": c.oidc_issuer,
            "clientId": c.oidc_ui_client_id,
            "scope": c.oidc_ui_scope,
        }
        if c.oidc_issuer and c.oidc_ui_client_id:
            try:
                doc = auth.discovery(c.oidc_issuer)
                out.update(
                    authorizationEndpoint=doc["authorization_endpoint"], tokenEndpoint=doc["token_endpoint"]
                )
            except Exception as exc:  # the page shows it; the API itself keeps working
                out["problem"] = f"Cannot read the identity provider's configuration: {exc}"
        else:
            out["problem"] = "The steward screen's sign-in is not configured (VEROMESH_OIDC_UI_CLIENT_ID)."
        return out

    @app.get("/health")
    def health() -> dict:
        # planner: whether this copy has built the state edits and checks use (warming,
        # ready). It does not change the status: requests are served while it builds.
        # idleSeconds: since the last signed-in request to this copy (or since it started).
        idle = int(time.time() - app.state.last_activity)
        return {"status": "ok", "version": __version__, "planner": app.state.planner, "idleSeconds": idle}

    @app.get("/ontologies", dependencies=need(auth.READ))
    def list_ontologies(s: Svc) -> list[str]:
        return s.list_ontologies()

    @app.put(
        "/ontologies",
        dependencies=need(auth.ADMIN),
        status_code=204,
        openapi_extra={
            "requestBody": {"required": True, "content": {"text/turtle": {"schema": {"type": "string"}}}}
        },
    )
    async def load_ontology(
        request: Request,
        s: Svc,
        graph: Annotated[str, Query(description="Named graph IRI for this ontology")],
        replace: bool = True,
    ) -> None:
        """Load a Turtle document (request body) into the named graph ``graph``."""
        turtle = (await request.body()).decode("utf-8")
        s.load_ontology(graph, turtle, replace=replace)

    @app.get("/classes", dependencies=need(auth.READ), response_model=list[ClassOut])
    def list_classes(s: Svc, graph: str | None = None):
        return [ClassOut(**c.__dict__) for c in s.list_classes(graph)]

    @app.get("/classes/assets", dependencies=need(auth.READ))
    def assets_for_class(s: Svc, class_iri: str, include_subclasses: bool = True) -> list[str]:
        return s.assets_for_class(class_iri, include_subclasses=include_subclasses)

    @app.post("/glossary/publish", dependencies=need(auth.ADMIN))
    def publish_glossary(s: Svc, body: PublishIn) -> dict:
        result = s.publish_glossary(body.graph, body.name)
        return result.__dict__

    @app.get("/bindings", dependencies=need(auth.READ))
    def get_bindings(s: Svc, datahub_urn: str) -> list[str]:
        return s.classes_for_asset(datahub_urn)

    @app.post("/bindings", dependencies=need(auth.STEWARD), status_code=201)
    def bind(s: Svc, body: BindingIn) -> dict:
        return s.bind(body.datahub_urn, body.class_iri).to_aspect_dict()

    @app.delete("/bindings", dependencies=need(auth.STEWARD), status_code=204)
    def unbind(s: Svc, body: BindingIn) -> None:
        s.unbind(body.datahub_urn, body.class_iri)

    @app.post("/sparql", dependencies=need(auth.ADMIN))
    def sparql(s: Svc, body: SparqlIn) -> dict:
        """Read-only SPARQL (SELECT / ASK)."""
        return s.sparql(body.query)

    # ------------------------------------------------------------------ model API (v1)
    # The only way facts enter the organizational model. Clients such as the
    # spreadsheet loader build changesets; single-entity writes run as one-item
    # merge changesets.

    @app.exception_handler(changesets.Conflict)
    async def _conflict(_: Request, exc: changesets.Conflict):
        body = {"detail": str(exc)}
        if exc.report is not None:
            body["report"] = exc.report
        return JSONResponse(status_code=409, content=body)

    @app.exception_handler(LookupError)
    async def _unknown(_: Request, exc: LookupError):
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.get("/api/v1/schema", dependencies=need(auth.READ), tags=["model"])
    def model_schema(c: Cfg, who: Who) -> list[dict]:
        """Every entity type: its fields, kinds, required fields, reference targets and help text.
        ``personal`` marks the fields withheld from you unless you have the need to know (People:
        this install's need-to-know setting)."""
        out = entities.schema()
        withheld = auth.personal_fields("people", c, who)
        for t in out:
            if t["type"] == "people":
                for f in t["fields"]:
                    f.pop("personal", None)
                    if f["key"] in withheld:
                        f["personal"] = True
        return out

    @app.get("/api/v1/sources", dependencies=need(auth.READ), tags=["model"])
    def model_sources(s: Svc) -> list[dict]:
        """Sources in the model, with kind, file, last update and the changeset that wrote them,
        and their fidelity band per domain they decide."""
        bands = fidelity.sources(s.store)
        out = changesets.list_sources(s.store)
        for src in out:
            per = bands.get(src.get("source")) or {}
            src["fidelity"] = {d: v["band"] for d, v in per.items()}
        return out

    @app.get("/api/v1/fidelity", dependencies=need(auth.READ), tags=["governance"])
    def source_fidelity(s: Svc, source: str | None = None) -> dict:
        """How well each source is kept, per domain it decides: band (high, medium, low), measured
        or declared, the signals behind it and, signal by signal, why."""
        bands = fidelity.sources(s.store)
        return {k: v for k, v in bands.items() if not source or k == source}

    @app.get("/api/v1/examples/procure-to-pay", dependencies=need(auth.READ), tags=["model"])
    def model_example(c: Cfg) -> dict:
        """The worked example as changeset items, ready to submit."""
        from pathlib import Path

        from rdflib import Graph

        g = Graph().parse(Path(c.ontology_dir) / "examples" / "org-procure-to-pay.ttl")
        base = "https://example.com/org#"
        items = []
        for t in entities.TYPES:
            for subj in entities.subjects_of_type(g, t):
                ent = entities.to_entity(g, subj, t, base)
                if not entities.TYPES[t].keyed:
                    ent.pop("id")
                items.append({"type": t, "op": "upsert", "entity": ent})
        return {"items": items}

    @app.post("/api/v1/changesets", dependencies=need(auth.CONNECTOR), status_code=201, tags=["changesets"])
    def changeset_create(s: Svc, body: ChangesetIn):
        """Open a changeset for one source. `replace`: its items become the whole source. `merge`: upsert/delete within it."""
        cs = changesets.create(
            s.store,
            source=body.source,
            mode=body.mode,
            kind=body.kind,
            description=body.description,
            file=body.file,
            connector=body.connector,
            idempotency_key=body.idempotencyKey,
        )
        return JSONResponse(status_code=200 if cs["reused"] else 201, content=cs)

    @app.get("/api/v1/changesets", dependencies=need(auth.STEWARD_OR_CONNECTOR), tags=["changesets"])
    def changeset_list(
        s: Svc, source: str | None = None, status: str | None = None, limit: int = 50
    ) -> list[dict]:
        """Run history, newest first; filter by source and status (e.g. open, committed)."""
        return changesets.list_changesets(s.store, source=source, status=status, limit=limit)

    @app.get("/api/v1/changesets/{cs}", dependencies=need(auth.STEWARD_OR_CONNECTOR), tags=["changesets"])
    def changeset_get(s: Svc, cs: str) -> dict:
        return changesets.get(s.store, cs)

    @app.post("/api/v1/changesets/{cs}/items", dependencies=need(auth.CONNECTOR), tags=["changesets"])
    def changeset_items(s: Svc, cs: str, body: ItemsIn) -> dict:
        """Add items: `{"type": "kpis", "op": "upsert", "entity": {...}}`. Re-adding a type and ID replaces it."""
        return changesets.add_items(s.store, cs, body.items)

    @app.post("/api/v1/changesets/{cs}/validate", dependencies=need(auth.CONNECTOR), tags=["changesets"])
    def changeset_validate(s: Svc, c: Cfg, cs: str) -> dict:
        """Check the changeset against the whole model. Nothing is written."""
        return changesets.validate(s.store, cs, base=c.instance_base, ontology_dir=c.ontology_dir)

    @app.post("/api/v1/changesets/{cs}/commit", dependencies=need(auth.CONNECTOR), tags=["changesets"])
    def changeset_commit(s: Svc, c: Cfg, dl: Log, who: Who, cs: str) -> dict:
        """Re-validate and write. 409 with the report when it is not valid. A commit that
        changes the model is a publish: the report carries the model version it made."""
        before = publish.model_version(s.store)
        report = changesets.commit(s.store, cs, base=c.instance_base, ontology_dir=c.ontology_dir)
        return {**report, **published(s, dl, who, before, report.get("source"), cs)}

    def published(s: VeromeshService, dl, who, before: str | None, source: str | None, cs: str | None = None):
        """Record a publish when the model version moved (a no-op load publishes nothing)."""
        if before is None or publish.model_version(s.store) == before:
            return {}
        return publish.record(dl, s.store, who.subject, source=source, changeset=cs)

    @app.get("/api/v1/model/versions", dependencies=need(auth.READ), tags=["model"])
    def model_versions(s: Svc, dl: Log, afterSeq: int = 0, limit: int = 100) -> dict:
        """The publish history, oldest first: each model version, who and which source or
        changeset made it. Decisions quote the version they were made on (basis.modelVersion)."""
        return {
            "current": publish.model_version(s.store),
            "publishes": publish.history(dl, after_seq=afterSeq, limit=limit),
        }

    @app.delete("/api/v1/changesets/{cs}", dependencies=need(auth.CONNECTOR), tags=["changesets"])
    def changeset_discard(s: Svc, cs: str) -> dict:
        return changesets.discard(s.store, cs)

    def _single(
        s: VeromeshService, c: Settings, source: str, items: list[dict], status: int = 200, dl=None, who=None
    ):
        before = publish.model_version(s.store)
        try:
            report = changesets.apply(
                s.store, source=source, items=items, base=c.instance_base, ontology_dir=c.ontology_dir
            )
        except changesets.Conflict as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc), "report": exc.report})
        if who is not None:
            report = {**report, **published(s, dl, who, before, source)}
        return JSONResponse(status_code=status, content=report)

    # ------------------------------------------------------------------ provenance and governance
    # (declared before the per-type routes, which would otherwise match these paths)

    @app.get("/api/v1/governance/settings", dependencies=need(auth.ADMIN), tags=["governance"])
    def governance_settings_get() -> dict:
        """The governance settings administrators set (Administration > Governance): the decision
        check's rules, need to know, query logging, the time zone, and the owners' objection
        window, re-attestation cadence and decision notices; with the People fields to choose
        from and the values the code shipped with (``builtIn``)."""
        return policy_of(app).view()

    @app.put("/api/v1/governance/settings", dependencies=need(auth.ADMIN), tags=["governance"])
    def governance_settings_put(who: Who, dl: Log, body: Annotated[dict, Body()]) -> dict:
        """Change governance settings (only what is given changes). Each change goes on the
        decision log with what it was before; every copy of the service applies it within a few
        seconds."""
        try:
            return policy_of(app).put(body, by=who.subject, decision_log=dl)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/v1/governance", dependencies=need(auth.READ), tags=["governance"])
    def governance() -> dict:
        """Source rankings, which fields a steward may correct, and re-confirmation cadence."""
        return prov.governance()

    @app.put("/api/v1/sources/{name}", dependencies=need(auth.ADMIN), tags=["governance"])
    def source_register(s: Svc, c: Cfg, name: str, body: SourceIn) -> dict:
        """Register a source's category (hr, iam, cmdb, erp, catalog, governance, ea, spreadsheet), owner role and description."""
        try:
            out = prov.register_source(
                s.store,
                name,
                body.category,
                body.ownerRole,
                body.description,
                body.derivedFrom,
                body.grantsAccess,
                body.fidelity,
            )
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        prov.refresh_effective(s.store, c.instance_base)
        return out

    @app.get("/api/v1/domains", dependencies=need(auth.READ), tags=["governance"])
    def domains_list(s: Svc) -> dict:
        """Which source category decides each question (source weighting): per domain, the
        authoritative and evidence categories, the fields it covers, and whether this
        organization changed it from the default."""
        return domains.current(s.store)

    @app.put("/api/v1/domains/{name}", dependencies=need(auth.ADMIN), tags=["governance"])
    def domain_set(s: Svc, c: Cfg, dl: Log, who: Who, name: str, body: dict) -> dict:
        """Change one domain (only the keys given: authoritative, evidence, contractors, union,
        fields). Recorded on the decision log's hash chain; the effective model is rebuilt."""
        try:
            out = domains.set_domain(s.store, name, body)
        except KeyError as e:
            raise HTTPException(404, str(e).strip("'\"")) from e
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        dl.append(
            {
                "kind": "configuration",
                "setting": f"domain:{name}",
                "value": body,
                "outcome": "changed",
                "subject": who.subject,
            }
        )
        domains.activate(s.store)
        rebuilt = prov.rebuild(s.store, c.instance_base)
        return {"domain": name, **out, "rebuilt": rebuilt}

    @app.delete("/api/v1/domains/{name}", dependencies=need(auth.ADMIN), tags=["governance"])
    def domain_reset(s: Svc, c: Cfg, dl: Log, who: Who, name: str) -> dict:
        """Return one domain to the shipped default. Recorded; the effective model is rebuilt."""
        try:
            out = domains.reset_domain(s.store, name)
        except KeyError as e:
            raise HTTPException(404, str(e).strip("'\"")) from e
        dl.append(
            {
                "kind": "configuration",
                "setting": f"domain:{name}",
                "value": {"reset": True},
                "outcome": "reset",
                "subject": who.subject,
            }
        )
        domains.activate(s.store)
        rebuilt = prov.rebuild(s.store, c.instance_base)
        return {"domain": name, **out, "rebuilt": rebuilt}

    @app.get("/api/v1/measures/model", dependencies=need(auth.READ), tags=["governance"])
    def measures_model(s: Svc) -> dict:
        """Measures of the model: M2, the share of facts sourced automatically from systems, and
        M6, change latency from each source to the model (median and 90th percentile, hours)."""
        return modelmeasures.model_measures(s.store)

    @app.get("/api/v1/impact/data-products/{rid}", dependencies=need(auth.READ), tags=["governance"])
    def impact_data_product(
        s: Svc, c: Cfg, rid: str, elements: str | None = None, contractFields: str | None = None
    ) -> dict:
        """A data product is about to change: everything downstream of it (data products, KPIs,
        objectives, capabilities, agents) and the owner roles to tell, with the reasons. Each
        effect is ``certain`` or ``likely`` with why: a link not attested, or, when the change is
        to given ``elements`` (data element IDs) or ``contractFields`` (contract field IDs, read
        as their elements; both comma-separated), a dependent not known to hold them."""
        return decide.data_change_impact(
            s.store, c.instance_base, rid, elements=_changing_elements(s, elements, contractFields)
        )

    @app.get("/api/v1/impact/data-products", dependencies=need(auth.READ), tags=["governance"])
    def impact_data_product_by_urn(
        s: Svc, c: Cfg, urn: str, elements: str | None = None, contractFields: str | None = None
    ) -> dict:
        """The same, finding the data product by its catalog URN (as DataHub names it)."""
        return decide.data_change_impact(
            s.store, c.instance_base, urn=urn, elements=_changing_elements(s, elements, contractFields)
        )

    def _changing_elements(s, elements: str | None, fields: str | None) -> list[str] | None:
        out = [e.strip() for e in (elements or "").split(",") if e.strip()]
        if fields:
            resolved, _ = prov._current(s.store)
            for f in (x.strip() for x in fields.split(",") if x.strip()):
                r = resolved.get(("contract-fields", f))
                if r is None:
                    raise HTTPException(404, f"No contract field '{f}'.")
                if r.values.get("dataElement"):
                    out.append(r.values["dataElement"])
        return sorted(set(out)) or None

    @app.get("/api/v1/proposals", dependencies=need(auth.READ), tags=["governance"])
    def proposals_list(s: Svc, type: str | None = None, id: str | None = None) -> list[dict]:
        """Accountability changes (reports to, roles filled, authorities, an agent's principal)
        waiting for attestation: the value proposed, the value in force meanwhile, and who is
        asked to attest it."""
        return proposals.pending(s.store, type_=type, rid=id)

    @app.post(
        "/api/v1/proposals/{type_}/{rid}/{field}",
        dependencies=need(auth.READ),
        status_code=201,
        tags=["governance"],
    )
    def proposals_settle(
        s: Svc, c: Cfg, dl: Log, who: Who, type_: str, rid: str, field: str, body: ProposalVerdictIn
    ) -> dict:
        """Attest a proposed accountability change (it enters the model) or dispute it (the value
        in force stays). Those asked to attest it, or the proposing source's owner role, may;
        stewards may settle any."""
        attester, signed_in = attester_for(s, c, who, body.attester)
        before = publish.model_version(s.store)
        try:
            out = proposals.settle(
                s.store,
                c.instance_base,
                type_,
                rid,
                field,
                verdict=body.verdict,
                attester=attester,
                role=body.role,
                source=body.source,
                note=body.note,
                signed_in=signed_in,
                owner_only=not who.has(*auth.STEWARD),
                ontology_dir=c.ontology_dir,
                log=dl,
            )
        except changesets.Conflict as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc), "report": exc.report})
        return {**out, **published(s, dl, who, before, None, None)}

    @app.get("/api/v1/catalog/lineage", dependencies=need(auth.READ), tags=["systems"])
    def lineage_status() -> dict:
        """The roll-up of DataHub's lineage to system flows: whether it is on, the last run (when
        and why it ran, how many datasets it read and placed on systems, the flows it found, the
        platforms no system claims, its problems or error), and the changes reported since this
        copy of the service started."""
        job = getattr(app.state, "lineage_job", None)
        lin = lineage_of(app)
        s = lin.settings()
        return {
            **s,
            "timeZone": clock.zone_name(),
            "nextNightly": lineage.next_nightly(s["nightlyAt"]).isoformat(timespec="minutes")
            if s["enabled"]
            else None,
            "job": job is not None,
            "changesSeen": job.changes if job else 0,
            "last": lin.last,
        }

    @app.get("/api/v1/catalog/lineage/settings", dependencies=need(auth.ADMIN), tags=["systems"])
    def lineage_settings_get() -> dict:
        """Whether the roll-up runs (``enabled``), its nightly time (``nightlyAt``, HH:MM in the
        install's time zone) and how long lineage must be quiet before it runs after changes
        (``settleSeconds``)."""
        return lineage_of(app).settings()

    @app.put("/api/v1/catalog/lineage/settings", dependencies=need(auth.ADMIN), tags=["systems"])
    def lineage_settings_put(who: Who, body: Annotated[dict, Body()]) -> dict:
        """Change ``enabled``, ``nightlyAt`` or ``settleSeconds`` (only what is given changes); the
        change is on the decision log."""
        try:
            return lineage_of(app).put_settings(body, by=who.subject)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/v1/catalog/lineage/run", dependencies=need(auth.ADMIN), tags=["systems"])
    def lineage_run() -> dict:
        """Roll DataHub's lineage up to system flows now, whether or not it is on."""
        try:
            return lineage_of(app).run("requested")
        except Exception as e:  # noqa: BLE001 — DataHub unreachable, or refused
            raise HTTPException(502, f"DataHub's lineage could not be read: {e}") from e

    @app.post(
        "/api/v1/catalog/lineage/changed",
        dependencies=need(auth.CONNECTOR),
        status_code=202,
        tags=["systems"],
    )
    def lineage_changed(body: Annotated[dict | None, Body()] = None) -> dict:
        """DataHub says lineage changed (deploy/datahub-actions sends this): the flows are rolled
        up again once changes have settled. ``urns``: the datasets that changed (counted).
        While the roll-up is off the report is accepted and ignored (``ignored``)."""
        job = getattr(app.state, "lineage_job", None)
        if job is None or not lineage_of(app).enabled:
            return {"ignored": "The lineage roll-up is off (Administration > Lineage)."}
        n = len((body or {}).get("urns") or []) or 1
        return {"rollUpInSeconds": round(job.changed(n)), "changesSeen": job.changes}

    @app.get("/api/v1/flows", dependencies=need(auth.READ), tags=["systems"])
    def flows_list(s: Svc, system: str | None = None) -> dict:
        """System-to-system flows: observed (rolled up from data product lineage, with the product
        pairs and sources behind each), declared (Sends data to systems, from the CMDB or an owner),
        the systems lineage covers, and where the two differ, each routed to the sending system's
        owner (also in the findings). ``system``: only the flows into and out of it."""
        return flows.for_system(flows.system_flows(s.store), system)

    def graph_model(s, c, who) -> graph.Model:
        """The effective model for graphs, with attestation status, findings and need to know."""
        resolved, atts = prov._current(s.store)
        found = findings.findings(s.store, c.instance_base)["findings"]
        sees_all = who.has(*auth.PERSONAL)
        return graph.Model(
            resolved,
            atts,
            found,
            withheld=(lambda t: frozenset()) if sees_all else (lambda t: auth.personal_fields(t, c, who)),
        )

    def graph_out(g: dict, fmt: str, name: str):
        if fmt == "cytoscape":
            return graph.cytoscape(g)
        if fmt == "json":
            return g
        if fmt == "graphml":
            return Response(
                graph.graphml(g),
                media_type="application/graphml+xml",
                headers={"Content-Disposition": f'attachment; filename="{name}.graphml"'},
            )
        if fmt == "gexf":
            return Response(
                graph.gexf(g),
                media_type="application/xml",
                headers={"Content-Disposition": f'attachment; filename="{name}.gexf"'},
            )
        raise HTTPException(422, "format must be cytoscape, json, graphml or gexf.")

    def standard_out(g, fmt: str, name: str) -> Response:
        try:
            text, media, ext = standards.serialize(g, fmt)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return Response(
            text, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}.{ext}"'}
        )

    @app.get("/api/v1/people/{pid}/access", dependencies=need(auth.READ), tags=["people"])
    def person_access(s: Svc, pid: str) -> dict:
        """What the person can access (from the identity system): the systems that come with the
        roles they fill (and which roles), the systems beyond them, each with the access exception
        that explains it or ``unexplained`` / ``expired`` (a finding for the system's owner), and
        what their roles need that they have not been given."""
        resolved, _ = prov._current(s.store)
        got = access.of_person(resolved, pid, clock.today())
        if got is None:
            raise HTTPException(404, f"No person {pid}.")
        return got

    @app.post("/api/v1/import/standards", dependencies=need(auth.CONNECTOR), tags=["standards"])
    async def import_standards(
        request: Request,
        s: Svc,
        c: Cfg,
        source: str,
        format: str = "turtle",
        skosAs: str | None = None,
        preview: bool = False,
    ) -> dict:
        """Read an ontology, vocabulary or taxonomy the organization already holds, in OWL 2 / RDF
        or SKOS (the body; ``format``: turtle, jsonld, xml or nt), into the model as ``source``.
        Individuals of the meta-model's classes, or of the organization's own classes declared
        subclasses or equivalents of them, become entities; a SKOS concept scheme becomes a
        hierarchy of ``skosAs`` (capabilities, objectives or processes). What fits no type is
        reported, not loaded, for a steward to place. Uploads are for administrators (and connectors:
        a scheduled job loading the organization's own files).

        ``preview=true`` only reports. Otherwise a changeset is opened (merge) with the items, to
        validate and commit as usual (``/api/v1/changesets/{id}/validate``, ``/commit``): every
        fact keeps its source and waits for its owners' attestation like any connector's."""
        text = (await request.body()).decode("utf-8", errors="replace")
        if not text.strip():
            raise HTTPException(422, "Send the ontology as the request body.")
        try:
            g = standards.parse(text, format)
            got = standards.read(g, c.instance_base, skos_as=skosAs)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        out = {k: v for k, v in got.items() if k != "items"}
        out["items"] = len(got["items"])
        out["triples"] = len(g)
        if preview or not got["items"]:
            out["preview"] = got["items"][:50]
            return out
        try:
            cs = changesets.create(
                s.store,
                source=source,
                mode="merge",
                kind="api",
                description=f"Standards import ({format})",
                connector="standards",
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        changesets.add_items(s.store, cs["id"], got["items"])
        out["changeset"] = cs["id"]
        out["next"] = f"Validate and commit: /api/v1/changesets/{cs['id']}/validate, then /commit."
        return out

    @app.post("/api/v1/import/contracts", dependencies=need(auth.CONNECTOR), tags=["standards"])
    async def import_contract(
        request: Request,
        s: Svc,
        source: str,
        dataProduct: str | None = None,
        preview: bool = False,
    ) -> dict:
        """Read an Open Data Contract Standard (ODCS v3) document (the body, YAML or JSON): one
        data contract, for ``dataProduct`` (its ID; or the contract's own ``dataProduct``, by
        name or catalog URN), and a contract field per property, each bound to the business data
        element it carries (contracts.py says how) and checked: unbound, an element the product
        does not contain, or classified below the element's sensitivity.

        ``preview=true`` only reports. Otherwise a merge changeset of ``source`` holds the contract
        and its fields, to validate and commit as usual; a new source is registered in the
        ``catalog`` category. Uploads are for administrators (and connectors)."""
        data = await request.body()
        if not data:
            raise HTTPException(422, "Send the contract as the request body.")
        try:
            doc = contracts.parse(data)
            resolved, _ = prov._current(s.store)
            got = contracts.read(doc, resolved, dataProduct)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        items = got.pop("items")
        if preview:
            return got
        held = {x["source"]: x["category"] for x in changesets.list_sources(s.store)}
        cats = {**held, **prov.categories(s.store)}
        try:
            if source not in cats:
                prov.register_source(s.store, source, "catalog", description="Data contracts (ODCS)")
            cs = changesets.create(
                s.store,
                source=source,
                mode="merge",
                kind="api",
                description=f"Data contract {got['contract']['odcsId']}",
                connector="odcs",
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        changesets.add_items(s.store, cs["id"], items)
        return {
            **got,
            "changeset": cs["id"],
            "next": f"Validate and commit: /api/v1/changesets/{cs['id']}/validate, then /commit.",
        }

    @app.post("/api/v1/import/documents", dependencies=need(auth.CONNECTOR), tags=["standards"])
    async def import_documents(
        request: Request,
        s: Svc,
        source: str,
        filename: str,
        preview: bool = False,
        minFit: Annotated[float, Query(ge=0, le=1)] = documents.MIN_FIT,
        only: str | None = None,
    ) -> dict:
        """Read a document (the body; ``filename`` says what kind: .xlsx, .csv, .docx, .md or
        .txt) for candidate facts: its tables and its "Field: value" blocks, each placed against
        the model's types and given a fit from 0 to 1 with notes (fields not recognized,
        references that name nothing in the model, values outside a field's list, missing
        required fields, and whether it updates an entity already held). Blocks that fit no type
        are listed.

        ``preview=true`` only reports. Otherwise the candidates with a fit of at least
        ``minFit`` (or those listed in ``only``, as positions in the preview) are a changeset of
        ``source``, registered in the ``document`` category: below every system of record and the
        workbook, and like any source's facts waiting for their owners' attestation. Uploads are
        for administrators (and connectors)."""
        data = await request.body()
        if not data:
            raise HTTPException(422, "Send the document as the request body.")
        try:
            blocks = documents.read(filename, data)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - a damaged file is the sender's to fix
            raise HTTPException(422, f"That file could not be read: {str(exc)[:200]}") from exc
        resolved, _ = prov._current(s.store)
        got = documents.assess(blocks, resolved)
        out = {"blocks": len(blocks), **got}
        if preview:
            return out
        if only:
            try:
                picks = sorted({int(x) for x in only.split(",") if x.strip()})
            except ValueError as exc:
                raise HTTPException(422, "only is a list of positions, e.g. 0,2,5.") from exc
            chosen = [got["candidates"][i] for i in picks if 0 <= i < len(got["candidates"])]
        else:
            chosen = [c for c in got["candidates"] if c["fit"] >= minFit]
        if not chosen:
            out["loaded"] = 0
            return out
        # A source that holds anything already (registered or not) keeps its category: documents
        # get a source of their own, so they never rank as a system of record or the workbook.
        held = {x["source"]: x["category"] for x in changesets.list_sources(s.store)}
        cats = {**held, **prov.categories(s.store)}
        if source in cats and cats[source] != "document":
            raise HTTPException(
                422, f"{source} is a {cats[source]} source; give documents a source of their own."
            )
        try:
            if source not in cats:
                prov.register_source(s.store, source, "document", description=f"Documents, first {filename}")
            cs = changesets.create(
                s.store,
                source=source,
                mode="merge",
                kind="api",
                description=f"Document: {filename}",
                file=filename,
                connector="documents",
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        changesets.add_items(
            s.store, cs["id"], [{"type": c["type"], "op": "upsert", "entity": c["entity"]} for c in chosen]
        )
        out["loaded"] = len(chosen)
        out["changeset"] = cs["id"]
        out["next"] = f"Validate and commit: /api/v1/changesets/{cs['id']}/validate, then /commit."
        return out

    @app.get("/api/v1/export/model", dependencies=need(auth.READ), tags=["standards"])
    def export_model(s: Svc, c: Cfg, who: Who, format: str = "turtle", ontology: bool = False) -> Response:
        """The organizational model in W3C standards: every entity of the effective model as an
        OWL 2 individual of the meta-model's classes, in RDF (``format``: turtle, jsonld, xml or nt).
        ``ontology=true`` adds the meta-model's own OWL ontology. Personal fields the caller has no
        need for are left out."""
        if format not in standards.FORMATS:
            raise HTTPException(422, f"format is one of: {', '.join(standards.FORMATS)}.")
        resolved, _ = prov._current(s.store)
        sees_all = who.has(*auth.PERSONAL)
        hidden = (lambda t: frozenset()) if sees_all else (lambda t: auth.personal_fields(t, c, who))
        g = standards.model(
            resolved, c.instance_base, hidden, ontology_dir=c.ontology_dir if ontology else None
        )
        return standard_out(g, format, "veromesh-model")

    @app.get("/api/v1/export/vocabulary", dependencies=need(auth.READ), tags=["standards"])
    def export_vocabulary(s: Svc, c: Cfg, format: str = "turtle") -> Response:
        """The model's vocabulary as SKOS concept schemes: the entity types (each matched to its OWL
        class), every list of allowed values, the business capability map and the objectives, each
        as a hierarchy (``format``: turtle, jsonld, xml or nt)."""
        if format not in standards.FORMATS:
            raise HTTPException(422, f"format is one of: {', '.join(standards.FORMATS)}.")
        resolved, _ = prov._current(s.store)
        return standard_out(standards.vocabulary(resolved, c.instance_base), format, "veromesh-vocabulary")

    @app.get("/api/v1/graph/model", dependencies=need(auth.READ), tags=["model"])
    def graph_model_view(s: Svc, c: Cfg, who: Who, format: str = "cytoscape"):
        """The model view: one node per entity type with how many are held (``count``), one edge
        per kind of reference between types with how many there are. ``format``: cytoscape
        (Cytoscape.js and Cytoscape desktop JSON), json, graphml (yEd, Gephi, Cytoscape) or gexf
        (Gephi)."""
        return graph_out(graph.model(graph_model(s, c, who)), format, "veromesh-model")

    @app.get("/api/v1/graph", dependencies=need(auth.READ), tags=["model"])
    def graph_entities(
        s: Svc,
        c: Cfg,
        who: Who,
        type: str | None = None,
        domain: str | None = None,
        focus: str | None = None,
        depth: Annotated[int, Query(ge=0, le=graph.MAX_DEPTH)] = 1,
        limit: Annotated[int, Query(ge=1, le=graph.MAX_LIMIT)] = 2000,
        format: str = "cytoscape",
    ):
        """The model's entities as a graph: nodes are entities (name, type, attestation status,
        findings), edges the references between them. ``focus`` (``type/id``, e.g.
        ``systems/Erp``) gives that entity's neighbourhood ``depth`` steps out (each node says how
        many neighbours it has that are not shown: ``more``); ``type`` (comma-separated) and
        ``domain`` (a domain's types, e.g. ``systems``) narrow it; at most ``limit`` nodes
        (``truncated`` says when more were left out). Need to know applies: personal fields and the
        references held in them are left out for callers without the need. ``format`` as for
        ``/api/v1/graph/model``."""
        types = None
        if type:
            types = [t.strip() for t in type.split(",") if t.strip()]
            bad = [t for t in types if t not in graph.node_types()]
            if bad:
                raise HTTPException(422, f"Unknown or non-node types: {', '.join(bad)}.")
        if domain:
            ds = domains.current(s.store)
            if domain not in ds:
                raise HTTPException(404, f"No domain '{domain}'.")
            dtypes = [t for t in (ds[domain].get("fields") or {}) if t in graph.node_types()]
            types = [t for t in (types or dtypes) if t in dtypes]
        key = None
        if focus:
            t, _, rid = focus.partition("/")
            if t not in graph.node_types() or not rid:
                raise HTTPException(422, "focus is type/id, e.g. systems/Erp.")
            key = (t, rid)
        try:
            g = graph.entities(graph_model(s, c, who), types=types, focus=key, depth=depth, limit=limit)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        return graph_out(g, format, "veromesh-graph")

    @app.get("/api/v1/graph/palette", dependencies=need(auth.READ), tags=["model"])
    def graph_palette() -> dict:
        """The Model map's colours (per entity type, per attestation status, background, edges,
        text) and each type's shape. Administrators set the colours (Administration > Model map)."""
        return graph.palette(usage_of(app).store)

    @app.put("/api/v1/graph/palette", dependencies=need(auth.ADMIN), tags=["model"])
    def graph_palette_put(who: Who, dl: Log, body: Annotated[dict, Body()]) -> dict:
        """Change the Model map's colours (only what is given; ``{"reset": true}`` goes back to
        VeroMesh's palette). Colours are #RRGGBB. On the decision log."""
        store = usage_of(app).store
        if body == {"reset": True}:
            store.put_setting(graph.PALETTE_SETTING, {})
            change = {"reset": True}
        else:
            try:
                change = graph.check_palette(body)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            stored = store.setting(graph.PALETTE_SETTING) or {}
            merged = {**stored, **change}
            for k in ("types", "attestation"):
                if k in change:
                    merged[k] = {**(stored.get(k) or {}), **change[k]}
            store.put_setting(graph.PALETTE_SETTING, merged)
        dl.append(
            {
                "kind": "configuration",
                "setting": graph.PALETTE_SETTING,
                "value": change,
                "outcome": "changed",
                "subject": who.subject,
            }
        )
        return graph.palette(store)

    # ------------------------------------------------------------ the galaxy (galaxy.py)

    def galaxy_view(s, c, who) -> tuple[str, object]:
        """The caller's view (what they may see, the importance rules) and how to build it."""
        sees_all = who.has(*auth.PERSONAL)
        withheld = {
            t: (frozenset() if sees_all else auth.personal_fields(t, c, who)) for t in graph.node_types()
        }
        rules = galaxy.settings(usage_of(app).store)
        rules["confidence"] = galaxy.confidence_settings(usage_of(app).store)
        rules["fidelity"] = {src: fidelity.band(s.store, src) for src in sorted(fidelity.sources(s.store))}
        view = galaxy.view_key(withheld, rules)

        def make():
            return graph_model(s, c, who), rules

        return view, make

    def galaxy_at(s, c, who, version: str) -> galaxy.Galaxy:
        view, _ = galaxy_view(s, c, who)
        g = galaxy.by_version(s.store, view, version)
        if g is None:
            raise HTTPException(
                409, "The model or its settings changed since the map was loaded: load it again."
            )
        return g

    @app.get("/api/v1/graph/galaxy", dependencies=need(auth.READ), tags=["model"])
    def galaxy_header(s: Svc, c: Cfg, who: Who, wait: bool = False) -> dict:
        """The galaxy: every entity as a planet (colour its type, size its importance) in solar
        systems around the most important entities, laid out on the server for a flat map and for
        3D. This header names the version, the types, the systems (name, first node, count,
        centre, radius) and how to read ``nodes.bin``. After an edit the previous layout comes
        back with ``stale: true`` while the new one is built; ``wait=true`` waits for it."""
        view, make = galaxy_view(s, c, who)
        g, stale = galaxy.current(s.store, view, make, wait=wait)
        return galaxy.public_header(g, stale)

    @app.get("/api/v1/graph/galaxy/{version}/nodes.bin", dependencies=need(auth.READ), tags=["model"])
    def galaxy_nodes(s: Svc, c: Cfg, who: Who, version: str):
        """Every node packed (the header's ``layout.format``): positions in 2D and 3D, importance,
        type, attestation status, findings and whether it is a system's star."""
        g = galaxy_at(s, c, who, version)
        return Response(
            g.packed,
            media_type="application/octet-stream",
            headers={"Cache-Control": "private, max-age=86400, immutable"},
        )

    @app.get("/api/v1/graph/galaxy/{version}/labels", dependencies=need(auth.READ), tags=["model"])
    def galaxy_labels(
        s: Svc,
        c: Cfg,
        who: Who,
        version: str,
        start: Annotated[int, Query(ge=0)] = 0,
        count: Annotated[int, Query(ge=1, le=galaxy.LABELS_MAX)] = 1000,
    ) -> dict:
        """Names of nodes ``start`` to ``start + count`` (a system's nodes are contiguous)."""
        g = galaxy_at(s, c, who, version)
        return {"start": start, "labels": g.labels(start, count)}

    @app.get("/api/v1/graph/galaxy/{version}/nodes/{index}", dependencies=need(auth.READ), tags=["model"])
    def galaxy_node(s: Svc, c: Cfg, who: Who, version: str, index: int) -> dict:
        """One node: the entity's details (attestation, findings, importance, its system) and its
        references in both directions, each with the other node's index."""
        g = galaxy_at(s, c, who, version)
        if not 0 <= index < g.count:
            raise HTTPException(404, "No such node.")
        return g.node(index)

    @app.get("/api/v1/graph/galaxy/{version}/find", dependencies=need(auth.READ), tags=["model"])
    def galaxy_find(s: Svc, c: Cfg, who: Who, version: str, q: str) -> list[dict]:
        """Nodes whose name contains ``q`` (at most 20), with their index, to fly to."""
        return galaxy_at(s, c, who, version).find(q)

    @app.get("/api/v1/graph/galaxy/{version}/around/{index}", dependencies=need(auth.READ), tags=["model"])
    def galaxy_around(
        s: Svc, c: Cfg, who: Who, version: str, index: int, depth: Annotated[int, Query(ge=1, le=4)] = 1
    ) -> dict:
        """The nodes within ``depth`` references of one node, either direction, each with its
        distance (the solar view centred on an entity)."""
        g = galaxy_at(s, c, who, version)
        if not 0 <= index < g.count:
            raise HTTPException(404, "No such node.")
        near = g.around(index, depth)
        return {"center": index, "depth": depth, "indexes": list(near), "distance": list(near.values())}

    @app.post("/api/v1/graph/galaxy/{version}/around", dependencies=need(auth.READ), tags=["model"])
    def galaxy_around_set(s: Svc, c: Cfg, who: Who, version: str, body: Annotated[dict, Body()]) -> dict:
        """What is related to a set of nodes (an aspect, such as a query's matches, put at the
        centre of the solar view): ``{"indexes": [...], "depth": 1-4, "types": [...]}``. Answers
        the set (distance 0) and everything within ``depth`` references of any of it, of
        ``types`` if given, each with its distance and the shown node it hangs from (``parent``:
        a member of the set, or a related node nearer it), so each can be drawn joined to the set."""
        g = galaxy_at(s, c, who, version)
        members = body.get("indexes")
        if not isinstance(members, list) or not members or not all(isinstance(i, int) for i in members):
            raise HTTPException(422, "indexes is a list of node indexes.")
        if len(members) > galaxy.ASPECT_MAX:
            raise HTTPException(
                422, f"An aspect holds at most {galaxy.ASPECT_MAX:,} entities; narrow the query."
            )
        if any(not 0 <= i < g.count for i in members):
            raise HTTPException(404, "No such node.")
        depth = body.get("depth", 1)
        if not isinstance(depth, int) or not 1 <= depth <= 4:
            raise HTTPException(422, "depth is 1 to 4.")
        types = set(body.get("types") or [])
        bad = types - set(graph.node_types())
        if bad:
            raise HTTPException(422, f"Not entity types on the map: {', '.join(sorted(bad))}.")
        dist, parent = g.around_set(members, depth)
        if types:
            ti = {t: k for k, t in enumerate(g.header["types"])}
            want = {ti[t] for t in types if t in ti}
            kind = np.frombuffer(g.packed, np.uint8, g.count, 11 * g.count)
            dist = {i: d for i, d in dist.items() if d == 0 or int(kind[i]) in want}
        shown = {}
        for i, d in dist.items():
            if d == 0:
                continue
            p = parent.get(i)
            while p is not None and p not in dist:
                p = parent.get(p)
            shown[i] = p
        keys = list(dist)
        return {
            "indexes": keys,
            "distance": [dist[i] for i in keys],
            "parent": [shown.get(i, -1) if dist[i] else -1 for i in keys],
            "members": len(set(members)),
            # The first members' names, for the side panel's list.
            "names": {i: g.labels(i, 1)[0] for i in list(dict.fromkeys(members))[:300]},
        }

    @app.get("/api/v1/graph/galaxy/{version}/query", dependencies=need(auth.READ), tags=["model"])
    def galaxy_query(
        s: Svc,
        c: Cfg,
        who: Who,
        version: str,
        type: str | None = None,
        name: str = "",
        where: Annotated[list[str] | None, Query()] = None,
        status: str | None = None,
        minConfidence: Annotated[float, Query(ge=0, le=1)] = 0.0,
        maxConfidence: Annotated[float, Query(ge=0, le=1)] = 1.0,
        findings: bool | None = None,
        center: int | None = None,
        depth: Annotated[int, Query(ge=1, le=4)] = 1,
        limit: Annotated[int, Query(ge=1, le=galaxy.QUERY_MAX)] = galaxy.QUERY_MAX,
    ) -> dict:
        """The nodes that match every condition given: types (comma list), a name containing
        ``name``, fields containing values (``where=field:value``, repeatable), attestation
        status (comma list), confidence between ``minConfidence`` and ``maxConfidence``, with or
        without findings, within ``depth`` references of node ``center``. Only fields the caller
        may see can be searched; personal fields they have no need for are refused."""
        g = galaxy_at(s, c, who, version)
        types = {t for t in (type or "").split(",") if t}
        bad = types - set(graph.node_types())
        if bad:
            raise HTTPException(422, f"Not entity types on the map: {', '.join(sorted(bad))}.")
        conds = []
        for w in where or []:
            f, sep, v = w.partition(":")
            if not sep or not f or not v.strip():
                raise HTTPException(422, "where is field:value.")
            conds.append((f, v))
        if conds and not who.has(*auth.PERSONAL):
            hidden = set().union(*(auth.personal_fields(t, c, who) for t in (types or graph.node_types())))
            refused = sorted({f for f, _ in conds} & hidden)
            if refused:
                raise HTTPException(403, f"You may not search by {', '.join(refused)}: it is personal.")
        statuses = {x for x in (status or "").split(",") if x}
        if statuses - set(galaxy.STATUSES[1:]):
            raise HTTPException(422, f"status is any of: {', '.join(galaxy.STATUSES[1:])}.")
        if center is not None and not 0 <= center < g.count:
            raise HTTPException(404, "No such node to centre on.")
        r = g.query(
            types=types or None,
            name=name,
            where=conds,
            statuses=statuses or None,
            min_conf=minConfidence,
            max_conf=maxConfidence,
            findings=findings,
            center=center,
            depth=depth,
            limit=limit,
        )
        return {"total": r["total"], "indexes": r["indexes"], "truncated": r["total"] > len(r["indexes"])}

    @app.get("/api/v1/graph/galaxy/{version}/index", dependencies=need(auth.READ), tags=["model"])
    def galaxy_index(s: Svc, c: Cfg, who: Who, version: str, id: str) -> dict:
        """The node of one entity (``id`` is ``type/id``), to centre the map on it."""
        g = galaxy_at(s, c, who, version)
        t, sep, rid = id.partition("/")
        gi = g.index_of(t, rid) if sep else None
        if gi is None:
            raise HTTPException(404, f"No {id} on the map.")
        return {"index": gi}

    @app.get("/api/v1/graph/fields", dependencies=need(auth.READ), tags=["model"])
    def graph_fields(c: Cfg, who: Who) -> dict:
        """Each entity type on the map with its description and its fields: name, label, kind,
        description, choices, and the types a reference points to. Personal fields the caller has
        no need for are left out (they can be neither seen nor searched)."""
        sees_all = who.has(*auth.PERSONAL)
        out = {}
        for t in graph.node_types():
            hidden = set() if sees_all else auth.personal_fields(t, c, who)
            fields = []
            for col in entities.TYPES[t].cols:
                k = entities.field_key(col)
                if k in hidden or col.kind == "id":
                    continue
                f = {"field": k, "label": col.header, "kind": col.kind, "help": col.help}
                if col.kind in ("str_enum", "iri_enum") and col.values:
                    f["values"] = list(col.values)
                if col.kind == "ref":
                    f["targets"] = [graph.SHEET_TYPE[x] for x in col.targets if x in graph.SHEET_TYPE]
                fields.append(f)
            out[t] = {"label": graph.label(t), "help": entities.TYPES[t].help, "fields": fields}
        return out

    def aspect_refusal(c, who, a: dict) -> str | None:
        """Why the caller may not run this aspect: it searches a personal field they may not see."""
        if who.has(*auth.PERSONAL):
            return None
        q = a.get("query") or {}
        types = [t for t in str(q.get("type") or "").split(",") if t] or list(graph.node_types())
        hidden = set().union(*(auth.personal_fields(t, c, who) for t in types))
        used = sorted({w.split(":", 1)[0] for w in q.get("where") or []} & hidden)
        return f"It searches by {', '.join(used)}, which is personal." if used else None

    def aspect_out(c, who, a: dict) -> dict:
        refused = aspect_refusal(c, who, a)
        mine = a.get("owner") == who.subject
        return {
            **{k: v for k, v in a.items() if k != "owner"},
            "mine": mine,
            "mayChange": aspects.may_change(a, who.subject, who.has(auth.ADMIN)),
            "usable": refused is None,
            **({"refused": refused} if refused else {}),
        }

    def hidden_for(c, who):
        if who.has(*auth.PERSONAL):
            return lambda t: frozenset()
        return lambda t: auth.personal_fields(t, c, who)

    @app.get("/api/v1/graph/groupings", dependencies=need(auth.READ), tags=["model"])
    def graph_groupings(c: Cfg, who: Who) -> dict:
        """What each type can be grouped by on the Model map (Group by): its lists of allowed
        values, its single references, a person's department, and the department read through the
        owner role. Personal fields the caller may not see are left out."""
        return groups.options(hidden_for(c, who))

    @app.get("/api/v1/graph/galaxy/{version}/groups", dependencies=need(auth.READ), tags=["model"])
    def galaxy_groups(s: Svc, c: Cfg, who: Who, version: str, type: str, field: str) -> dict:
        """The entities of ``type`` in one group per value of ``field`` (one solar system each, on
        the Model map): each group's key, label and member nodes, largest first, an Unassigned
        group for those with no value, and how many references run between each pair of groups."""
        g = galaxy_at(s, c, who, version)
        allowed = {o["field"] for o in groups.options(hidden_for(c, who)).get(type, [])}
        if field not in allowed:
            raise HTTPException(422, f"{type} cannot be grouped by {field} (or you may not see it).")
        resolved, _ = prov._current(s.store)
        try:
            out = groups.group(resolved, type, field, g.index_of)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"type": type, "field": field, "groups": out, "links": groups.links(g, out)}

    @app.get("/api/v1/graph/aspects", dependencies=need(auth.READ), tags=["model"])
    def aspects_list(c: Cfg, who: Who) -> list[dict]:
        """The caller's own aspects and the shared ones (saved queries of the Model map), each
        saying whether the caller may change it and may run it (an aspect that searches a personal
        field the caller may not see is not run for them)."""
        return [aspect_out(c, who, a) for a in aspects.visible(usage_of(app).store, who.subject)]

    @app.post("/api/v1/graph/aspects", dependencies=need(auth.READ), tags=["model"])
    def aspects_create(c: Cfg, who: Who, dl: Log, body: Annotated[dict, Body()]) -> dict:
        """Save an aspect: ``{"name", "description", "query": {type, name, where, status,
        minConfidence, maxConfidence, findings}, "depth", "shared"}``. Anyone who may read the
        model keeps their own; only administrators share one with everyone (on the decision log)."""
        try:
            clean = aspects.check(body)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if clean["shared"] and not who.has(auth.ADMIN):
            raise HTTPException(403, "Only administrators share aspects with everyone; save it as your own.")
        if aspect_refusal(c, who, clean):
            raise HTTPException(403, aspect_refusal(c, who, clean))
        try:
            a = aspects.create(usage_of(app).store, who.subject, clean)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if a["shared"]:
            dl.append(
                {
                    "kind": "configuration",
                    "setting": aspects.SETTING,
                    "value": {"created": a["id"], "name": a["name"], "query": a["query"]},
                    "outcome": "changed",
                    "subject": who.subject,
                }
            )
        return aspect_out(c, who, a)

    @app.put("/api/v1/graph/aspects/{aid}", dependencies=need(auth.READ), tags=["model"])
    def aspects_update(c: Cfg, who: Who, dl: Log, aid: str, body: Annotated[dict, Body()]) -> dict:
        """Change an aspect: one's own, or (administrators) a shared one."""
        store = usage_of(app).store
        a = aspects.get(store, aid)
        if a is None:
            raise HTTPException(404, "No such aspect.")
        if not aspects.may_change(a, who.subject, who.has(auth.ADMIN)):
            raise HTTPException(403, "Only administrators change a shared aspect; you may change your own.")
        try:
            clean = aspects.check({**a, **body})
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if clean["shared"] and not who.has(auth.ADMIN):
            raise HTTPException(403, "Only administrators share aspects with everyone.")
        new = aspects.update(store, aid, clean)
        if a.get("shared") or new["shared"]:
            dl.append(
                {
                    "kind": "configuration",
                    "setting": aspects.SETTING,
                    "value": {
                        "changed": aid,
                        "name": new["name"],
                        "query": new["query"],
                        "shared": new["shared"],
                    },
                    "outcome": "changed",
                    "subject": who.subject,
                }
            )
        return aspect_out(c, who, new)

    @app.delete("/api/v1/graph/aspects/{aid}", dependencies=need(auth.READ), tags=["model"])
    def aspects_delete(who: Who, dl: Log, aid: str) -> dict:
        """Remove an aspect: one's own, or (administrators) a shared one."""
        store = usage_of(app).store
        a = aspects.get(store, aid)
        if a is None:
            raise HTTPException(404, "No such aspect.")
        if not aspects.may_change(a, who.subject, who.has(auth.ADMIN)):
            raise HTTPException(403, "Only administrators remove a shared aspect; you may remove your own.")
        aspects.delete(store, aid)
        if a.get("shared"):
            dl.append(
                {
                    "kind": "configuration",
                    "setting": aspects.SETTING,
                    "value": {"deleted": aid, "name": a["name"]},
                    "outcome": "changed",
                    "subject": who.subject,
                }
            )
        return {"deleted": aid}

    @app.get("/api/v1/graph/galaxy/{version}/aspects/{aid}", dependencies=need(auth.READ), tags=["model"])
    def aspects_open(s: Svc, c: Cfg, who: Who, version: str, aid: str) -> dict:
        """An aspect's members now, worked out with the caller's permissions: the aspect and the
        nodes that match its query (to put at the centre of the solar view)."""
        a = aspects.get(usage_of(app).store, aid)
        if a is None or not (a.get("shared") or a.get("owner") == who.subject):
            raise HTTPException(404, "No such aspect.")
        refused = aspect_refusal(c, who, a)
        if refused:
            raise HTTPException(403, refused)
        q = a["query"]
        r = galaxy_query(
            s,
            c,
            who,
            version,
            type=q.get("type"),
            name=q.get("name", ""),
            where=q.get("where"),
            status=q.get("status"),
            minConfidence=q.get("minConfidence", 0.0),
            maxConfidence=q.get("maxConfidence", 1.0),
            findings=q.get("findings"),
            center=None,
            depth=1,
            limit=galaxy.ASPECT_MAX,
        )
        return {"aspect": aspect_out(c, who, a), **r}

    @app.get("/api/v1/graph/confidence", dependencies=need(auth.READ), tags=["model"])
    def confidence_get() -> dict:
        """How attestation confidence is worked out: a score per attestation status and per source
        fidelity band, their weights, and what each finding takes off."""
        return galaxy.confidence_settings(usage_of(app).store)

    @app.put("/api/v1/graph/confidence", dependencies=need(auth.ADMIN), tags=["model"])
    def confidence_put(who: Who, dl: Log, body: Annotated[dict, Body()]) -> dict:
        """Change how attestation confidence is worked out (``{"reset": true}`` back to VeroMesh's
        defaults). On the decision log."""
        store = usage_of(app).store
        if body == {"reset": True}:
            store.put_setting(galaxy.CONFIDENCE_SETTING, {})
            change = {"reset": True}
        else:
            try:
                change = galaxy.check_confidence(body)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            stored = store.setting(galaxy.CONFIDENCE_SETTING) or {}
            for k, v in change.items():
                stored[k] = {**(stored.get(k) or {}), **v} if isinstance(v, dict) else v
            store.put_setting(galaxy.CONFIDENCE_SETTING, stored)
        dl.append(
            {
                "kind": "configuration",
                "setting": galaxy.CONFIDENCE_SETTING,
                "value": change,
                "outcome": "changed",
                "subject": who.subject,
            }
        )
        return galaxy.confidence_settings(store)

    # ---------------------------------------------------------------- field-level encryption

    @app.get("/api/v1/admin/field-encryption", dependencies=need(auth.ADMIN), tags=["admin"])
    def field_encryption_status(s: Svc, c: Cfg) -> dict:
        """Whether personal fields are encrypted, which, and what wraps the data key (never the
        key itself) (issue #35, fieldcrypt.py)."""
        return fieldcrypt.status(s.store, c)

    @app.post("/api/v1/admin/field-encryption/rewrap", dependencies=need(auth.ADMIN), tags=["admin"])
    def field_encryption_rewrap(s: Svc, c: Cfg, who: Who, dl: Log) -> dict:
        """Rotate: wrap the same data key under the wrapping key's current version (after rotating
        it in OpenBao or Key Vault, or setting a new VEROMESH_FIELD_KEK with the old one as
        VEROMESH_FIELD_KEK_PREVIOUS). Nothing is re-encrypted. Logged."""
        try:
            out = fieldcrypt.rewrap(s.store, c)
        except fieldcrypt.KeyError_ as exc:
            raise HTTPException(409, str(exc)) from exc
        dl.append(
            {
                "kind": "configuration",
                "setting": "field-encryption",
                "value": {"rewrapped": True, "wrappedBy": out["wrappedBy"]},
                "outcome": "changed",
                "subject": who.subject,
            }
        )
        return out

    @app.post("/api/v1/admin/field-encryption/seal-existing", dependencies=need(auth.ADMIN), tags=["admin"])
    def field_encryption_seal(s: Svc, c: Cfg, who: Who, dl: Log) -> dict:
        """Seal the chosen fields wherever the store still holds them in the clear (source graphs,
        claims, the effective model, staged changesets): once after switching encryption on or
        adding a field. Existing decision-log entries are left as they are. Logged."""
        try:
            out = fieldcrypt.seal_existing(s.store)
        except fieldcrypt.KeyError_ as exc:
            raise HTTPException(409, str(exc)) from exc
        prov.rebuild(s.store, c.instance_base)  # the effective model, from the sealed claims
        dl.append(
            {
                "kind": "configuration",
                "setting": "field-encryption",
                "value": {"sealedExisting": out},
                "outcome": "changed",
                "subject": who.subject,
            }
        )
        return out

    # ---------------------------------------------------------------- the AI model

    @app.get("/api/v1/ai/model", dependencies=need(auth.ADMIN), tags=["ai"])
    def ai_model_get(c: Cfg) -> dict:
        """The language model VeroMesh may use (aimodels.py): an OpenAI-compatible endpoint and a
        model, where the model comes from and how VeroMesh regards it, and VeroMesh's reference
        models. The key is never shown, only whether one is set."""
        return aimodels.view(usage_of(app).store.setting(aimodels.SETTING), bool(c.ai_api_key))

    @app.put("/api/v1/ai/model", dependencies=need(auth.ADMIN), tags=["ai"])
    def ai_model_put(c: Cfg, who: Who, dl: Log, body: Annotated[dict, Body()]) -> dict:
        """Set the endpoint, the model, or whether it is on. A model from a developer based in
        China (status ``caution``) is allowed, but only with ``"confirm": true`` after its warning
        (409 without, with the warning); the choice, and the warning shown, go on the decision
        log."""
        try:
            change = aimodels.check(body)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        store = usage_of(app).store
        stored = {**(store.setting(aimodels.SETTING) or {}), **change}
        cls = aimodels.classify(stored["model"]) if stored.get("model") else None
        if "model" in change and cls and cls["status"] == "caution":
            if not body.get("confirm"):
                raise HTTPException(
                    status_code=409,
                    detail={"warning": cls["warning"], "classification": cls, "needsConfirm": True},
                )
            stored["confirmedBy"] = who.subject
            stored["confirmedAt"] = datetime.now(UTC).isoformat(timespec="seconds")
        elif "model" in change:
            stored.pop("confirmedBy", None)
            stored.pop("confirmedAt", None)
        if stored.get("enabled") and not (stored.get("endpoint") and stored.get("model")):
            raise HTTPException(422, "Give an endpoint and a model before turning it on.")
        store.put_setting(aimodels.SETTING, stored)
        # What was chosen, with how VeroMesh regards the model and the warning shown, if any.
        value = dict(change)
        if cls and "model" in change:
            value["modelStatus"] = cls["status"]
            if cls.get("warning"):
                value["warning"] = cls["warning"]
        entry = {
            "kind": "configuration",
            "setting": aimodels.SETTING,
            "value": value,
            "outcome": "changed",
            "subject": who.subject,
        }
        dl.append(entry)
        return aimodels.view(stored, bool(c.ai_api_key))

    @app.post("/api/v1/ai/model/check", dependencies=need(auth.ADMIN), tags=["ai"])
    def ai_model_check(c: Cfg) -> dict:
        """Ask the endpoint which models it offers (each placed against the catalogue) and, with a
        model set, send it a one-word question, to show the connection works. Nothing from the
        model is kept."""
        s = usage_of(app).store.setting(aimodels.SETTING) or {}
        if not s.get("endpoint"):
            raise HTTPException(422, "Set the endpoint first.")
        return aimodels.probe(s["endpoint"], s.get("model") or "", c.ai_api_key)

    @app.get("/api/v1/graph/importance", dependencies=need(auth.READ), tags=["model"])
    def importance_get() -> dict:
        """How each type's importance (a planet's size) is worked out, and what it can follow:
        ``dependents`` (how many references point at it, the default), ``inbound`` (one kind of
        reference, e.g. span of control) or ``value`` (a numeric or ranked field, e.g. criticality),
        mixed with dependents by ``weight``; and the size of a solar system."""
        return {**galaxy.settings(usage_of(app).store), "options": galaxy.options()}

    @app.put("/api/v1/graph/importance", dependencies=need(auth.ADMIN), tags=["model"])
    def importance_put(who: Who, dl: Log, body: Annotated[dict, Body()]) -> dict:
        """Change how importance is worked out (only the types given; ``{"reset": true}`` goes back
        to dependents for every type). On the decision log."""
        store = usage_of(app).store
        if body == {"reset": True}:
            store.put_setting(galaxy.IMPORTANCE_SETTING, {})
            change = {"reset": True}
        else:
            try:
                change = galaxy.check_settings(body)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            stored = store.setting(galaxy.IMPORTANCE_SETTING) or {}
            merged = {**stored, **change}
            if "types" in change:
                merged["types"] = {**(stored.get("types") or {}), **change["types"]}
            store.put_setting(galaxy.IMPORTANCE_SETTING, merged)
        dl.append(
            {
                "kind": "configuration",
                "setting": galaxy.IMPORTANCE_SETTING,
                "value": change,
                "outcome": "changed",
                "subject": who.subject,
            }
        )
        return {**galaxy.settings(store), "options": galaxy.options()}

    @app.get("/api/v1/matching", dependencies=need(auth.STEWARD), tags=["systems"])
    def matching_overview(s: Svc) -> dict:
        """Entity matching (matching.py): the systems and system instances that may be the same
        (``candidates``: the same CMDB ID or similar names, not yet decided), the aliases in force
        (an ID a source uses -> the system VeroMesh keeps, how and by whom) and the pairs decided
        different."""
        return matching.overview(s.store)

    @app.post("/api/v1/matching/decisions", dependencies=need(auth.STEWARD), tags=["systems"])
    def matching_decide(s: Svc, c: Cfg, who: Who, body: Annotated[dict, Body()]) -> dict:
        """Decide a pair: ``{"type": "systems", "a": "...", "b": "...", "verdict": "same" | "different",
        "keep": "<a or b>"}``. ``same`` keeps one ID and rewrites every source that holds or names the
        other through a changeset of its own; the other ID becomes an alias, so later loads match it
        at once. Attestations of the old ID's facts do not carry over (``attestationsNotCarried``).
        ``different`` stops the pair from being listed or matched."""
        try:
            return matching.decide(
                s.store, body, by=who.subject or "unknown", base=c.instance_base, ontology_dir=c.ontology_dir
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except changesets.Conflict as exc:
            raise HTTPException(status_code=409, detail={"message": str(exc), "report": exc.report}) from exc

    @app.get("/api/v1/findings", dependencies=need(auth.READ), tags=["governance"])
    def findings_list(
        s: Svc,
        c: Cfg,
        kind: str | None = None,
        severity: str | None = None,
        ownerRole: str | None = None,
        source: str | None = None,
    ) -> dict:
        """What needs someone's attention, each routed to its owner role and the people in it:
        access without employment, employed without access, out of sync, references to ended
        entities, domains with no deciding source, and what connectors report."""
        try:
            return findings.findings(
                s.store, c.instance_base, kind=kind, severity=severity, owner_role=ownerRole, source=source
            )
        except ValueError as e:
            raise HTTPException(422, str(e)) from e

    @app.put(
        "/api/v1/findings/reported/{source}",
        dependencies=need(auth.STEWARD_OR_CONNECTOR),
        tags=["governance"],
    )
    def findings_report(s: Svc, source: str, body: Annotated[list, Body()]) -> dict:
        """Replace the findings a connector reports for its source (each run states all it found),
        for example purchase orders approved by their own buyer."""
        try:
            n = findings.set_reported(s.store, source, body)
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        return {"source": source, "findings": n}

    @app.get("/api/v1/conflicts", dependencies=need(auth.STEWARD), tags=["governance"])
    def conflicts(s: Svc, type: str | None = None) -> list[dict]:
        """Fields where sources state different values, with the value that wins."""
        return prov.conflicts(s.store, type)

    @app.get("/api/v1/attestations", dependencies=need(auth.STEWARD), tags=["governance"])
    def review_queue(
        s: Svc,
        status: str = "unconfirmed",
        type: str | None = None,
        ownerRole: str | None = None,
        limit: int = 100,
    ) -> list[dict]:
        """Review queue: entities with fields in a status (unconfirmed, attested, disputed, expired)."""
        return prov.review_queue(s.store, status=status, type_=type, owner_role=ownerRole, limit=limit)

    @app.post("/api/v1/effective/rebuild", dependencies=need(auth.ADMIN), tags=["governance"])
    def effective_rebuild(s: Svc, c: Cfg) -> dict:
        """Recompute the effective model (e.g. after valid-until dates pass)."""
        return prov.rebuild(s.store, c.instance_base)

    @app.post("/api/v1/catalog/data-products", dependencies=need(auth.STEWARD), tags=["catalog"])
    def catalog_publish_data_products(s: Svc, c: Cfg, body: CatalogPublishIn | None = None) -> dict:
        """Write each data product's organizational context (owner and steward roles, capabilities,
        KPIs, consuming agents, lineage, systems, data elements, sensitivity, policies) onto its
        catalog entry, as veromesh.* custom properties. Roles only, never people."""
        try:
            return catalog.publish_data_products(
                s.store, c.instance_base, s.datahub, body.ids if body else None
            )
        except LookupError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e

    @app.post("/api/v1/catalog/columns", dependencies=need(auth.STEWARD), tags=["catalog"])
    def catalog_publish_columns(s: Svc, c: Cfg, body: CatalogPublishIn | None = None) -> dict:
        """Write each column binding onto its DataHub column, so the catalog shows the business
        data element a column holds. `{"ids": [...]}` limits it to those data elements."""
        try:
            return catalog.publish_column_bindings(
                s.store, c.instance_base, s.datahub, body.ids if body else None
            )
        except LookupError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e

    @app.put(
        "/api/v1/catalog/columns/reported/{source}",
        dependencies=need(auth.STEWARD_OR_CONNECTOR),
        tags=["catalog"],
    )
    def catalog_columns_report(s: Svc, source: str, body: ColumnsReportIn) -> dict:
        """A catalog connector's columns and the tags on them (DataHub URNs), replacing what that
        source reported before. They are matched against data elements' catalog terms as
        binding suggestions; nothing is bound until a steward accepts."""
        try:
            return suggest.report_columns(s.store, source, [c.model_dump() for c in body.columns])
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    @app.get("/api/v1/catalog/columns/reported", dependencies=need(auth.STEWARD), tags=["catalog"])
    def catalog_columns_reported(s: Svc, source: str | None = None) -> list[dict]:
        """The columns catalog connectors reported, with their tags."""
        return [c for c in suggest.reported_columns(s.store) if source in (None, c["source"])]

    @app.get("/api/v1/data-elements/suggestions", dependencies=need(auth.STEWARD), tags=["governance"])
    def data_element_suggestions(s: Svc, c: Cfg) -> dict:
        """Columns the catalog marks with a data element's catalog terms (glossary terms or tags, often
        set by a classifier) that are not yet bound to it, for a steward to accept or reject."""
        return suggest.suggestions(s.store, c.instance_base, s.datahub)

    @app.post(
        "/api/v1/data-elements/suggestions/accept", dependencies=need(auth.STEWARD), tags=["governance"]
    )
    def data_element_suggestions_accept(s: Svc, c: Cfg, body: SuggestionsIn) -> dict:
        """Bind the given columns to their data elements (source `catalog-suggestions`)."""
        try:
            return suggest.accept(s.store, c.instance_base, c.ontology_dir, body.items)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    @app.post(
        "/api/v1/data-elements/suggestions/reject", dependencies=need(auth.STEWARD), tags=["governance"]
    )
    def data_element_suggestions_reject(s: Svc, c: Cfg, who: Who, body: SuggestionsIn) -> dict:
        """Record that the given columns do not hold those data elements; they are not suggested again."""
        try:
            return suggest.reject(s.store, body.items, by=who.name or who.subject, note=body.note)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    @app.get("/api/v1/data-elements/coverage", dependencies=need(auth.READ), tags=["governance"])
    def data_element_coverage(
        s: Svc, c: Cfg, dataProduct: str | None = None, criticalOnly: bool = False
    ) -> dict:
        """The data element inventory: for each element, whether it is defined, owned (owner and
        steward roles), sourced, classified, bound to catalog columns and attested; totals for all
        elements and for critical ones. `dataProduct` limits it to one product's elements."""
        try:
            return coverage.inventory(
                s.store, c.instance_base, data_product=dataProduct, critical_only=criticalOnly
            )
        except LookupError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e

    @app.get("/api/v1/authorities/{rid}/confirmation", dependencies=need(auth.READ), tags=["governance"])
    def authority_confirmation(s: Svc, rid: str) -> dict:
        """Whether an agent may rely on this authority: every fact behind it attested and current."""
        return prov.authority_basis(s.store, rid)

    @app.get("/api/v1/{type_}/{rid}/provenance", dependencies=need(auth.STEWARD), tags=["governance"])
    def entity_provenance(s: Svc, type_: str, rid: str) -> dict:
        """Why we believe this: per field, the winning source, its times and status, and every other claim."""
        return prov.explain(s.store, type_, rid)

    def attester_for(
        s: VeromeshService, c: Settings, who: auth.Caller, given: str | None
    ) -> tuple[str, bool]:
        """Who is attesting: the signed-in person, found in the model; with sign-in off, the request's attester."""
        if c.auth_disabled:
            if not given:
                raise HTTPException(status_code=422, detail="Give the attester's person ID (sign-in is off).")
            return given, False
        if who.kind != "user":
            raise HTTPException(
                status_code=403, detail="Attestations and corrections are made by people, not services."
            )
        value = auth.person_claim(who, c)
        if not value:
            raise HTTPException(
                status_code=403,
                detail=f"Your sign-in carries none of the claims that identify a person ({c.oidc_person_claims}).",
            )
        pid = prov.person_matching(s.store, c.person_match_field, value)
        if pid is None:
            raise HTTPException(
                status_code=403,
                detail=f"Your sign-in ({value}) does not match exactly one person in the model by {c.person_match_field}.",
            )
        if given and given != pid:
            raise HTTPException(
                status_code=403, detail=f"You are signed in as {pid}; you cannot attest as {given}."
            )
        return pid, True

    def agent_for(s: VeromeshService, c: Settings, who: auth.Caller) -> tuple[str | None, str | None]:
        """(the Agent entity the caller is, None) or (None, why not).

        Two ways an agent signs in: as itself (an app-only token, client credentials), or as
        the person it acts for, through the agent's own app registration (a delegated token
        whose azp is the agent's client ID, e.g. a Copilot Studio agent with user sign-in).
        Delegated, the signed-in person must be the agent's principal."""
        if not who.client_id:
            if who.kind == "user":
                return None, "Signed in as a person, not through an agent."
            return None, "The token carries no client ID (azp, appid or client_id)."
        hits = prov.matching(s.store, "agents", "signInClientId", who.client_id)
        if not hits:
            if who.kind == "user":
                return None, "Signed in as a person, not through a registered agent."
            return (
                None,
                f"No agent in the model signs in with client ID {who.client_id}; register it on the agent.",
            )
        if len(hits) > 1:
            return None, f"Several agents sign in with client ID {who.client_id}: {', '.join(hits)}."
        agent = hits[0]
        if who.kind == "user":
            principal = (changesets.get_entity(s.store, "agents", agent, c.instance_base) or {}).get(
                "actsFor"
            )
            value = auth.person_claim(who, c)
            person = prov.person_matching(s.store, c.person_match_field, value) if value else None
            if person is None or person != principal:
                return None, (
                    f"Agent {agent} acts for {principal}; you are signed in as "
                    f"{person or 'nobody in the model'}, so you cannot use it."
                )
        return agent, None

    @app.get("/api/v1/me", dependencies=need(auth.READ), tags=["sign-in"])
    def me(s: Svc, c: Cfg, who: Who) -> dict:
        """Who the caller is: their VeroMesh roles and, in the model, the person they are or the agent
        they are and the one person it acts for, with the authorities the agent holds. Answers are
        need-to-know: an agent sees its principal's roles, not their personal details."""
        out: dict = {"subject": who.subject, "kind": who.kind, "name": who.name, "roles": sorted(who.roles)}
        if c.auth_disabled:
            out["signInDisabled"] = True
            return out

        def entity(type_: str, rid: str) -> dict:
            return auth.need_to_know(
                who, type_, changesets.get_entity(s.store, type_, rid, c.instance_base), c
            )

        if who.kind == "user":
            value = auth.person_claim(who, c)
            pid = prov.person_matching(s.store, c.person_match_field, value) if value else None
            # Your own record, in full: need to know does not hide you from yourself.
            out["person"] = changesets.get_entity(s.store, "people", pid, c.instance_base) if pid else None
            if pid is None:
                out["problem"] = (
                    f"Your sign-in ({value}) does not match exactly one person in the model by {c.person_match_field}."
                    if value
                    else f"Your sign-in carries none of the claims that identify a person ({c.oidc_person_claims})."
                )
                return out
            if not who.client_id or not prov.matching(s.store, "agents", "signInClientId", who.client_id):
                return out  # a person, not through an agent
        aid, why = agent_for(s, c, who)
        out["agent"] = entity("agents", aid) if aid else None
        if aid is None:
            out["problem"] = why
            return out
        principal = out["agent"].get("actsFor")
        out["actsFor"] = entity("people", principal) if principal else None
        out["authorities"] = [
            a
            for a in changesets.list_entities(s.store, "authorities", c.instance_base)
            if a.get("holder") == aid
        ]
        return out

    # ------------------------------------------------------------------ decision log

    @app.get("/api/v1/decisions", dependencies=need(auth.STEWARD), tags=["decisions"])
    def decisions_list(
        dl: Log,
        agent: str | None = None,
        principal: str | None = None,
        action: str | None = None,
        kind: str | None = None,
        refersTo: str | None = None,
        afterSeq: int = 0,
        limit: Annotated[int, Query(ge=1, le=1000)] = 100,
    ) -> list[dict]:
        """Decision log entries in the order they were recorded: decisions (allow, consult, refuse),
        the overrides and outcomes that refer to them, and attestations. Page with afterSeq."""
        return dl.find(
            agent=agent,
            principal=principal,
            action=action,
            kind=kind,
            refers_to=refersTo,
            after_seq=afterSeq,
            limit=limit,
        )

    @app.post("/api/v1/decisions/check", dependencies=need(auth.READ), status_code=201, tags=["decisions"])
    def decisions_check(s: Svc, c: Cfg, dl: Log, who: Who, body: CheckIn) -> dict:
        """Before a consequential action: may this agent take it, for its principal, now?
        Answers allow, consult (with the owners to consult first) or refuse, with reasons, and
        appends the decision to the log. Ask as the agent (its own sign-in); the answer says
        whom to inform, whom to consult (above the agent's limit: the next authority up), and
        whom to escalate to when no authority covers the amount. Consulted owners are told by
        email or Teams (the notice settings)."""
        out = check_decision(s, c, dl, who, body)
        if out.get("outcome") == "consult":
            tell_owners(c)
        return out

    def tell_owners(c: Settings) -> None:
        if c.notify_job:
            notifier_of(app).kick()  # the consulted owners hear now; the hourly run retries

    def check_decision(s: Svc, c: Cfg, dl: Log, who: Who, body: CheckIn) -> dict:
        """The decision check itself, as the signed-in agent (the route, MCP and the gateway)."""
        trusted = c.auth_disabled or "admin" in who.roles
        if c.auth_disabled or (who.kind != "app" and "admin" in who.roles):
            if not body.agent:
                raise HTTPException(
                    status_code=422, detail="Give the agent ID (only an agent's own sign-in implies it)."
                )
            agent, subject = body.agent, who.subject
        else:
            if who.kind == "app" and "agent" not in who.roles:
                raise HTTPException(
                    status_code=403, detail="Decision checks are asked by agents (the agent role)."
                )
            agent, why = agent_for(s, c, who)
            if agent is None and who.kind == "user":
                why = f"Decision checks are asked by agents. {why}"
            if agent is None:
                raise HTTPException(status_code=403, detail=why)
            if body.agent and body.agent != agent:
                raise HTTPException(
                    status_code=403, detail=f"You are signed in as agent {agent}, not {body.agent}."
                )
            subject = who.client_id or who.subject
        on = None
        if body.onDate:
            if not trusted:
                raise HTTPException(
                    status_code=403, detail="Agents are checked as of today; onDate is for administrators."
                )
            on = date.fromisoformat(body.onDate)
        return decide.check(
            s.store,
            c.instance_base,
            dl,
            agent=agent,
            action=body.action,
            subject=subject,
            amount=body.amount,
            currency=body.currency,
            about=body.about,
            value=body.value,
            on=on,
            note=body.note,
            require_attested=c.decision_requires_attested,
            require_use_case=c.decision_requires_use_case,
            unmapped_impact=c.decision_unmapped_impact,
        )

    def use(request: Request) -> usage.Usage:
        return usage_of(request.app)

    Use = Annotated[usage.Usage, Depends(use)]

    @app.get("/api/v1/licence/status", dependencies=need(auth.READ), tags=["licence"])
    def licence_status(u: Use) -> dict:
        """Where the install stands (unlicensed, licensed, warning, grace, read-only) and the
        message to show: for the banner on every screen."""
        st = u.licensing.status()
        return {k: v for k, v in st.items() if k != "licence"}

    @app.get("/api/v1/licence", dependencies=need(auth.ADMIN), tags=["licence"])
    def licence_overview(u: Use) -> dict:
        """The install's ID and usage key (for ordering a licence), the licence in force and its
        stage, and every licence held with why any is not used. Administrators only."""
        return u.licensing.overview()

    @app.put("/api/v1/licence", dependencies=need(auth.ADMIN), tags=["licence"])
    def licence_load(u: Use, body: Annotated[dict, Body()]) -> dict:
        """Load a licence (the signed document VeroMesh issued). It is checked against the keys
        built into this release and this install's ID and usage key, and kept."""
        return u.licensing.load(body)

    @app.get("/api/v1/usage", dependencies=need(auth.ADMIN), tags=["usage"])
    def usage_overview(u: Use) -> dict:
        """The install, its tier, the usage settings, this month so far (not signed) and every
        report made, with how its sending went. Administrators only."""
        return u.overview()

    @app.get("/api/v1/usage/reports", dependencies=need(auth.ADMIN), tags=["usage"])
    def usage_reports(u: Use) -> list[dict]:
        """Every monthly report made (month, when, hash), oldest first."""
        return u.store.reports()

    @app.get("/api/v1/usage/reports/{month}", dependencies=need(auth.ADMIN), tags=["usage"])
    def usage_report(u: Use, month: str, download: bool = False):
        """A month's signed report, as stored (``download=true``: as a file)."""
        doc = u.store.report(month)
        if doc is None:
            raise HTTPException(status_code=404, detail=f"There is no usage report for {month}.")
        headers = {}
        if download:
            name = f"veromesh-usage-{doc['report']['install']['id']}-{month}.json"
            headers["Content-Disposition"] = f'attachment; filename="{name}"'
        return JSONResponse(content=doc, headers=headers)

    @app.post("/api/v1/usage/reports/{month}/send", dependencies=need(auth.ADMIN), tags=["usage"])
    def usage_send(u: Use, month: str) -> dict:
        """Send a month's report now through the mail adapter, and record how it went."""
        try:
            return u.send(month)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/v1/usage/settings", dependencies=need(auth.ADMIN), tags=["usage"])
    def usage_settings(u: Use) -> dict:
        """The report's time zone (the month boundary) and the mail adapter. Secrets are
        never shown; ``secrets`` says which are set (they come from the environment)."""
        return u.get_settings()

    @app.put("/api/v1/usage/settings", dependencies=need(auth.ADMIN), tags=["usage"])
    def usage_put_settings(u: Use, body: Annotated[dict, Body()]) -> dict:
        """Change ``customerName`` (on the reports), ``timeZone`` (the install's, an IANA name; also
        on Administration > Governance) and ``mail`` (adapter off, smtp, sendmail or m365; ``to``,
        ``from`` and the adapter's own settings). Only what is given changes."""
        out = u.put_settings(body)
        if "timeZone" in body:
            policy_of(app).current(fresh=True)  # the install's calendar follows at once
        return out

    @app.post("/api/v1/usage/settings/test", dependencies=need(auth.ADMIN), tags=["usage"])
    def usage_test_mail(u: Use) -> dict:
        """Send a test message through the mail adapter."""
        return u.send_test()

    @app.post("/api/v1/usage/run", dependencies=need(auth.ADMIN), tags=["usage"])
    def usage_run(u: Use) -> dict:
        """Count now, make the reports that are due and send what waits (the hourly job, now)."""
        return u.run()

    @app.get("/api/v1/decisions/verify", dependencies=need(auth.STEWARD), tags=["decisions"])
    def decisions_verify(dl: Log) -> dict:
        """Walk the whole hash chain: ok, or the first entry that was changed, removed or inserted."""
        return dl.verify().as_dict()

    @app.get("/api/v1/attestations/verify", dependencies=need(auth.STEWARD), tags=["governance"])
    def attestations_verify(s: Svc, dl: Log) -> dict:
        """Check the attestations the model relies on against the decision log's hash chain:
        ok, or the attestations altered, written around the service (unrecorded), or removed
        from the model (missing)."""
        return prov.verify_attestations(s.store, dl)

    @app.get("/api/v1/decisions/inbox", dependencies=need(auth.READ), tags=["decisions"])
    def decisions_inbox(
        s: Svc, c: Cfg, dl: Log, who: Who, person: str | None = None, days: int = 7
    ) -> list[dict]:
        """What waits for the signed-in person (with sign-in off, the one named): consultations to answer,
        escalations above their agent's limit, allowed actions they may stop. The steward screen's list."""
        pid, roles = person_for(s, c, who, person)
        return followup.inbox(dl, person=pid, roles=roles, days=max(1, min(days, 90)))

    @app.get("/api/v1/decisions/measures", dependencies=need(auth.STEWARD), tags=["decisions"])
    def decisions_measures(
        dl: Log, since: str | None = None, until: str | None = None, agent: str | None = None
    ) -> dict:
        """Override rate, consultation precision and delegation extended, from the decision log
        (dates YYYY-MM-DD in the install's time zone, VEROMESH_TIME_ZONE; working definitions in followup.py)."""
        return followup.measures(dl, since=since, until=until, agent=agent)

    def the_decision(dl: decisions.DecisionLog, entry_id: str) -> dict:
        d = dl.get(entry_id)
        if d is None or d["kind"] != "decision":
            raise HTTPException(status_code=404, detail=f"No decision {entry_id} in the log.")
        return d

    def person_for(
        s: VeromeshService, c: Settings, who: auth.Caller, given: str | None
    ) -> tuple[str, list[str]]:
        """The signed-in person (or, with sign-in off, the one named) and the roles they fill."""
        pid, _ = attester_for(s, c, who, given)
        p = changesets.get_entity(s.store, "people", pid, c.instance_base) or {}
        roles = p.get("rolesFilled", [])
        roles = [roles] if isinstance(roles, str) else list(roles)
        return pid, [*roles, f"person:{pid}"]  # an approval chain may name them as a person

    def may_view(s: VeromeshService, c: Settings, who: auth.Caller, d: dict) -> None:
        """Stewards, the decision's agent, its principal and the people consulted or informed."""
        if c.auth_disabled or who.has(*auth.STEWARD):
            return
        if who.kind == "app" or who.client_id:
            agent, _ = agent_for(s, c, who)
            if agent and agent == d.get("agent"):
                return
        if who.kind == "user":
            value = auth.person_claim(who, c)
            pid = prov.person_matching(s.store, c.person_match_field, value) if value else None
            if pid:
                roles = (changesets.get_entity(s.store, "people", pid, c.instance_base) or {}).get(
                    "rolesFilled", []
                )
                roles = [*([roles] if isinstance(roles, str) else roles), f"person:{pid}"]
                involved = {x["role"] for x in d.get("consult", [])} | {
                    x["role"] for x in (d.get("basis") or {}).get("inform", [])
                }
                if pid == d.get("principal") or involved & set(roles):
                    return
        raise HTTPException(
            status_code=403,
            detail="Only the agent, its principal, the owners involved and stewards see this decision.",
        )

    @app.get("/api/v1/decisions/{entry_id}/status", dependencies=need(auth.READ), tags=["decisions"])
    def decisions_status(s: Svc, c: Cfg, dl: Log, who: Who, entry_id: str) -> dict:
        """Where a decision stands: allowed, pending (waiting for consulted owners), approved, rejected or
        refused; may the agent act; who answered; what the agent did."""
        d = the_decision(dl, entry_id)
        may_view(s, c, who, d)
        return followup.status_of(d, followup.followups(dl, d["id"]))

    @app.post(
        "/api/v1/decisions/{entry_id}/overrides",
        dependencies=need(auth.READ),
        status_code=201,
        tags=["decisions"],
    )
    def decisions_override(s: Svc, c: Cfg, dl: Log, who: Who, entry_id: str, body: OverrideIn) -> dict:
        """A person answers or overrules a decision, as themselves: a consulted owner approves or rejects;
        the principal approves an action above the agent's authority; the principal or an informed
        owner stops an allowed one. Appended to the log."""
        d = the_decision(dl, entry_id)
        if who.kind == "app" and not c.auth_disabled:
            raise HTTPException(
                status_code=403, detail="Answers and overrides are made by people, not services."
            )
        pid, roles = person_for(s, c, who, body.person)
        out = followup.override(
            dl,
            d,
            person=pid,
            person_roles=roles,
            is_admin=c.auth_disabled or "admin" in who.roles,
            verdict=body.verdict,
            subject=who.subject,
            role=body.role,
            note=body.note,
        )
        if out["status"]["mayAct"]:
            try:  # a tool call the gateway held for this decision goes through now
                if gateway_of(app).release(d["id"]):
                    out["status"] = followup.status_of(d, followup.followups(dl, d["id"]))
            except Exception:  # noqa: BLE001 — the sweep sends it later; the answer stands
                log.exception("gateway: the held call for %s was not sent", d["id"])
        return out

    @app.post(
        "/api/v1/decisions/{entry_id}/outcome",
        dependencies=need(auth.READ),
        status_code=201,
        tags=["decisions"],
    )
    def decisions_outcome(s: Svc, c: Cfg, dl: Log, who: Who, entry_id: str, body: OutcomeIn) -> dict:
        """The agent reports what it did (done or not_done), once the decision stands as allowed or approved."""
        d = the_decision(dl, entry_id)
        if changes.is_change(d) and not (c.auth_disabled or who.has(*auth.STEWARD)):
            # A proposed change: its proposer (or a steward) says whether it was made.
            pid, _ = person_for(s, c, who, None)
            if pid != d.get("principal"):
                raise HTTPException(
                    status_code=403, detail="Only who proposed the change, or a steward, reports it."
                )
        elif not (c.auth_disabled or "admin" in who.roles):
            agent, why = agent_for(s, c, who)
            if agent != d.get("agent"):
                raise HTTPException(
                    status_code=403, detail=why or f"Only {d.get('agent')} reports this outcome."
                )
        return followup.report_outcome(
            dl, d, outcome=body.outcome, subject=who.client_id or who.subject, note=body.note
        )

    # ---------------------------------------------------------------- inferred relationships

    @app.get("/api/v1/data-elements/{rid}/systems", dependencies=need(auth.READ), tags=["model"])
    def element_systems(s: Svc, rid: str) -> list[dict]:
        """The systems that create, manage, consume or transform a data element, as their owners
        state it, and, marked inferred, those whose catalog datasets hold a column bound to it
        (issue #146, systemdata.py)."""
        resolved, _ = prov._current(s.store)
        if ("data-elements", rid) not in resolved:
            raise HTTPException(404, f"No data element '{rid}'.")
        return systemdata.for_element(resolved, rid)

    @app.get("/api/v1/systems/{rid}/data-elements", dependencies=need(auth.READ), tags=["model"])
    def system_elements(s: Svc, rid: str) -> list[dict]:
        """The data elements a system creates, manages, consumes or transforms, and, marked
        inferred, those the catalog shows it holding."""
        resolved, _ = prov._current(s.store)
        if ("systems", rid) not in resolved:
            raise HTTPException(404, f"No system '{rid}'.")
        return systemdata.for_system(resolved, rid)

    @app.get("/api/v1/inferred/kpi-triangle", dependencies=need(auth.READ), tags=["model"])
    def kpi_triangle(s: Svc, c: Cfg, who: Who) -> list[dict]:
        """Each KPI with the department that tracks it and the capabilities it measures, each
        stated or inferred (with how it was reached) or missing (issue #143, inferred.py).
        Departments are withheld from callers not allowed people's departments."""
        resolved, _ = prov._current(s.store)
        rows = inferred.kpi_triangle(resolved)
        if "department" in hidden_for(c, who)("people"):
            for r in rows:
                r["department"] = None
        return rows

    @app.get("/api/v1/inferred/{type_}/{rid}", dependencies=need(auth.READ), tags=["model"])
    def inferred_of(s: Svc, c: Cfg, who: Who, type_: str, rid: str) -> list[dict]:
        """An entity's inferred relationships, for its panel: each with how it was reached.
        Never written to the model; never attested. A department is withheld from callers not
        allowed people's departments (need to know)."""
        resolved, _ = prov._current(s.store)
        if (type_, rid) not in resolved:
            raise HTTPException(404, f"No {type_} '{rid}'.")
        out = inferred.for_entity(resolved, type_, rid)
        if "department" in hidden_for(c, who)("people"):
            out = [x for x in out if x["relation"] != "Department"]
        return out

    # ---------------------------------------------------------------- change routing

    def _change_input(s, c, who, body: ChangeIn) -> tuple[list[str] | None, str | None, list[str]]:
        elements = _changing_elements(s, ",".join(body.elements or []), ",".join(body.contractFields or []))
        proposer, roles = None, []
        if who.kind == "user" or c.auth_disabled:
            try:
                proposer, roles = person_for(s, c, who, body.person)
            except HTTPException:
                if not c.auth_disabled:
                    raise
        return elements, proposer, [r for r in roles if not r.startswith("person:")]

    def _plan_change(s, c, who, body: ChangeIn) -> tuple[dict, str | None]:
        elements, proposer, roles = _change_input(s, c, who, body)
        try:
            planned = changes.plan(
                s.store,
                c.instance_base,
                body.dataProduct,
                summary=body.summary,
                breaking=body.breaking,
                elements=elements,
                proposer_roles=roles,
                settings=changes.rules(usage_of(app).store.setting(changes.SETTING)),
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return planned, proposer

    @app.post("/api/v1/changes/preview", dependencies=need(auth.READ), tags=["changes"])
    def changes_preview(s: Svc, c: Cfg, who: Who, body: ChangeIn) -> dict:
        """What a proposed change to a data product would reach (each effect certain or likely,
        with why) and whom it would consult or inform under the routing rules. Writes nothing."""
        planned, proposer = _plan_change(s, c, who, body)
        return {**planned, "proposer": proposer}

    @app.post("/api/v1/changes", dependencies=need(auth.READ), status_code=201, tags=["changes"])
    def changes_propose(s: Svc, c: Cfg, dl: Log, who: Who, body: ChangeIn) -> dict:
        """Propose a change to a data product: it is traced to everything it reaches and routed
        (changes.py): a breaking change waits for the owners certain to be affected to approve
        (by email or a Teams card, or on the steward screen); the rest are informed. On the
        decision log; answer with ``POST /api/v1/decisions/{id}/overrides``, report what was done
        with ``/outcome``."""
        planned, proposer = _plan_change(s, c, who, body)
        d = dl.append(
            changes.entry(
                planned,
                summary=body.summary,
                breaking=body.breaking,
                subject=who.client_id or who.subject,
                proposer=proposer,
                contract_fields=body.contractFields,
            )
        )
        return {"change": d, "status": followup.status_of(d, []), "inform": planned["inform"]}

    @app.get("/api/v1/changes", dependencies=need(auth.READ), tags=["changes"])
    def changes_list(
        s: Svc, c: Cfg, dl: Log, who: Who, dataProduct: str | None = None, limit: int = 50
    ) -> list[dict]:
        """Proposed changes, newest first, with where each stands: those you may see (stewards
        see all; others those they proposed or are consulted or informed about)."""
        out = []
        for d in reversed(dl.find(kind="decision", limit=5000)):
            if not changes.is_change(d):
                continue
            ch = d["basis"]["change"]
            if dataProduct and ch.get("dataProduct") != dataProduct:
                continue
            try:
                may_view(s, c, who, d)
            except HTTPException:
                continue
            st = followup.status_of(d, followup.followups(dl, d["id"]))
            out.append(
                {
                    "id": d["id"],
                    "at": d["recordedAt"],
                    "change": ch,
                    "consult": d.get("consult") or [],
                    "proposer": d.get("principal"),
                    "status": st,
                }
            )
            if len(out) >= max(1, min(limit, 500)):
                break
        return out

    @app.get("/api/v1/changes/settings", dependencies=need(auth.ADMIN), tags=["changes"])
    def changes_settings_get() -> dict:
        """The routing rules: consultLikely (consult owners only likely to be affected by a
        breaking change too) and consultNonBreaking (consult on changes that break nothing)."""
        return changes.rules(usage_of(app).store.setting(changes.SETTING))

    @app.put("/api/v1/changes/settings", dependencies=need(auth.ADMIN), tags=["changes"])
    def changes_settings_put(who: Who, dl: Log, body: Annotated[dict, Body()]) -> dict:
        """Change the routing rules; on the decision log."""
        try:
            change = changes.check_rules(body)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        store = usage_of(app).store
        stored = changes.rules({**(store.setting(changes.SETTING) or {}), **change})
        store.put_setting(changes.SETTING, stored)
        dl.append(
            {
                "kind": "configuration",
                "setting": changes.SETTING,
                "value": change,
                "outcome": "changed",
                "subject": who.subject,
            }
        )
        return stored

    @app.get("/api/v1/decisions/{entry_id}", dependencies=need(auth.STEWARD), tags=["decisions"])
    def decisions_get(dl: Log, entry_id: str) -> dict:
        """One entry, with the entries that refer to it (its overrides and outcomes)."""
        e = dl.get(entry_id)
        if e is None:
            raise HTTPException(status_code=404, detail=f"No decision log entry {entry_id}.")
        return {**e, "followedBy": dl.find(refers_to=e["id"], limit=1000)}

    # ------------------------------------------------------------ meetings (gap G9)

    @app.post("/api/v1/meetings", dependencies=need(auth.STEWARD), status_code=201, tags=["governance"])
    def meeting_create(s: Svc, c: Cfg, dl: Log, who: Who, body: MeetingIn) -> dict:
        """A meeting owners already hold, as the evidence for attestations recorded in it. It goes on
        the decision log's hash chain."""
        by, _ = attester_for(s, c, who, body.createdBy)
        try:
            return meetings.create(
                s.store,
                name=body.name,
                held_on=body.heldOn,
                link=body.link,
                chair=body.chair,
                created_by=by,
                log=dl,
            )
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e

    @app.get("/api/v1/meetings", dependencies=need(auth.STEWARD), tags=["governance"])
    def meeting_list(s: Svc) -> list[dict]:
        return meetings.list_meetings(s.store)

    @app.get("/api/v1/meetings/recorded", dependencies=need(auth.READ), tags=["governance"])
    def meeting_recorded_for_me(s: Svc, c: Cfg, who: Who, person: str | None = None) -> list[dict]:
        """Attestations recorded for you in meetings, with where each stands (open: you may still
        object). Stewards may ask for anyone (`person`)."""
        if not (who.has(*auth.STEWARD) and person):
            person, _ = attester_for(s, c, who, person)
        return notifier_of(app).annotate(meetings.recorded(s.store, person=person))

    @app.post("/api/v1/meetings/preread", dependencies=need(auth.STEWARD), tags=["governance"])
    def meeting_preread(s: Svc, c: Cfg, body: PrereadIn) -> dict:
        """For each owner expected at a meeting, the facts waiting for them (unconfirmed or expired),
        to read before it and record in it."""
        return meetings.preread(s.store, c.instance_base, body.people)

    @app.get("/api/v1/meetings/{mid}", dependencies=need(auth.STEWARD), tags=["governance"])
    def meeting_get(s: Svc, mid: str) -> dict:
        rows = notifier_of(app).annotate(meetings.recorded(s.store, meeting=mid))
        return {**meetings.get(s.store, mid), "recorded": rows}

    @app.post(
        "/api/v1/meetings/{mid}/attestations",
        dependencies=need(auth.STEWARD),
        status_code=201,
        tags=["governance"],
    )
    def meeting_record(s: Svc, c: Cfg, dl: Log, who: Who, mid: str, body: MeetingRecordIn) -> dict:
        """Record attestations for the owners who gave them in the meeting. Each counts at once; each
        owner may object (dispute) for five business days. All items are checked before any is written."""
        by, _ = attester_for(s, c, who, body.recordedBy)
        try:
            done = meetings.record(
                s.store, c.instance_base, mid, [i.model_dump() for i in body.items], recorded_by=by, log=dl
            )
        except prov.NotYourRole as e:
            raise HTTPException(status_code=403, detail=str(e)) from e
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        if c.notify_job:
            notifier_of(app).kick()  # tell the owners now; the hourly run retries what fails
        return done

    # ------------------------------------------------------------ notices to owners

    @app.post("/api/v1/teams/messages", tags=["governance"], include_in_schema=False)
    async def teams_messages(request: Request):
        """The VeroMesh bot's messaging endpoint, called by Microsoft's Bot Framework with
        its own token (not a VeroMesh sign-in): installs, and Confirm/Object presses."""
        bot = notifier_of(app).channels.get("teams")
        if bot is None:
            raise HTTPException(status_code=404, detail="Teams is not set up on this install.")
        activity = await request.json()
        try:
            status, body = await run_in_threadpool(bot.handle, request.headers.get("authorization"), activity)
        except teams.NotFromBotFramework as e:
            raise HTTPException(status_code=401, detail=str(e)) from e
        return (
            JSONResponse(body, status_code=status)
            if body is not None
            else JSONResponse({}, status_code=status)
        )

    @app.get("/api/v1/notify/settings", dependencies=need(auth.ADMIN), tags=["governance"])
    def notify_settings_get() -> dict:
        """How owners are told of attestations recorded for them: channels in order, what a
        notice shows (values, personal details hidden, or names only), the reminder day."""
        return notifier_of(app).settings()

    @app.put("/api/v1/notify/settings", dependencies=need(auth.ADMIN), tags=["governance"])
    def notify_settings_put(who: Who, body: Annotated[dict, Body()]) -> dict:
        try:
            return notifier_of(app).put_settings(body, by=who.subject)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e

    @app.get("/api/v1/gateway/settings", dependencies=need(auth.ADMIN), tags=["gateway"])
    def gateway_settings_get() -> dict:
        """The MCP gateway's upstream servers: for each, its URL, the header and the environment
        variable holding its secret, which tools take which VeroMesh action (and which
        arguments carry the amount, currency, person or note), and which tools only read."""
        return gateway_of(app).settings()

    @app.put("/api/v1/gateway/settings", dependencies=need(auth.ADMIN), tags=["gateway"])
    def gateway_settings_put(who: Who, body: Annotated[dict, Body()]) -> dict:
        try:
            return gateway_of(app).put_settings(body, by=who.subject)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e

    @app.get("/api/v1/gateway/targets/{name}/tools", dependencies=need(auth.ADMIN), tags=["gateway"])
    async def gateway_target_tools(name: str) -> dict:
        """The tools one target's server offers, with their arguments and how the gateway offers
        each (checked, read-only, or not offered); for the Administration page."""
        try:
            return await gateway_of(app).target_tools(name)
        except LookupError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e

    @app.post("/api/v1/gateway/run", dependencies=need(auth.ADMIN), tags=["gateway"])
    def gateway_run() -> dict:
        """Send every held call whose owners have approved (otherwise done after each answer
        and every minute)."""
        return gateway_of(app).run()

    @app.post("/api/v1/notify/run", dependencies=need(auth.ADMIN), tags=["governance"])
    def notify_run() -> dict:
        """Send every notice due now (otherwise sent after each recording and every hour)."""
        return notifier_of(app).run()

    @app.post(
        "/api/v1/{type_}/{rid}/attestations",
        dependencies=need(auth.READ),
        status_code=201,
        tags=["governance"],
    )
    def entity_attest(s: Svc, c: Cfg, dl: Log, who: Who, type_: str, rid: str, body: AttestationIn) -> dict:
        """Confirm or dispute fields (default: all) of what VeroMesh believes, or of one source's values.
        The attester is the signed-in person, who must fill the role they act in. Stewards may attest
        anything; anyone else, only entities whose owner or steward role they act in."""
        attester, signed_in = attester_for(s, c, who, body.attester)
        owner_only = not who.has(*auth.STEWARD)
        return prov.attest(
            s.store,
            c.instance_base,
            type_,
            rid,
            verdict=body.verdict,
            attester=attester,
            role=body.role,
            fields=body.fields,
            source=body.source,
            note=body.note,
            signed_in=signed_in,
            owner_only=owner_only,
            log=dl,
        )

    @app.post(
        "/api/v1/{type_}/{rid}/corrections",
        dependencies=need(auth.STEWARD),
        status_code=201,
        tags=["governance"],
    )
    def entity_correct(s: Svc, c: Cfg, dl: Log, who: Who, type_: str, rid: str, body: CorrectionIn):
        """Steward correction of fields a steward may correct; recorded as the 'steward' source and attested
        by the signed-in person."""
        attester, signed_in = attester_for(s, c, who, body.attester)
        before = publish.model_version(s.store)
        try:
            out = prov.correct(
                s.store,
                c.instance_base,
                c.ontology_dir,
                type_,
                rid,
                values=body.values,
                attester=attester,
                role=body.role,
                note=body.note,
                signed_in=signed_in,
                log=dl,
            )
        except changesets.Conflict as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc), "report": exc.report})
        return {**out, **published(s, dl, who, before, prov.STEWARD_SOURCE)}

    @app.get("/api/v1/{type_}", dependencies=need(auth.READ), tags=["entities"])
    def entity_list(s: Svc, c: Cfg, who: Who, type_: str, source: str | None = None) -> list[dict]:
        """All entities of a type across the model, or in one source. Personal details only to those who need them."""
        rows = changesets.list_entities(s.store, type_, c.instance_base, source)
        return [auth.need_to_know(who, type_, r, c) for r in rows]

    @app.get("/api/v1/{type_}/{rid}", dependencies=need(auth.READ), tags=["entities"])
    def entity_get(s: Svc, c: Cfg, who: Who, type_: str, rid: str, asOf: str | None = None) -> dict:
        """The entity as VeroMesh believes it now, or as of a date (YYYY-MM-DD) or time. Personal details only to those who need them."""
        return auth.need_to_know(
            who, type_, changesets.get_entity(s.store, type_, rid, c.instance_base, as_of=asOf), c
        )

    @app.post("/api/v1/{type_}", dependencies=need(auth.CONNECTOR), tags=["entities"])
    def entity_create(
        s: Svc, c: Cfg, dl: Log, who: Who, type_: str, source: str, entity: Annotated[dict, Body()]
    ):
        """Create one entity in a source (validated against the whole model, then committed)."""
        entities.check_type(type_)
        rid = entities.entity_id(type_, entity)
        if rid and any(
            e["id"] == rid for e in changesets.list_entities(s.store, type_, c.instance_base, source)
        ):
            raise changesets.Conflict(
                f"{type_} '{rid}' already exists in source '{source}'; use PUT to replace it."
            )
        return _single(s, c, source, [{"type": type_, "op": "upsert", "entity": entity}], 201, dl, who)

    @app.put("/api/v1/{type_}/{rid}", dependencies=need(auth.CONNECTOR), tags=["entities"])
    def entity_put(
        s: Svc, c: Cfg, dl: Log, who: Who, type_: str, rid: str, source: str, entity: Annotated[dict, Body()]
    ):
        """Create or replace one entity in a source."""
        items = [{"type": type_, "op": "upsert", "entity": {**entity, "id": rid}}]
        return _single(s, c, source, items, 200, dl, who)

    @app.delete("/api/v1/{type_}/{rid}", dependencies=need(auth.CONNECTOR), tags=["entities"])
    def entity_delete(s: Svc, c: Cfg, dl: Log, who: Who, type_: str, rid: str, source: str):
        """Delete one entity from a source; refused if something still references it."""
        return _single(s, c, source, [{"type": type_, "op": "delete", "entity": {"id": rid}}], 200, dl, who)

    # ------------------------------------------------------------------ MCP, for agents

    def mcp_read(tool: str, fn):
        """An MCP read tool, logged like a REST read (agent, principal, stated purpose)."""

        def run(st: dict, purpose: str | None = None, **kw):
            c = st["settings"]
            if querylog.wanted(st["caller"], c.query_log):
                args = " ".join(f"{k}={v}" for k, v in kw.items() if v is not None)
                querylog.record(
                    st["log"],
                    st["service"].store,
                    c.instance_base,
                    st["caller"],
                    query=f"mcp:{tool}" + (f" {args}" if args else ""),
                    purpose=purpose,
                )
            return fn(st, **kw)

        return run

    def mcp_entity(st: dict, type_: str, rid: str) -> dict:
        entities.check_type(type_)
        e = changesets.get_entity(st["service"].store, type_, rid, st["settings"].instance_base)
        return auth.need_to_know(st["caller"], type_, e, st["settings"])

    mcp = mcp_server.build(
        {
            "who_am_i": mcp_read("who_am_i", lambda st: me(st["service"], st["settings"], st["caller"])),
            "check_action": lambda st, **kw: decisions_check(
                st["service"], st["settings"], st["log"], st["caller"], CheckIn(**kw)
            ),
            "impact_of_action": mcp_read(
                "impact_of_action",
                lambda st, action: decide.impact_of(
                    st["service"].store, st["settings"].instance_base, action
                ),
            ),
            "who_owns": mcp_read(
                "who_owns",
                lambda st, type_, rid: decide.owners_of(
                    st["service"].store, st["settings"].instance_base, type_, rid
                ),
            ),
            "get_entity": mcp_read("get_entity", mcp_entity),
            "impact_of_data_change": mcp_read(
                "impact_of_data_change",
                lambda st, data_product, elements=None: decide.data_change_impact(
                    st["service"].store,
                    st["settings"].instance_base,
                    data_product,
                    elements=[e.strip() for e in (elements or "").split(",") if e.strip()] or None,
                ),
            ),
            "decision_status": mcp_read(
                "decision_status",
                lambda st, decision_id: decisions_status(
                    st["service"], st["settings"], st["log"], st["caller"], decision_id
                ),
            ),
            "report_outcome": lambda st, decision_id, outcome, note: decisions_outcome(
                st["service"],
                st["settings"],
                st["log"],
                st["caller"],
                decision_id,
                OutcomeIn(outcome=outcome, note=note),
            ),
        }
    )
    mcp.streamable_http_app()  # creates the session manager the lifespan runs
    app.state.mcp = mcp

    class McpEndpoint:
        """/mcp: sign in as for every route (any VeroMesh role), then hand over to the MCP transport."""

        def __init__(self, inner) -> None:
            self.inner = inner

        async def __call__(self, scope, receive, send) -> None:
            request = Request(scope, receive)
            try:
                c = cfg(request)
                who = auth.current_caller(request, await auth.bearer(request), c)
                auth.forbid(who, *auth.READ)
                state = {"service": svc(request), "settings": c, "log": dlog(request, c), "caller": who}
            except HTTPException as exc:
                await JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)(
                    scope, receive, send
                )
                return
            scope.setdefault("state", {})["veromesh"] = state
            await self.inner(scope, receive, send)

    app.router.routes.append(
        Route(
            "/mcp",
            endpoint=McpEndpoint(StreamableHTTPASGIApp(mcp.session_manager)),
            methods=["GET", "POST", "DELETE"],
        )
    )

    # The MCP gateway (gap G3, option C): the agent's tools, each call checked first.
    gw_server = gateway.build_server(lambda: gateway_of(app))
    gw_sessions = StreamableHTTPSessionManager(
        app=gw_server,
        stateless=True,
        json_response=True,
        security_settings=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    app.state.gateway_mcp = gw_sessions

    class GatewayEndpoint:
        """/gateway/mcp: signed in as an agent (or a person through their agent); every call to a
        mapped tool is checked as that agent."""

        async def __call__(self, scope, receive, send) -> None:
            request = Request(scope, receive)
            try:
                c = cfg(request)
                who = auth.current_caller(request, await auth.bearer(request), c)
                auth.forbid(who, *auth.READ)
                s, dl = svc(request), dlog(request, c)
                # With sign-in off (development), or for an administrator testing on an agent's
                # behalf (as with the decision check), the agent is named in a header.
                names_agent = c.auth_disabled or (who.kind != "app" and "admin" in who.roles)
                named = request.headers.get("x-veromesh-agent") if names_agent else None
                if names_agent and not named:
                    raise HTTPException(status_code=422, detail="Name the agent (X-VeroMesh-Agent).")

                def check(body: dict) -> dict:
                    return check_decision(s, c, dl, who, CheckIn(**body, agent=named))

                state = {"check": check, "subject": who.client_id or who.subject}
            except HTTPException as exc:
                await JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)(
                    scope, receive, send
                )
                return
            scope.setdefault("state", {})["veromesh"] = state
            await gw_sessions.handle_request(scope, receive, send)

    app.router.routes.append(
        Route("/gateway/mcp", endpoint=GatewayEndpoint(), methods=["GET", "POST", "DELETE"])
    )
    return app


app = create_app()
