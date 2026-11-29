"""deploy/teams/register-bot.sh, run for real against a stand-in for the Azure CLI.

A fake ``az`` early on PATH answers the calls the script makes and records them, so the
script's own logic is tested without Azure: where the Teams app package goes, what is in it,
what it hands to ``setup.sh teams``, and that a second run reuses what the first made.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy" / "teams" / "register-bot.sh"
APP_ID = "11111111-2222-3333-4444-555555555555"
TENANT = "99999999-8888-7777-6666-555555555555"
SECRET = "s3cret-value-never-on-screen"

pytestmark = pytest.mark.skipif(
    not all(shutil.which(t) for t in ("bash", "zip", "envsubst")), reason="needs bash, zip and envsubst"
)

# The fake az. State lives in $AZ_STATE: whether the app and the bot exist, and every call.
FAKE_AZ = r"""#!/usr/bin/env bash
echo "$*" >> "$AZ_STATE/calls"
case "$1 $2" in
  "account show")
    case "$*" in *tenantId*) echo "$FAKE_TENANT" ;; *) echo "Test subscription" ;; esac ;;
  "ad app")
    case "$3" in
      list) if [ -f "$AZ_STATE/app" ]; then echo "$FAKE_APP_ID"; fi ;;  # az prints nothing, and succeeds, when none
      create) touch "$AZ_STATE/app"; echo "$FAKE_APP_ID" ;;
      credential) echo "$FAKE_SECRET" ;;
    esac ;;
  "ad sp") ;;
  "bot show") [ -f "$AZ_STATE/bot" ] || exit 3 ;;
  "bot create") touch "$AZ_STATE/bot" ;;
  "bot update"|"bot msteams") ;;
  *) echo "unexpected az call: $*" >&2; exit 9 ;;
esac
"""


@pytest.fixture
def env(tmp_path):
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    az = bin_ / "az"
    az.write_text(FAKE_AZ)
    az.chmod(0o755)
    state = tmp_path / "state"
    state.mkdir()
    return {
        **os.environ,
        "PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}",
        "AZ_STATE": str(state),
        "FAKE_APP_ID": APP_ID,
        "FAKE_TENANT": TENANT,
        "FAKE_SECRET": SECRET,
        "HOST": "dev-ontology.example.com",
        "RESOURCE_GROUP": "rg-test",
    }


def run(env, cwd, answer="y", **extra):
    return subprocess.run(
        ["bash", str(SCRIPT)],
        cwd=cwd,
        env={**env, **extra},
        input=f"{answer}\n",
        capture_output=True,
        text=True,
        timeout=60,
    )


def calls(env) -> list[str]:
    p = Path(env["AZ_STATE"]) / "calls"
    return p.read_text().splitlines() if p.exists() else []


def check_package(path: Path) -> None:
    with zipfile.ZipFile(path) as z:
        assert sorted(z.namelist()) == ["color.png", "manifest.json", "outline.png"]
        manifest = json.loads(z.read("manifest.json"))
    text = json.dumps(manifest)
    assert APP_ID in text and "dev-ontology.example.com" in text
    assert "${" not in text  # every placeholder filled in


@pytest.mark.parametrize("where", ["relative", "absolute"])
def test_the_package_is_written_where_asked(env, tmp_path, where):
    cwd = tmp_path / "work"
    cwd.mkdir()
    out = "pkg/teams.zip" if where == "relative" else str(tmp_path / "elsewhere" / "teams.zip")
    (cwd / "pkg").mkdir()
    (tmp_path / "elsewhere").mkdir()
    r = run(env, cwd, OUT=out)
    assert r.returncode == 0, r.stdout + r.stderr
    check_package(cwd / out if where == "relative" else Path(out))


def test_by_default_the_package_is_in_the_current_folder(env, tmp_path):
    r = run(env, tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    check_package(tmp_path / "veromesh-teams.zip")
    assert SECRET in r.stdout  # run by hand, it shows the secret once, to store


def test_for_setup_sh_it_hands_over_the_ids_and_secret_without_printing_it(env, tmp_path):
    result = tmp_path / "result"
    r = run(env, tmp_path, RESULT_FILE=str(result), OUT=str(tmp_path / "veromesh-teams.zip"))
    assert r.returncode == 0, r.stdout + r.stderr
    got = dict(line.split("=", 1) for line in result.read_text().splitlines())
    assert got == {"APP_ID": APP_ID, "TENANT": TENANT, "SECRET": SECRET}
    assert SECRET not in r.stdout + r.stderr
    assert oct(result.stat().st_mode & 0o777) == "0o600"
    check_package(tmp_path / "veromesh-teams.zip")


def test_without_a_yes_nothing_is_created(env, tmp_path):
    r = run(env, tmp_path, answer="n")
    assert r.returncode != 0 and "Nothing created" in r.stdout
    assert not any(c.startswith(("ad app create", "bot create", "ad app credential")) for c in calls(env))
    assert not (tmp_path / "veromesh-teams.zip").exists()


def test_a_second_run_reuses_the_app_and_the_bot(env, tmp_path):
    assert run(env, tmp_path).returncode == 0
    first = calls(env)
    assert sum(c.startswith("ad app create") for c in first) == 1
    assert sum(c.startswith("bot create") for c in first) == 1
    assert run(env, tmp_path).returncode == 0
    again = calls(env)[len(first) :]
    assert not any(c.startswith(("ad app create", "bot create")) for c in again)
    assert any(c.startswith("bot update") for c in again)  # the endpoint is set again
    assert any("--endpoint https://dev-ontology.example.com/api/v1/teams/messages" in c for c in first)
