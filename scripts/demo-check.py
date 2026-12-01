#!/usr/bin/env python3
"""Check a VeroMesh install is ready for a demo, and walk through what to show.

    python3 scripts/demo-check.py --url http://localhost:8700 --my-email <your sign-in>

On the Azure dev install, run it from Cloud Shell through a tunnel to the cluster: Cloudflare
answers scripts on dev-ontology.veromesh.ai with a browser check. The sign-in and the tunnel
are in deploy/azure/README.md, "Running scripts against dev from Cloud Shell". It:

1. checks the install answers and runs this build (the Lineage and Governance pages);
2. loads the procure-to-pay worked example as source "demo", with you as Dana, the AP
   manager, and attests its facts as you, so the decision check can rely on them
   (--no-load skips this; running it again replaces the source);
3. shows each part of the demo: the governance settings, the decision check at three
   amounts (allow, consult, refuse), the flows between systems and their mismatches, and
   the lineage roll-up;

and ends with PASS or FAIL for each. It changes nothing but the "demo" source and its
attestations.

The token: VEROMESH_TOKEN if set, else `az account get-access-token` for the API's
access_as_user scope (--api-client-id, default the dev install's). You need the admin and
steward roles. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

SOURCE = "demo"
DEV_API_CLIENT_ID = "6a85ba9a-b165-4ea8-875c-136db8c7dbc6"  # VeroMesh Ontology API (dev)
AGENT, ACTION = "InvoiceAssistant", "ApproveSupplierInvoice"

results: list[tuple[str, bool, str]] = []


def token(api_client_id: str) -> str:
    if os.environ.get("VEROMESH_TOKEN"):
        return os.environ["VEROMESH_TOKEN"]
    out = subprocess.run(
        [
            "az",
            "account",
            "get-access-token",
            "--scope",
            f"api://{api_client_id}/access_as_user",
            "--query",
            "accessToken",
            "-o",
            "tsv",
        ],
        capture_output=True,
        text=True,
    )
    if out.returncode != 0:
        hint = ""
        if "MSI token audience" in out.stderr:
            hint = (
                "\nCloud Shell signed az in as its own identity. Sign in as yourself:\n  az logout\n"
                f'  az login --use-device-code --scope "api://{api_client_id}/access_as_user"'
            )
        sys.exit("Could not get a token from az:\n" + out.stderr.strip() + hint)
    return out.stdout.strip()


class Failed(Exception):
    pass


class Api:
    def __init__(self, base: str, tok: str):
        self.base, self.tok = base.rstrip("/"), tok

    def __call__(self, method: str, path: str, body=None, raw: bool = False):
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json"}
        if self.tok:
            headers["Authorization"] = f"Bearer {self.tok}"
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                text = r.read()
                if raw:
                    return text.decode(errors="replace")
                return json.loads(text) if text else None
        except urllib.error.HTTPError as e:
            text = e.read().decode(errors="replace")
            if e.code == 403 and "Just a moment" in text:
                raise Failed(
                    f"{method} {path}: Cloudflare's browser check stopped the call: use the tunnel"
                    " (deploy/azure/README.md, 'Running scripts against dev from Cloud Shell')"
                ) from e
            raise Failed(f"{method} {path}: {e.code} {text[:300]}") from e
        except urllib.error.URLError as e:
            raise Failed(f"{method} {path}: {e.reason}") from e


def step(name: str):
    """Run one part of the demo; record PASS or FAIL and carry on."""

    def wrap(fn):
        print(f"\n== {name}")
        try:
            note = fn() or ""
            results.append((name, True, note))
        except Failed as e:
            print(f"   FAIL: {e}")
            results.append((name, False, str(e)))
        except AssertionError as e:
            print(f"   FAIL: {e}")
            results.append((name, False, str(e)))
        return fn

    return wrap


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--url", required=True)
    p.add_argument("--my-email", help="your sign-in: you are Dana, the AP manager, in the example")
    p.add_argument("--no-load", action="store_true", help="use what is loaded; do not load the example")
    p.add_argument("--api-client-id", default=DEV_API_CLIENT_ID)
    a = p.parse_args()
    if not a.no_load and not a.my_email:
        p.error("--my-email is needed to load the example (or --no-load)")
    api = Api(a.url, token(a.api_client_id))
    sign_in_off: list[bool] = []

    @step("The install answers")
    def _():
        health = api("GET", "/health")
        me = api("GET", "/api/v1/me")
        roles = me.get("roles") or []
        print(f"   health: {health}")
        print(f"   signed in as {me.get('name') or me.get('subject')}, roles {', '.join(roles)}")
        assert "admin" in roles, "you need the VeroMesh admin role"
        sign_in_off.append(me.get("subject") == "sign-in disabled" or me.get("name") == "sign-in disabled")

    @step("This build is deployed (Lineage and Governance pages)")
    def _():
        page = api("GET", "/admin/", raw=True)
        assert 'data-tab="governance"' in page and 'data-tab="lineage"' in page, (
            "the Administration page has no Lineage or Governance tab: deploy main (Actions > Deploy to Azure)"
        )
        print("   Administration has Licence, Usage, Notices, Gateway, Lineage and Governance")

    if not a.no_load:

        @step("Load the worked example (source demo) and attest it as Dana")
        def _():
            items = api("GET", "/api/v1/examples/procure-to-pay")["items"]
            for it in items:
                if it["type"] == "people" and it["entity"].get("id") == "DanaExample":
                    it["entity"]["email"] = a.my_email
                # For the demo, the payment gateway's owner says it sends payment confirmations
                # back to the ERP; lineage shows no such flow, so it is a finding to that owner.
                if it["type"] == "systems" and it["entity"].get("id") == "PaymentGateway":
                    it["entity"]["sendsDataToSystems"] = ["Erp"]
            cs = api(
                "POST",
                "/api/v1/changesets",
                {"source": SOURCE, "mode": "replace", "description": "Demo (worked example)"},
            )["id"]
            api("POST", f"/api/v1/changesets/{cs}/items", {"items": items})
            report = api("POST", f"/api/v1/changesets/{cs}/validate")
            assert report.get("valid"), f"the example does not validate: {json.dumps(report)[:300]}"
            api("POST", f"/api/v1/changesets/{cs}/commit")
            rows = api("GET", "/api/v1/attestations?status=unconfirmed&limit=500") or []
            body = {"verdict": "attested", "role": "ApManager", "note": "demo setup"}
            if any(sign_in_off):
                body["attester"] = "DanaExample"
            for row in rows:
                api("POST", f"/api/v1/{row['type']}/{urllib.parse.quote(row['id'])}/attestations", body)
            print(f"   loaded {len(items)} entities; attested {len(rows)} as Dana (AP manager)")

    @step("Governance settings (Administration > Governance)")
    def _():
        g = api("GET", "/api/v1/governance/settings")
        print(
            f"   time zone {g['timeZone']}; query log: {g['queryLog']}; unmapped impact: {g['unmappedImpact']};"
            f" use case required: {g['requireUseCase']}; attested facts required: {g['requireAttested']}"
        )
        print(
            f"   readers do not see: {', '.join(g['personalFields']) or 'nothing'}; owners have"
            f" {g['objectionBusinessDays']} business days to object; authorities re-attested every"
            f" {g['cadenceDays']['authorities']} days"
        )
        print("   show: change one, save, then Steward screen > Decisions: the change is on the decision log")

    @step("The decision check (allow, consult, refuse)")
    def _():
        outcomes = []
        for amount in (800, 7500, 5000000):
            r = api(
                "POST",
                "/api/v1/decisions/check",
                {"action": ACTION, "agent": AGENT, "amount": amount, "currency": "USD"},
            )
            outcomes.append(r.get("outcome"))
            print(f"   {amount:>9,} USD: {r.get('outcome')}")
            for reason in (r.get("reasons") or [])[:2]:
                print(f"              {reason[:220]}")
            for who in r.get("consult") or []:
                names = ", ".join(p.get("name", p.get("id")) for p in who.get("people") or [])
                print(f"              consult {who.get('roleName') or who.get('role')}: {names}")
        assert outcomes[0] == "allow", (
            f"800 USD should be allowed, got {outcomes[0]} (are the facts attested?)"
        )
        assert outcomes[1] == "consult", f"7,500 USD should consult the owners, got {outcomes[1]}"
        return " / ".join(str(o) for o in outcomes)

    @step("Flows between systems and their mismatches")
    def _():
        f = api("GET", "/api/v1/flows")
        for x in f.get("declared") or []:
            print(f"   declared: {x['from']} -> {x['to']}")
        for x in f.get("observed") or []:
            print(f"   observed: {x['from']} -> {x['to']}{'' if x.get('declared') else '  (not declared)'}")
        for m in f.get("mismatches") or []:
            print(f"   finding:  {m['kind']} {m['from']} -> {m['to']}, routed to role {m.get('ownerRole')}")
            print(f"             {m.get('detail', '')}")
        assert f.get("declared") or f.get("observed"), "no flows: is the example loaded?"

    @step("Lineage roll-up (Administration > Lineage)")
    def _():
        s = api("GET", "/api/v1/catalog/lineage")
        last = s.get("last")
        print(
            f"   {'on' if s['enabled'] else 'off'}; nightly at {s['nightlyAt']} ({s['timeZone']});"
            f" settle {s['settleSeconds']} s; changes reported {s['changesSeen']}"
        )
        if last:
            where = last.get("error") or f"{last.get('datasets')} datasets, {last.get('placed')} placed"
            print(f"   last run {last.get('at')} ({last.get('reason')}): {where}")
        else:
            print("   not run yet: Run now on the tab reads DataHub (systems need catalog platforms first)")

    print("\n" + "=" * 60)
    for name, ok, note in results:
        print(f"{'PASS' if ok else 'FAIL'}  {name}{('  ' + note) if ok and note else ''}")
    sys.exit(0 if all(ok for _, ok, _ in results) else 1)


if __name__ == "__main__":
    main()
