"""The regression suite registry: every component's tests, in one place.

Adding a component? Add a ``Suite`` here (and list its test folder in
``covers``). The harness refuses to run while any ``*/tests`` folder in the
repository is not covered by a suite, so nothing can silently drop out of the
regression run.

Fields
    name        unique; also what you type: ``scripts/test.sh service``
    component   repository folder (or area) it protects; ``scripts/test.sh connectors``
                runs every suite of that component
    tier        quick | integration | build | e2e  (see TIERS)
    steps       shell commands, run from the repository root. Placeholders:
                  {results}    absolute path of this run's results folder
                  {fuseki}     dataset URL of the throwaway Fuseki (needs="fuseki")
                  {postgres}   postgresql:// URL of a throwaway PostgreSQL (needs="postgres")
                  {api} {gms} {fuseki_stack} {token_file}   the running stack (needs="stack")
    where       runner  - inside the test-runner (Docker image, or the --local venv)
                host    - on your machine (docker, git, bash)
    needs       extra things the suite requires: docker, fuseki, postgres, stack, jdk25-or-docker,
                helm (in the test-runner image; --local needs it on PATH),
                kind (kind, kubectl and Helm on PATH)
    env         extra environment for the steps
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Tier order matters: asking for a tier runs it and every tier before it,
# except e2e, which only runs when asked for (it needs the running stack).
TIERS = ("quick", "integration", "build", "e2e")
TIER_HELP = {
    "quick": "lint, unit and contract tests: no servers needed (about 2 minutes)",
    "integration": "quick + real Apache Jena Fuseki, the container images and a kind cluster",
    "build": "integration + the DataHub custom-model plugin build (slow, ~10 minutes)",
    "e2e": "end-to-end against the running local stack (scripts/dev-up.sh)",
    "all": "every suite, including e2e",
}

PYTEST = "python -m pytest -q -rs"


@dataclass(frozen=True)
class Suite:
    name: str
    component: str
    tier: str
    description: str
    steps: tuple[str, ...]
    where: str = "runner"
    needs: frozenset[str] = frozenset()
    env: dict[str, str] = field(default_factory=dict)
    covers: tuple[str, ...] = ()


SUITES: list[Suite] = [
    # ------------------------------------------------------------------ quick
    Suite(
        name="lint",
        component="repo",
        tier="quick",
        description="ruff lint + format check on all Python code",
        steps=(
            "cd service && ruff check . && ruff format --check .",
            "cd connectors && ruff check . && ruff format --check .",
            "ruff check --config service/pyproject.toml tests branding && ruff format --config service/pyproject.toml --check tests branding",
        ),
    ),
    Suite(
        name="service",
        component="service",
        tier="quick",
        description="Veromesh API: REST model API, changesets, bindings, glossary (in-memory store)",
        steps=(f"cd service && {PYTEST} --junitxml={{results}}/service.xml",),
        covers=("service/tests",),
    ),
    Suite(
        name="connectors",
        component="connectors",
        tier="quick",
        description="Connector SDK, spreadsheet and CSV connectors, against the real API in-process"
        " (the runs against the simulated company are the integration tier's test-harness suite)",
        steps=(
            f"cd connectors && {PYTEST} --ignore=tests/test_against_harness.py --junitxml={{results}}/connectors.xml",
        ),
        covers=("connectors/tests",),
    ),
    Suite(
        name="ontology",
        component="ontology",
        tier="quick",
        description="Meta-model validation rules (SHACL) and every Turtle file parses",
        steps=(
            f"{PYTEST} ontology/tests --junitxml={{results}}/ontology.xml",
            "python tests/harness/check_turtle.py ontology",
        ),
        covers=("ontology/tests",),
    ),
    Suite(
        name="branding",
        component="branding",
        tier="quick",
        description="DataHub theme generator (palette mapping, contrast) and asset injector",
        steps=(f"{PYTEST} branding/tests --junitxml={{results}}/branding.xml",),
        covers=("branding/tests",),
    ),
    Suite(
        name="contracts",
        component="repo",
        tier="quick",
        description="Golden snapshots: API schema, routes, ontology inventory, example report, CLI",
        steps=(f"{PYTEST} tests/contracts --junitxml={{results}}/contracts.xml",),
        covers=("tests/contracts",),
    ),
    Suite(
        name="licenses",
        component="repo",
        tier="quick",
        description="No GPL / AGPL / SSPL / ELv2 dependency in the Python components",
        steps=("python tests/harness/check_licenses.py {results}/python-licenses.md",),
    ),
    Suite(
        name="helm",
        component="deploy",
        tier="quick",
        needs=frozenset({"helm"}),
        description="Helm chart: lint, schema, rendered manifests, Kubernetes schemas, DataHub overlays",
        steps=(f"{PYTEST} tests/helm --junitxml={{results}}/helm.xml",),
        covers=("tests/helm",),
    ),
    Suite(
        name="scripts",
        component="deploy",
        tier="quick",
        where="host",
        description="Shell scripts parse (bash -n)",
        steps=(
            'for f in scripts/*.sh datahub-model/*.sh tests/e2e/*.sh tests/k8s/*.sh tests/backup/*.sh branding/datahub/*.sh deploy/helm/*.sh deploy/fuseki/*.sh deploy/backup/*.sh deploy/mesh/*.sh deploy/azure/*.sh deploy/azure-capacity/*.sh deploy/teams/*.sh; do bash -n "$f" || exit 1; done',
        ),
    ),
    Suite(
        name="setup-scripts",
        component="deploy",
        tier="quick",
        description="Setup scripts run against a stand-in Azure CLI: the Teams bot's app package, its hand-over to setup.sh, reruns;"
        " and the DataHub Actions action that reports lineage changes",
        steps=(f"{PYTEST} tests/deploy --junitxml={{results}}/setup-scripts.xml",),
        covers=("tests/deploy", "deploy/datahub-actions"),
    ),
    Suite(
        name="compose",
        component="deploy",
        tier="quick",
        where="host",
        needs=frozenset({"docker"}),
        description="Compose file is valid",
        steps=("docker compose -f deploy/docker-compose.veromesh.yml config -q",),
    ),
    # ------------------------------------------------------------------ integration
    Suite(
        name="fuseki",
        component="service",
        tier="integration",
        needs=frozenset({"fuseki"}),
        description="Service and connector suites again, on a real Fuseki instead of the in-memory store",
        env={"VEROMESH_TEST_STORE": "fuseki:{fuseki}", "VEROMESH_TEST_FUSEKI_URL": "{fuseki}"},
        steps=(
            f"cd service && {PYTEST} --junitxml={{results}}/fuseki-service.xml",
            f"cd connectors && {PYTEST} --ignore=tests/test_against_harness.py --junitxml={{results}}/fuseki-connectors.xml",
        ),
    ),
    Suite(
        name="test-harness",
        component="connectors",
        tier="integration",
        description="Every connector, the decision check and the MCP gateway against the VeroMesh test harness"
        " (a simulated company, pinned in deploy/versions.env): its systems' APIs, scenarios and measures",
        env={"VEROMESH_REQUIRE_HARNESS": "1"},
        steps=(
            f"cd connectors && {PYTEST} tests/test_against_harness.py --junitxml={{results}}/test-harness.xml",
        ),
    ),
    Suite(
        name="perf-fuseki",
        component="service",
        tier="integration",
        needs=frozenset({"fuseki", "postgres"}),
        description="Performance on a real Fuseki: the small synthetic organization (about 2,000 people), timings only;"
        " two copies of the service on one Fuseki and PostgreSQL log, following each other's edits;"
        " and the lineage roll-up at 20,000 datasets",
        covers=("tests/perf",),
        steps=(
            "PYTHONPATH=service/src python tests/perf/bench.py --size small --store fuseki:{fuseki} --clear"
            " --out {results}/perf-fuseki-small.json",
            "PYTHONPATH=service/src python tests/perf/bench.py --size smoke --store fuseki:{fuseki} --clear"
            " --log {postgres} --copies 2 --throughput 4 --seconds 2 --edits-every 0.5"
            " --out {results}/perf-fuseki-two-copies.json",
            "PYTHONPATH=service/src python tests/perf/lineage_bench.py --datasets 20000 --systems 100 --org smoke"
            " --store fuseki:{fuseki} --clear --out {results}/perf-fuseki-lineage.json",
        ),
    ),
    Suite(
        name="decision-log",
        component="service",
        tier="integration",
        needs=frozenset({"postgres"}),
        description="Decision log on a real PostgreSQL: append-only triggers, hash chain, concurrent writers",
        env={"VEROMESH_TEST_DECISION_LOG": "{postgres}"},
        steps=(f"cd service && {PYTEST} tests/test_decisions.py --junitxml={{results}}/decision-log.xml",),
    ),
    Suite(
        name="images",
        component="deploy",
        tier="integration",
        where="host",
        needs=frozenset({"docker"}),
        description="Service and connectors images build and start",
        steps=(
            "docker build -q -f service/Dockerfile -t veromesh/service:test . >/dev/null",
            "docker run --rm veromesh/service:test python -c 'import veromesh.api'",
            "docker run --rm veromesh/service:test ls /app/licenses/LICENSE /app/licenses/THIRD_PARTY_LICENSES.md",
            "docker build -q -t veromesh/connectors:test connectors >/dev/null",
            "docker run --rm veromesh/connectors:test --version",
        ),
    ),
    Suite(
        name="fuseki-replication",
        component="deploy",
        tier="integration",
        where="host",
        needs=frozenset({"docker"}),
        description="Fuseki writer module (publishes commits to Kafka): compiles and passes its tests in the image build",
        steps=(
            "source deploy/versions.env && log={results}/fuseki-replication-build.log"
            " && { docker build --progress=plain --target build"
            ' --build-arg JENA_VERSION="$JENA_VERSION" --build-arg FUSEKI_KAFKA_VERSION="$FUSEKI_KAFKA_VERSION"'
            ' -t veromesh/fuseki-build:test deploy/fuseki >"$log" 2>&1'
            " || { grep -E 'Tests run:|FAIL|<<<|expected|Exception|ERROR. ' \"$log\" | head -100; exit 1; }; }"
            " && { grep -E 'Tests run:.*Fail' \"$log\" | tail -1"
            " || echo 'unchanged since an earlier build of the same sources, whose tests passed'; }",
        ),
    ),
    Suite(
        name="backup",
        component="deploy",
        tier="integration",
        where="host",
        needs=frozenset({"docker", "fuseki", "postgres"}),
        description="Backup image: encrypted backup and restore of a real Fuseki and PostgreSQL, retention, refusals",
        steps=(
            "docker build -q -t veromesh/backup:test deploy/backup >/dev/null",
            "mkdir -p {results}/backup && python3 tests/backup/schema.py >{results}/backup/schema.sql",
            "docker run --rm --network veromesh-test --entrypoint sh"
            " -v $PWD/tests/backup:/tests:ro -v {results}/backup:/schema:ro"
            " -e FUSEKI_URL=http://veromesh-test-fuseki:3030/veromesh"
            " -e DECISION_LOG_URL=postgresql://veromesh:test-only@veromesh-test-postgres:5432/decisions"
            " -e SCHEMA_SQL=/schema/schema.sql veromesh/backup:test /tests/backup_test.sh",
        ),
        covers=("tests/backup",),
    ),
    Suite(
        name="datahub-frontend",
        component="branding",
        tier="integration",
        where="host",
        needs=frozenset({"docker"}),
        description="VeroMesh-branded DataHub frontend image builds with the theme and logos in place",
        steps=("branding/datahub/build.sh", "branding/datahub/verify_image.sh"),
    ),
    Suite(
        name="k8s",
        component="deploy",
        tier="integration",
        where="host",
        needs=frozenset({"docker", "kind"}),
        description="Helm chart in a throwaway kind cluster with Kafka and PostgreSQL: helm test, example load, replicas match the writer, reads while the writer restarts, replica rebuild, NetworkPolicy, encrypted backup and restore",
        steps=("tests/k8s/kind_smoke.sh {results}",),
    ),
    Suite(
        name="perf",
        component="service",
        tier="quick",
        description="Performance smoke: a synthetic organization (2 domains, about 200 people), and the lineage"
        " roll-up at 2,000 datasets, timings within budget (tests/perf/targets.json)",
        steps=(
            "PYTHONPATH=service/src python tests/perf/bench.py --size smoke --check"
            " --out {results}/perf-smoke.json",
            "PYTHONPATH=service/src python tests/perf/lineage_bench.py --datasets 2000 --systems 40 --check"
            " --out {results}/perf-lineage-smoke.json",
        ),
        covers=("tests/perf",),
    ),
    Suite(
        name="k8s-mesh",
        component="deploy",
        tier="integration",
        where="host",
        needs=frozenset({"docker", "kind"}),
        description="Encryption in transit in kind: OpenBao as the CA, cert-manager and istio-csr, Istio ambient; mutual TLS only, Fuseki by identity, backups through the mesh (needs internet)",
        steps=("tests/k8s/mesh_smoke.sh {results}",),
    ),
    # ------------------------------------------------------------------ build
    Suite(
        name="datahub-model",
        component="datahub-model",
        tier="build",
        where="host",
        needs=frozenset({"jdk25-or-docker"}),
        description="Custom DataHub aspect compiles inside DataHub's Gradle build (JDK 25 or Docker)",
        steps=("datahub-model/build.sh", "ls datahub-model/dist/*.zip"),
    ),
    # ------------------------------------------------------------------ e2e
    Suite(
        name="e2e",
        component="stack",
        tier="e2e",
        needs=frozenset({"stack"}),
        description="Running stack: health, ontology + glossary, bindings in Fuseki and DataHub, model load via connector",
        env={
            "VEROMESH_E2E_API": "{api}",
            "VEROMESH_E2E_GMS": "{gms}",
            "VEROMESH_E2E_FUSEKI": "{fuseki_stack}",
            "VEROMESH_E2E_TOKEN_FILE": "{token_file}",
            "VEROMESH_E2E_FRONTEND": "{frontend}",
        },
        steps=(f"{PYTEST} tests/e2e --junitxml={{results}}/e2e.xml",),
        covers=("tests/e2e",),
    ),
    Suite(
        name="stack-scripts",
        component="stack",
        tier="e2e",
        where="host",
        needs=frozenset({"stack", "docker"}),
        description="Developer scripts work against the stack: load-examples.sh, veromesh-connect.sh",
        steps=(
            "scripts/load-examples.sh",
            "scripts/veromesh-connect.sh sources",
            "scripts/veromesh-connect.sh runs --limit 5",
        ),
    ),
    Suite(
        name="persistence",
        component="stack",
        tier="e2e",
        where="host",
        needs=frozenset({"stack", "docker"}),
        description="Model data survives a Fuseki restart",
        steps=("tests/e2e/fuseki_restart.sh",),
    ),
]
