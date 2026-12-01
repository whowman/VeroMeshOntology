"""Load test for systems tracing: the lineage roll-up at 100,000+ datasets (Gate 2).

Builds a synthetic catalog (datasets on the systems' catalog platforms, with upstream
lineage mostly inside each system and some between systems), serves it the way DataHub's
OpenAPI v3 does (pages of 500, a scroll ID), and times what the service does with it:

1. load the systems and their instances from a CMDB source, then the same systems from an
   enterprise architecture source under its own IDs (entity matching: each is matched by
   name to the CMDB's);
2. read every dataset from the fake DataHub through the service's own reader
   (``DataHubSdkPort.datasets_with_lineage``);
3. roll the lineage up to system flows, alone (``lineage.rollup``);
4. the whole roll-up run (read, roll up, write the flows as source datahub-lineage), then
   again with nothing changed, then after 1% of the lineage changed;
5. the flows and their mismatches (``GET /api/v1/flows``), the findings, and the matching
   overview, cold;
6. a burst of 10,000 lineage-change reports: one roll-up.

Memory (peak resident set) is reported with each run. With --check, fails when a timing is
over its budget in targets.json (``lineage``).

    python tests/perf/lineage_bench.py --datasets 100000
    python tests/perf/lineage_bench.py --datasets 100000,250000 --org large \\
        --store fuseki:http://localhost:3030/veromesh --clear --check --out lineage.json

--org loads the synthetic organization of that size first (bench.py's sizes; none by
default), so the roll-up's write is checked against a model of realistic size.
"""

from __future__ import annotations

import argparse
import json
import random
import resource
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import orggen  # noqa: E402
from veromesh import changesets, findings, flows, gcsetup, lineage, matching  # noqa: E402
from veromesh import provenance as P  # noqa: E402
from veromesh.datahub import DataHubSdkPort  # noqa: E402
from veromesh.rdf_store import make_store  # noqa: E402

ROOT = HERE.parents[1]
ONTOLOGY = str(ROOT / "ontology")
BASE = "https://example.com/org#"
ORG = {"none": None, "smoke": (2, 100), "small": (10, 200), "medium": (40, 500), "large": (100, 1000)}
PAGE = 500


def rss_mb() -> float:
    """Peak resident set of this process so far, in MB."""
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


def timed(fn):
    t = time.perf_counter()
    out = fn()
    return time.perf_counter() - t, out


# ---------------------------------------------------------------------------- the catalog


def catalog(n: int, n_systems: int, seed: int = 7) -> tuple[list[dict], list[dict], list[dict], dict]:
    """Systems (a third with production and test instances on a shared platform), and n
    datasets with lineage: 90% of upstreams inside the dataset's system, 10% from one of a
    few systems it is fed by; 3% of datasets on a platform no system claims."""
    rnd = random.Random(seed)
    systems, instances, homes = [], [], []
    for k in range(n_systems):
        sid = f"SYS{k:04d}"
        s = {
            "id": sid,
            "name": f"Application {k} {rnd.choice(['Ledger', 'Orders', 'Billing', 'Claims', 'HR'])}",
        }
        if k % 3 == 0:  # on a shared platform, placed by instance
            for env in ("prod", "test"):
                inst = f"{sid.lower()}_{env}"
                instances.append(
                    {
                        "id": f"{sid}-{env}",
                        "name": f"{s['name']} {env}",
                        "instanceOf": sid,
                        "environment": "production" if env == "prod" else "test",
                        "catalogPlatforms": [f"oracle/{inst}"],
                    }
                )
            homes.append((sid, "oracle", f"{sid.lower()}_prod"))
        else:
            s["catalogPlatforms"] = [f"plat{k}"]
            homes.append((sid, f"plat{k}", None))
        systems.append(s)
    feeders = {h[0]: rnd.sample(range(n_systems), k=min(6, n_systems)) for h in homes}
    by_system: dict[int, list[str]] = {}
    datasets = []
    for i in range(n):
        if rnd.random() < 0.03:
            urn, inst, k = f"urn:li:dataset:(urn:li:dataPlatform:kafka,topic.{i},PROD)", None, None
        else:
            k = rnd.randrange(n_systems)
            sid, platform, inst = homes[k]
            urn = f"urn:li:dataset:(urn:li:dataPlatform:{platform},db.t{i},PROD)"
        ups = []
        if k is not None:
            for _ in range(rnd.choice((0, 1, 1, 2, 3))):
                src = k if rnd.random() < 0.9 else rnd.choice(feeders[homes[k][0]])
                pool = by_system.get(src)
                if pool:
                    ups.append(rnd.choice(pool))
            by_system.setdefault(k, []).append(urn)
        e = {
            "urn": urn,
            "upstreamLineage": {"value": {"upstreams": [{"dataset": u, "type": "TRANSFORMED"} for u in ups]}},
        }
        if inst:
            e["dataPlatformInstance"] = {
                "value": {
                    "platform": "urn:li:dataPlatform:oracle",
                    "instance": f"urn:li:dataPlatformInstance:(urn:li:dataPlatform:oracle,{inst})",
                }
            }
        datasets.append(e)
    observed = lineage.rollup(datasets, systems, instances)["flows"]
    return systems, instances, datasets, observed


def change_lineage(datasets: list[dict], share: float, seed: int = 11) -> int:
    """Give `share` of the datasets one more upstream, as an ingestion run might."""
    rnd = random.Random(seed)
    changed = 0
    for e in rnd.sample(datasets, k=max(1, int(len(datasets) * share))):
        e["upstreamLineage"]["value"]["upstreams"].append(
            {"dataset": rnd.choice(datasets)["urn"], "type": "COPY"}
        )
        changed += 1
    return changed


class FakeDataHub:
    """DataHub's OpenAPI v3 dataset scroll, served from memory on a local port."""

    def __init__(self, datasets: list[dict]) -> None:
        self.datasets = datasets
        self.pages = 0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                q = parse_qs(urlparse(self.path).query)
                count = int(q.get("count", [PAGE])[0])
                start = int(q.get("scrollId", ["0"])[0])
                page = fake.datasets[start : start + count]
                nxt = start + count
                body = {"entities": page, "scrollId": str(nxt) if nxt < len(fake.datasets) else None}
                data = json.dumps(body).encode()
                fake.pages += 1
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def port(self):
        """The service's own reader (DataHubSdkPort.datasets_with_lineage) against this server."""
        import requests

        graph = SimpleNamespace(config=SimpleNamespace(server=self.url), _session=requests.Session())
        reader = SimpleNamespace(_graph=graph)
        return lambda: DataHubSdkPort.datasets_with_lineage(reader, page_size=PAGE)

    def close(self):
        self.server.shutdown()


# ---------------------------------------------------------------------------- the run


def load(store, source: str, items: list[dict]) -> dict:
    return changesets.apply(store, source=source, items=items, base=BASE, ontology_dir=ONTOLOGY)


def run(n: int, n_systems: int, store_spec: str, org: str, clear: bool) -> dict:
    gcsetup.after_startup()
    store = make_store(store_spec)
    if clear and hasattr(store, "update"):
        store.update("DROP ALL")
    out: dict = {"datasets": n, "systems": n_systems, "org": org, "store": store_spec.split(":")[0]}

    if ORG.get(org):
        d, p = ORG[org]
        t = time.perf_counter()
        for batch in orggen.organization(d, p):
            load(store, "hr", batch)
        out["org_load_s"] = round(time.perf_counter() - t, 1)

    systems, instances, datasets, observed = catalog(n, n_systems)
    for name, cat in (("cmdb", "cmdb"), ("ea", "ea")):
        if name not in P.categories(store):
            P.register_source(store, name, cat, None, f"lineage load test: {name}")
    # The CMDB declares 85% of the flows lineage shows, and a few that lineage does not.
    rnd = random.Random(3)
    declared = {s: sorted(t for t in to if rnd.random() < 0.85) for s, to in observed.items()}
    for s in systems[:: max(1, n_systems // 20)]:
        declared.setdefault(s["id"], []).append(
            systems[-1]["id"] if s["id"] != systems[-1]["id"] else systems[0]["id"]
        )
    cmdb_items = [
        {
            "type": "systems",
            "op": "upsert",
            "entity": {
                **s,
                "cmdbId": f"ci-{s['id']}",
                "sendsDataToSystems": sorted(set(declared.get(s["id"], []))),
            },
        }
        for s in systems
    ] + [{"type": "system-instances", "op": "upsert", "entity": i} for i in instances]
    out["systems_load_s"], _ = timed(lambda: load(store, "cmdb", cmdb_items))
    ea_items = [
        {"type": "systems", "op": "upsert", "entity": {"id": f"lx-{s['id']}", "name": s["name"].upper()}}
        for s in systems
    ]
    out["systems_match_s"], rep = timed(lambda: load(store, "ea", ea_items))
    out["systems_matched"] = len(rep.get("matched") or [])

    fake = FakeDataHub(datasets)
    read = fake.port()
    out["read_s"], got = timed(lambda: sum(1 for _ in read()))
    out["read_per_s"] = round(got / out["read_s"]) if out["read_s"] else None
    out["read_pages"] = fake.pages
    out["rollup_s"], r = timed(lambda: lineage.rollup(datasets, systems, instances))
    out["flows_observed"] = sum(len(v) for v in r["flows"].values())
    out["placed"] = r["placed"]

    lin = lineage.Lineage(store, read, base=BASE, ontology_dir=ONTOLOGY)
    out["run_s"], res = timed(lambda: lin.run("load test"))
    assert res.get("written"), res
    out["run_again_s"], _ = timed(lambda: lin.run("load test, nothing changed"))
    out["lineage_changed"] = change_lineage(datasets, 0.01)
    out["run_changed_s"], _ = timed(lambda: lin.run("load test, 1% changed"))

    def flows_cold():
        return flows.compute(P.resolve(P.read_claims(store), P.read_attestations(store)))

    out["flows_s"], f = timed(flows_cold)
    out["mismatches"] = len(f.get("mismatches") or [])
    store.update(
        f"INSERT DATA {{ GRAPH <{BASE}bench> {{ <{BASE}x> <{BASE}y> {time.time()} }} }}"
    )  # a cold cache
    out["findings_s"], fr = timed(lambda: findings.findings(store, BASE))
    out["findings"] = len(fr.get("findings") or [])
    out["matching_s"], m = timed(lambda: matching.overview(store))
    out["possible_duplicates"] = len(m["candidates"])

    runs = []
    job = lineage.Job(
        lambda: SimpleNamespace(
            settings=lambda: {"settleSeconds": 1.0, "enabled": True, "nightlyAt": "03:00"},
            enabled=True,
            run=lambda reason: runs.append(reason),
        )
    )
    job.start()
    t = time.perf_counter()
    for _ in range(10_000):
        job.changed(1)
    out["burst_report_s"] = round(time.perf_counter() - t, 3)
    time.sleep(3)
    job.stop()
    out["burst_rollups"] = len(runs)
    fake.close()
    out["peak_rss_mb"] = round(rss_mb())
    return {k: round(v, 2) if isinstance(v, float) else v for k, v in out.items()}


ROWS = [
    ("systems_load_s", "Load the systems and instances (CMDB)"),
    ("systems_match_s", "Load them again from the EA tool, each matched"),
    ("read_s", "Read every dataset from DataHub (pages of 500)"),
    ("rollup_s", "Roll the lineage up to system flows"),
    ("run_s", "Whole roll-up run: read, roll up, write"),
    ("run_again_s", "Again, nothing changed"),
    ("run_changed_s", "Again, after 1% of the lineage changed"),
    ("flows_s", "Flows and mismatches (GET /api/v1/flows), cold"),
    ("findings_s", "Findings, cold"),
    ("matching_s", "Matching overview (possible duplicates)"),
]


def report(results: list[dict]) -> str:
    lines = []
    head = "".join(f"{r['datasets']:>14,}" for r in results)
    lines.append(f"{'datasets':<52}{head}")
    for key, label in ROWS:
        lines.append(f"{label:<52}" + "".join(f"{r[key]:>12.2f} s" for r in results))
    for key, label in (
        ("read_per_s", "datasets read a second"),
        ("placed", "datasets placed on systems"),
        ("flows_observed", "flows between systems"),
        ("systems_matched", "systems matched (of the EA's)"),
        ("mismatches", "flow mismatches"),
        ("burst_rollups", "roll-ups after 10,000 change reports"),
        ("peak_rss_mb", "peak memory, MB"),
    ):
        lines.append(f"{label:<52}" + "".join(f"{r[key]:>14,}" for r in results))
    return "\n".join(lines)


def check(results: list[dict]) -> list[str]:
    budgets = json.loads((HERE / "targets.json").read_text())["lineage"]["budgets"]
    over = []
    for r in results:
        b = budgets.get(str(r["datasets"])) or budgets["default"]
        for key, limit in b.items():
            v = r.get(key)
            if key == "burst_rollups":
                if v != limit:
                    over.append(f"{r['datasets']:,}: {key} {v}, expected {limit}")
            elif key.endswith("_per_s"):
                if v is not None and v < limit:
                    over.append(f"{r['datasets']:,}: {key} {v} under {limit}")
            elif v is not None and v > limit:
                over.append(f"{r['datasets']:,}: {key} {v} over {limit}")
    return over


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--datasets", default="100000", help="comma-separated sizes")
    p.add_argument("--systems", type=int, default=300)
    p.add_argument("--store", default="memory")
    p.add_argument("--org", default="none", choices=sorted(ORG))
    p.add_argument("--clear", action="store_true", help="empty the store first (a Fuseki dataset)")
    p.add_argument("--check", action="store_true")
    p.add_argument("--out")
    a = p.parse_args()
    results = [
        run(int(n), a.systems, a.store, a.org, a.clear or a.store != "memory") for n in a.datasets.split(",")
    ]
    print(report(results))
    if a.out:
        Path(a.out).write_text(json.dumps(results, indent=2))
    if a.check:
        over = check(results)
        for o in over:
            print("OVER BUDGET:", o)
        sys.exit(1 if over else 0)


if __name__ == "__main__":
    main()
