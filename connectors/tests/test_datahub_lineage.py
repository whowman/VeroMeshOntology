"""DataHub dataset lineage rolled up to flows between systems, against a stand-in for
DataHub's OpenAPI v3 (``/openapi/v3/entity/dataset``, scrolled in pages)."""

from __future__ import annotations

import httpx

from veromesh_connectors.cli import main

API = ["--api", "http://testserver"]
LINEAGE = ["datahub-lineage", "import", "--url", "http://datahub", "--page-size", "2"]


def ds(platform, name, instance=None, upstreams=()):
    urn = f"urn:li:dataset:(urn:li:dataPlatform:{platform},{name},PROD)"
    e = {
        "urn": urn,
        "upstreamLineage": {
            "value": {"upstreams": [{"dataset": u, "type": "TRANSFORMED"} for u in upstreams]}
        },
    }
    if instance:
        e["dataPlatformInstance"] = {
            "value": {
                "platform": f"urn:li:dataPlatform:{platform}",
                "instance": f"urn:li:dataPlatformInstance:(urn:li:dataPlatform:{platform},{instance})",
            }
        }
    return e


def urn(platform, name):
    return f"urn:li:dataset:(urn:li:dataPlatform:{platform},{name},PROD)"


INVOICES = urn("oracle", "fusion.ap.invoices")
SANDBOX = urn("oracle", "sandbox.ap.invoices")
BRONZE = urn("databricks", "lake.bronze.ap_invoices")
SILVER = urn("databricks", "lake.silver.invoices")
DATASETS = [
    ds("oracle", "fusion.ap.invoices", instance="fusion_prod"),
    ds("oracle", "sandbox.ap.invoices", instance="sandbox"),  # another instance: no system claims it
    ds("databricks", "lake.bronze.ap_invoices", upstreams=[INVOICES, SANDBOX]),
    ds("databricks", "lake.silver.invoices", upstreams=[BRONZE]),  # same system: no flow
    ds("kafka", "payments.events", upstreams=[SILVER]),  # a platform no system claims
    ds("snowflake", "fin.payments", upstreams=[SILVER, urn("s3", "landing/payments.csv")]),
]


def datahub(datasets=DATASETS):
    calls = []

    def handle(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        assert req.url.path == "/openapi/v3/entity/dataset", req.url
        assert req.headers.get("authorization") == "Bearer dh-token"
        assert set(req.url.params.get_list("aspects")) == {"upstreamLineage", "dataPlatformInstance"}
        size = int(req.url.params["count"])
        start = int(req.url.params.get("scrollId") or 0)
        page = datasets[start : start + size]
        nxt = str(start + size) if start + size < len(datasets) else None
        return httpx.Response(200, json={"entities": page, **({"scrollId": nxt} if nxt else {})})

    return httpx.Client(transport=httpx.MockTransport(handle), base_url="http://datahub"), calls


def systems(http, *rows):
    cs = http.post("/api/v1/changesets", json={"source": "cmdb"}).json()["id"]
    items = [{"type": "systems", "op": "upsert", "entity": r} for r in rows]
    assert http.post(f"/api/v1/changesets/{cs}/items", json={"items": items}).status_code == 200
    assert http.post(f"/api/v1/changesets/{cs}/commit").status_code == 200


ERP = {"id": "ERP", "name": "Oracle Fusion ERP", "catalogPlatforms": ["oracle/fusion_prod"]}
LAKE = {"id": "LAKE", "name": "Lakehouse", "catalogPlatforms": ["databricks"]}
DWH = {
    "id": "DWH",
    "name": "Finance warehouse",
    "catalogPlatforms": ["urn:li:dataPlatform:snowflake"],
    "sendsDataToSystems": ["ERP"],
}


def test_lineage_rolls_up_to_flows_between_systems(http, monkeypatch, capsys):
    systems(http, ERP, LAKE, DWH)
    assert http.put("/api/v1/sources/datahub-lineage", json={"category": "catalog"}).status_code == 200
    monkeypatch.setenv("DATAHUB_TOKEN", "dh-token")
    dh, calls = datahub()
    assert main([*API, *LINEAGE], http=http, source_http=dh) == 0
    assert len(calls) == 3  # six datasets, two per page
    got = {s["id"]: s.get("lineageFlowsToSystems") for s in http.get("/api/v1/systems").json()}
    assert got["ERP"] == ["LAKE"] and got["LAKE"] == ["DWH"] and not got.get("DWH")
    out = capsys.readouterr().out
    assert "6 datasets, 4 placed on systems, 2 flows between systems" in out
    assert "oracle/sandbox (1)" in out and "kafka (1)" in out
    flows = http.get("/api/v1/flows").json()
    observed = {(f["from"], f["to"]): f for f in flows["observed"]}
    assert set(observed) == {("ERP", "LAKE"), ("LAKE", "DWH")}
    assert observed[("ERP", "LAKE")]["via"] == [{"catalog": True, "sources": ["datahub-lineage"]}]
    kinds = {(m["kind"], m["from"], m["to"]) for m in flows["mismatches"]}
    assert kinds == {
        ("undeclared-flow", "ERP", "LAKE"),
        ("undeclared-flow", "LAKE", "DWH"),
        ("declared-flow-not-observed", "DWH", "ERP"),  # every system has catalog platforms: all judged
    }
    assert "the catalog's dataset lineage" in next(
        m["detail"] for m in flows["mismatches"] if m["from"] == "ERP"
    )


def test_a_flow_that_leaves_the_lineage_stops_being_observed(http, monkeypatch):
    systems(http, ERP, LAKE, DWH)
    monkeypatch.setenv("DATAHUB_TOKEN", "dh-token")
    assert main([*API, *LINEAGE], http=http, source_http=datahub()[0]) == 0
    without = [d for d in DATASETS if not d["urn"].startswith(urn("snowflake", "")[:-6])]
    assert main([*API, *LINEAGE], http=http, source_http=datahub(without)[0]) == 0
    flows = http.get("/api/v1/flows").json()
    assert [(f["from"], f["to"]) for f in flows["observed"]] == [("ERP", "LAKE")]


def test_without_catalog_platforms_nothing_is_guessed(http, monkeypatch, capsys):
    systems(http, {"id": "ERP", "name": "Oracle Fusion ERP"})
    monkeypatch.setenv("DATAHUB_TOKEN", "dh-token")
    assert main([*API, *LINEAGE], http=http, source_http=datahub()[0]) == 1
    assert "Catalog platforms" in capsys.readouterr().out


def test_two_systems_claiming_one_platform_place_nothing_on_it(http, monkeypatch, capsys):
    systems(http, ERP, LAKE, {"id": "LAKE2", "name": "Second lakehouse", "catalogPlatforms": ["databricks"]})
    monkeypatch.setenv("DATAHUB_TOKEN", "dh-token")
    main([*API, *LINEAGE], http=http, source_http=datahub()[0])
    out = capsys.readouterr().out
    assert "both claim catalog platform databricks" in out
