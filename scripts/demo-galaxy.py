#!/usr/bin/env python3
"""Get an install ready to demo the Model map's galaxy, check it, and walk through what to show.

    python3 scripts/demo-galaxy.py --url http://localhost:8700 --domains 40 --people 500

On the Azure dev install, run it from Cloud Shell through the tunnel (deploy/azure/README.md,
"Running scripts against dev from Cloud Shell"), as for scripts/demo-check.py. It:

1. checks the install runs a build with the galaxy;
2. loads a generated organization as source "demo-org" (--domains copies of the worked
   example, each with --people more people reporting to its first person; 40 x 500 is about
   21,000 entities), one changeset per domain, so the galaxy has solar systems to show
   (--no-load skips this; running it again replaces the source);
3. sets importance for the demo when --importance is given: people by span of control (who
   reports to them) and systems by criticality, each mixed half and half with what depends on
   them, so the bosses and the critical systems stand out (--importance reset goes back);
4. checks every galaxy call: the header (waiting for the layout), the packed nodes, names,
   one planet and its references, and find;

and ends with PASS or FAIL for each, and the walkthrough. --remove deletes the generated
organization (a replace load of source "demo-org" with nothing in it) and changes nothing else.

The token: VEROMESH_TOKEN if set, else `az account get-access-token` for the API's
access_as_user scope (--api-client-id, default the dev install's). Loading needs the steward
role and --importance the admin role. Standard library only.
"""

from __future__ import annotations

import argparse
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
dc = __import__("demo-check")  # the sign-in, the API client and PASS/FAIL steps

SOURCE = "demo-org"
NAMESPACE = uuid.UUID("6f6b2a3e-5d0a-4a43-9b8e-0c9e1f0a7a11")  # as tests/perf/orggen.py


# ------------------------------------------------------------------ the generated organization
# As tests/perf/orggen.py, standard library only: each domain is the worked example with every
# ID and reference suffixed, plus more people who report to the domain's first person.


def _unique(field: str, value: str, d: int) -> str:
    if field == "email":
        user, _, host = value.partition("@")
        return f"{user}+d{d}@{host}"
    if field in ("employeeId", "cmdbId"):
        return f"{value}-D{d}"
    if field == "signInClientId":
        return str(uuid.uuid5(NAMESPACE, f"{value}/{d}"))
    if value.startswith("urn:li:"):
        if ",PROD)" in value:
            return value.replace(",PROD)", f"_d{d},PROD)", 1)
        return f"{value}-d{d}"
    return value


def domain(template: list[dict], d: int, people: int) -> list[dict]:
    ids = {it["entity"]["id"] for it in template if "id" in it["entity"]}

    def ref(v):
        return f"{v}-d{d}" if isinstance(v, str) and v in ids else v

    out = []
    for it in template:
        ent = {}
        for k, v in it["entity"].items():
            if k == "id":
                ent[k] = f"{v}-d{d}"
            elif k == "catalogPlatforms":
                ent[k] = [f"{x}_d{d}" for x in (v if isinstance(v, list) else [v])]
            elif isinstance(v, list):
                ent[k] = [ref(x) for x in v]
            elif isinstance(v, str):
                ent[k] = _unique(k, ref(v), d) if v not in ids else ref(v)
            else:
                ent[k] = v
        if isinstance(ent.get("name"), str):
            ent["name"] = f"{ent['name']} ({d})"
        out.append({**it, "entity": ent})
    roles = [it["entity"]["id"] for it in template if it["type"] == "roles"]
    boss = next(it["entity"]["id"] for it in template if it["type"] == "people")
    for i in range(people):
        out.append(
            {
                "type": "people",
                "op": "upsert",
                "entity": {
                    "id": f"Person{i}-d{d}",
                    "name": f"Person {i} ({d})",
                    "employeeId": f"E-{d:04d}-{i:06d}",
                    "email": f"person{i}.d{d}@example.com",
                    "rolesFilled": [f"{roles[i % len(roles)]}-d{d}"],
                    "reportsTo": f"{boss}-d{d}",
                },
            }
        )
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--url", required=True)
    p.add_argument("--domains", type=int, default=40, help="copies of the worked example (default 40)")
    p.add_argument("--people", type=int, default=500, help="more people in each (default 500)")
    p.add_argument("--no-load", action="store_true", help="use what is loaded")
    p.add_argument("--importance", choices=("demo", "reset"), help="demo: span of control and criticality")
    p.add_argument("--remove", action="store_true", help="delete the generated organization and stop")
    p.add_argument("--api-client-id", default=dc.DEV_API_CLIENT_ID)
    a = p.parse_args()
    api = dc.Api(a.url, dc.token(a.api_client_id))

    if a.remove:
        cs = api("POST", "/api/v1/changesets", {"source": SOURCE, "mode": "replace"})["id"]
        api("POST", f"/api/v1/changesets/{cs}/commit")
        print(f"Removed source {SOURCE}.")
        return

    @dc.step("The install runs a build with the galaxy")
    def build():
        h = api("GET", "/api/v1/graph/galaxy")
        assert "systems" in h, "no galaxy in this build: deploy main"
        return f"{h['count']:,} entities before loading"

    if not a.no_load:

        @dc.step(f"Load a generated organization ({a.domains} domains x {a.people} people) as '{SOURCE}'")
        def load():
            template = api("GET", "/api/v1/examples/procure-to-pay")["items"]
            t0 = time.time()
            for d in range(a.domains):
                mode = "replace" if d == 0 else "merge"
                cs = api("POST", "/api/v1/changesets", {"source": SOURCE, "mode": mode})["id"]
                api("POST", f"/api/v1/changesets/{cs}/items", {"items": domain(template, d, a.people)})
                api("POST", f"/api/v1/changesets/{cs}/commit")
                print(f"   domain {d + 1}/{a.domains} ({time.time() - t0:.0f} s)", flush=True)
            return f"{a.domains * (len(template) + a.people):,} entities in {time.time() - t0:.0f} s"

    if a.importance == "demo":

        @dc.step("Importance: people by span of control, systems by criticality (half and half)")
        def importance():
            api(
                "PUT",
                "/api/v1/graph/importance",
                {
                    "types": {
                        "people": {"rule": "inbound", "from": "people", "field": "reportsTo", "weight": 0.5},
                        "systems": {"rule": "value", "field": "criticality", "weight": 0.5},
                    }
                },
            )

    elif a.importance == "reset":

        @dc.step("Importance back to what depends on it")
        def importance_reset():
            api("PUT", "/api/v1/graph/importance", {"reset": True})

    state: dict = {}

    @dc.step("The galaxy is laid out (header, waiting for the layout)")
    def header():
        t0 = time.time()
        h = api("GET", "/api/v1/graph/galaxy?wait=true")
        state["h"] = h
        return (
            f"{h['count']:,} entities, {h['references']:,} references, {len(h['systems'])} solar systems; "
            f"laid out in {h['layout']['builtInSeconds']} s (answered in {time.time() - t0:.1f} s)"
        )

    @dc.step("The packed nodes, names, one planet and find")
    def calls():
        h = state["h"]
        v = h["version"]
        raw = api("GET", f"/api/v1/graph/galaxy/{v}/nodes.bin", raw=True)
        assert raw, "no packed nodes"
        star = h["systems"][0]
        names = api("GET", f"/api/v1/graph/galaxy/{v}/labels?start={star['start']}&count=5")["labels"]
        assert names[0] == star["name"], (names[0], star["name"])
        one = api("GET", f"/api/v1/graph/galaxy/{v}/nodes/{star['start']}")
        hits = api("GET", f"/api/v1/graph/galaxy/{v}/find?q=ERP")
        assert hits, "find ERP found nothing"
        return f"largest system: {star['name']} ({star['count']:,}); its star has {one['total']:,} references"

    print("\n" + "=" * 70)
    for name, ok, note in dc.results:
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f": {note}" if note else ""))
    print(
        """
Walkthrough (steward screen > Model map):
 1. Galaxy (opens on it): every entity a planet, colour its type, size its importance; solar
    systems around the most important entities, named after their ringed stars. Zoom in: names
    appear. A halo is attestation, a moon findings.
 2. Find "Person 3 (1)": it flies there; the side shows its details and references, lines to each.
    Click a reference (its manager) to fly to the star.
 3. Galaxy in 3D: drag to turn, scroll to zoom, right-drag to move. Find works here too.
 4. Administration > Model map: importance per type (span of control, criticality, mixed with
    what depends on it) and the colours; the galaxy is laid out again with them.
 5. Open in the entity view from a planet: the Cytoscape view of it and its neighbours.
Afterwards: --remove deletes the generated organization; --importance reset puts importance back."""
    )
    sys.exit(0 if all(ok for _, ok, _ in dc.results) else 1)


if __name__ == "__main__":
    main()
