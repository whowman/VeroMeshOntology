# Keeping system flows current from DataHub

VeroMesh rolls DataHub's dataset lineage up to flows between systems (Phase 2, systems tracing; `service/src/veromesh/lineage.py`). It does so every night and, with this pipeline, soon after lineage changes in DataHub.

## 1. Turn on the roll-up in VeroMesh

Give each system whose datasets are in DataHub its **catalog platforms** (Systems sheet, "Catalog platforms": a platform such as `databricks`, or a platform and instance such as `oracle/fusion_prod`). Then, in **Administration > Lineage**:

1. **Run now**, and check what it found: the datasets placed on systems, the flows between systems, and the platforms no system claims.
2. Set it **On**, check the nightly time and the settle time, and save. It then runs nightly and after lineage changes. Every change there is on the decision log.

The same through the API: `POST /api/v1/catalog/lineage/run`, `PUT /api/v1/catalog/lineage/settings` with `{"enabled": true, "nightlyAt": "02:00", "settleSeconds": 120}` (administrators), and `GET /api/v1/catalog/lineage`.

VeroMesh reads DataHub with the connection it already has (`VEROMESH_DATAHUB_GMS_URL`, `VEROMESH_DATAHUB_TOKEN`). The same tab sets the **nightly run time** (default 02:00, the install's time zone) and the **settle time** (default 120 seconds: how long lineage must be quiet after a change before a roll-up, and at most ten times that after the first change). While the roll-up is off, the changes DataHub reports are accepted and ignored.

## 2. Run the pipeline in DataHub Actions

DataHub Actions reads DataHub's change stream (Kafka). The `datahub-actions` container that DataHub's Helm chart and quickstart already run can run this pipeline too:

1. Put `veromesh_lineage_action.py` where its Python finds it (a ConfigMap mounted on `PYTHONPATH`, or an image built on `acryldata/datahub-actions`).
2. Put `veromesh-lineage.yaml` in its pipelines directory (`/etc/datahub/actions/conf`).
3. Give it the environment: `VEROMESH_URL`, and for an install with sign-in, `VEROMESH_TOKEN_URL`, `VEROMESH_CLIENT_ID`, `VEROMESH_CLIENT_SECRET` and `VEROMESH_SCOPE` for an app registration with VeroMesh's **connector** role.

The action gathers changes to a dataset's `upstreamLineage` or `dataPlatformInstance` for ten seconds and sends them as one `POST /api/v1/catalog/lineage/changed`. A failed send is kept and retried.

Without the pipeline, the nightly roll-up still runs, and the `datahub-lineage` connector (docs/connectors.md) does the same roll-up from outside for installs where VeroMesh cannot reach DataHub.
