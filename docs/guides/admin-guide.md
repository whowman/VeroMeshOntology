---
title: VeroMesh Ontology — Administrator Guide
---

<!--
Source of the Word copy: scripts/guides/build_docx.py builds admin-guide.docx from this file
in CI. Edit here, never in Word. Sections marked "To write" are still skeleton.
-->

# About this guide

This guide is for the people who install and run VeroMesh in their own environment: platform engineers, identity administrators and the team that owns the data platform. It covers installing, signing in, connecting source systems, keeping the service healthy and recovering it.

For the people who use VeroMesh day to day (stewards, owners, agent builders), see the **User Guide**.

| You want to | Go to |
| --- | --- |
| Install VeroMesh for the first time | [Planning](#planning-an-installation), then [Installing with Helm](#installing-with-helm) |
| Connect your identity provider | [Sign-in and access](#sign-in-and-access) |
| Load people and systems from Workday, Entra ID or a workbook | [Connecting source systems](#connecting-source-systems) |
| Restore after a failure | [Backup and restore](#backup-and-restore) |
| Find out why something is wrong | [Monitoring and troubleshooting](#monitoring-and-troubleshooting) |

# What you are installing

VeroMesh keeps a model of how your organization works (objectives, capabilities, processes, roles, people, authorities, systems, data products, data elements and AI agents) and answers one question for AI agents before they act: *is this action allowed, for whom, and on whose authority?*

| Component | What it does | Runs as |
| --- | --- | --- |
| VeroMesh service | REST API, MCP server, steward screen, validation, the decision check | `api` Deployment |
| Model store (Apache Jena Fuseki, TDB2) | Source graphs, provenance and the effective model | `fuseki` StatefulSet; optionally a writer and read replicas over Kafka |
| Decision log (PostgreSQL) | Every decision and attestation on a hash chain | Your PostgreSQL, or the bundled one |
| Connectors | Read source systems and submit changesets through the API | `veromesh-connect` jobs or CronJobs |
| DataHub (optional) | Catalog integration: glossary, data products, ownership | Your DataHub |

To write: a one-page picture of the components and the network flows between them.

# Planning an installation

## Sizing

Choose a tier from the number of people and systems in the model. The figures below are the measured targets from the load tests (`docs/testing.md`).

To write: the tier table (people, triples, memory, disk, replicas) from `tests/perf/targets.json`, including the 500,000-person run.

## Network

- Inbound: HTTPS to the API from users' browsers, agents and connectors.
- Outbound: your identity provider (OIDC discovery and keys), your source systems' APIs, DataHub if used, and the usage-report mailbox if used.
- Inside the cluster: the API to Fuseki and PostgreSQL only. The chart's NetworkPolicy enforces this.

## Before you start

- A Kubernetes cluster (1.28 or later) and Helm 3.
- An OIDC identity provider (Microsoft Entra ID, Keycloak, Okta and so on) where you can register two applications.
- A PostgreSQL database for the decision log, or use the bundled one.
- The licence file from VeroMesh.

# Installing with Helm

To write: step by step, with the minimum `values.yaml`, from `deploy/helm/README.md`.

1. Create the namespace and the secrets (OIDC client, decision-log database, licence).
2. Install the chart.
3. Wait for `/health` to report `planner: ready`. On a large model the service builds its planner state in the background after it starts; until then the first decision check is slower.
4. Register your sources and run the first connector loads.

# Sign-in and access

## Identity provider

VeroMesh validates OIDC access tokens. Set `VEROMESH_OIDC_ISSUER`, `VEROMESH_OIDC_AUDIENCE` (and `VEROMESH_OIDC_JWKS_URL` if discovery is not available), and `VEROMESH_OIDC_UI_CLIENT_ID` for the steward screen.

To write: Entra ID app registrations step by step (API app with app roles, UI app, connector client), and the Keycloak equivalent.

## Roles

| Role | Can |
| --- | --- |
| `reader` | Read the model, run impact queries |
| `agent` | Read, and ask for decisions (the decision check) |
| `connector` | Read, and submit changesets |
| `steward` | Read, attest and correct, review conflicts and the attestation queue, verify the decision log |
| `admin` | Everything, including registering sources and rebuilding the effective model |

Anyone who may read the model can save their own *aspects* (named queries of the Model map); only an administrator can share one with everyone, or change or remove a shared one, and each such change is on the decision log (setting `graph-aspects`). A shared aspect on a field withheld from someone (Need to know, below) is listed for them but not run.

Roles come from the token's roles claim (`VEROMESH_OIDC_ROLES_CLAIM`, with an optional prefix `VEROMESH_OIDC_ROLE_PREFIX`). The signed-in person is matched to a person in the model by `VEROMESH_PERSON_MATCH_FIELD` (email by default).

## Need to know

Readers and agents see who fills which role, but not people's personal details: by default a person's email, employee ID and reporting line are withheld from them and named under `withheld`. Stewards, connectors and administrators see everything. Each organization decides what else is withheld, on **Administration > Governance** (*Need to know*): the People fields readers do not see, and, unless agents see the same as readers, a different list for agents (for example names shown to readers but not to agents). Each change is on the decision log.

The starting values can be set at install: `VEROMESH_PERSONAL_FIELDS` and `VEROMESH_AGENT_PERSONAL_FIELDS` (Helm `api.needToKnow.personalFields` and `agentPersonalFields`). Roles filled always stay answerable, so the decision check and the steward screen work either way. `GET /api/v1/schema` marks the fields withheld from the caller as `personal`.

### Encryption of personal fields

Need to know decides who sees people's email and employee ID; field-level encryption also keeps them unreadable to anyone who reads the database or a backup without the key. Set `api.fieldEncryption.provider` to `local` (the chart makes and keeps a wrapping key in a Secret), `openbao` or `azure-keyvault`, and `api.fieldEncryption.fields` to the fields to encrypt (default `people.email,people.employeeId`). On an install that already holds data, call `POST /api/v1/admin/field-encryption/seal-existing` once after the upgrade, then take a new backup. Keep the wrapping key: without it no backup can be read. Rotation and the rest: [docs/encryption.md](../encryption.md).

## AI agents

Each agent signs in with its own client ID, recorded on the agent in the model (`signInClientId`). An agent can only act within the use cases approved for it and the authority of the person it acts for.

The decision check alone is advisory. To enforce it, give the agent no credentials of its own for the systems it acts on: register each system's MCP server as a gateway target (`PUT /api/v1/gateway/settings`, its token in the Secret named by `api.gateway.existingSecret`) and point the agent at `/gateway/mcp`. Each consequential tool is mapped to a VeroMesh action; a call reaches the system only once it is allowed, and one that needs the owners waits until they approve. Set it up on **Administration > Gateway**: add each system's MCP server, then choose for each of its tools whether it is not offered, read-only, or checked, and for a checked tool the VeroMesh action it takes and which arguments carry the amount, currency, person and note. See `docs/gateway.md`.

# Licence and usage reports

To write: installing the licence file (`VEROMESH_LICENCE`), what the usage report contains, how it is signed, and how to send it (`VEROMESH_USAGE_*`). See `docs/licensing.md`.

# Connecting source systems

## Sources and precedence

Every fact comes from a named **source**. Register each source once with a category (`hr`, `iam`, `cmdb`, `erp`, `catalog`, `governance`, `ea`, `spreadsheet`), an owner role and a description:

```bash
curl -X PUT https://veromesh.example.com/api/v1/sources/workday \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"category": "hr", "ownerRole": "HRISLead", "description": "Workday HCM workers"}'
```

When two sources disagree, the category decides which value wins in the effective model; the disagreement is listed as a conflict. See `docs/provenance.md`.

## Connectors

| Connector | Reads | Source category |
| --- | --- | --- |
| Spreadsheet | The VeroMesh workbook | `spreadsheet` |
| CSV | Exports, one file per type or with a mapping file | any |
| Workday | Workers, positions and managers (Reports as a Service or REST), and worker changes | `hr` |
| Microsoft Entra ID | Users and managers, role groups and AI agents' service principals (Microsoft Graph), and user changes (delta) | `iam` |
| Workday Goals | Organization goals as objectives, with their owners and cascade | `hr` |
| Oracle ERP Cloud | Approval limits and user accounts | `erp` |
| ServiceNow CMDB | Applications, their owners and users | `cmdb` |
| ServiceNow Enterprise Architecture, SAP LeanIX | The business capability map and its owners | `ea` |
| HaloITSM | Assets, their owners and agents | `cmdb` |
| dbt | Models as data products, owners, sensitivity, lineage, the KPIs its metrics compute, and every column with its tags | `catalog` |
| Databricks Unity Catalog | Tables as data products, owners and stewards, sensitivity, lineage, and every column with its tags | `catalog` |

To write: credentials each connector needs in the source system (Workday API client and integration system user; Entra ID application permissions `User.Read.All`, `GroupMember.Read.All`, `Application.Read.All`), running them as CronJobs, and what to do when a run reports problems. See `docs/connectors.md`.

# Governance settings

The rules VeroMesh governs by are set on **Administration > Governance**. Each change goes on the decision log with what it was before, and every copy of VeroMesh applies it within a few seconds, without a restart. Until an administrator changes them, they are as the install set them (the `VEROMESH_*` settings in `service/README.md`).

- **The decision check:** whether an agent with no approved AI use case for the action is refused (turn this on once the governance board's use cases are loaded), and whether an action with no mapped impact consults the owners of its process or is allowed. Whether the facts behind an agent's authority must be attested is shown but not set here: it is off only on installs for demonstrations on unreviewed data (`VEROMESH_DECISION_REQUIRES_ATTESTED`).
- **Need to know:** see *Need to know* above.
- **Query logging:** whose reads go on the decision log: agents' (the default, with the purpose they state), everyone's, or none.
- **Time zone:** the calendar people reason in: validity dates, per-day limits, measures periods and the usage report's month.
- **Owners' attestations:** the business days owners have to object to what a steward recorded for them in a meeting (default five; more than the reminder on Notices), how many days owners are told of a decision waiting for them (default 14), and how often each kind of fact must be attested again before the decision check stops relying on it (authorities and co-approvals 90 days; people, roles and who owns or stewards something 180; AI use cases and everything else 365). **Owners' rules as shipped** fills in the defaults.

# Model map colours

The steward screen's Model map colours each entity type, the border that shows whether an entity's facts are attested, and its background, arrows and text. It starts in VeroMesh's palette. Change any of them on **Administration > Model map** (colour pickers; **Back to VeroMesh's palette** undoes every change). Each type also has its own shape, so the map stays readable for people who do not tell colours apart. Every change is on the decision log. Over the API: `GET`/`PUT /api/v1/graph/palette`.

The same page sets **importance**, the size of each planet in the galaxy. By default it is what depends on the entity: how many references point at it. For each type you can choose instead references of one kind (People: *Reports to*, a person's span of control) or one of its own fields (Systems: *Criticality*, low to critical), and mix that rule with what depends on it with the slider (100% is the rule alone). **Entities per solar system** sets how many stars there are: the most important entities, one per that many entities. **Back to what depends on it** undoes every change. Each change is on the decision log, and the galaxy is laid out again the next time it is opened. Over the API: `GET`/`PUT /api/v1/graph/importance`.

It also sets **attestation confidence**, how close each planet orbits the organization in the solar view (closer is more confident). Confidence mixes the attestation of the entity's facts (a score per status: attested 1, unconfirmed 0.4, expired 0.25, disputed 0) and the fidelity of the sources they come from (high 1, medium 0.7, low 0.4; each source's fidelity is measured over the last 90 days, or declared when the source is registered; the steward screen's **Sources** tab shows it), weighted 60% and 40%. Each finding that names the entity takes 0.1 off, at most 0.5. These defaults were confirmed by Rich Sisco on 3 December 2026. The steward sees it as high (0.85 and up), good (0.65), moderate (0.45) or low confidence. Change any score or weight; **Back to VeroMesh's defaults** undoes every change. Each change is on the decision log, and the map is laid out again the next time it is opened. Over the API: `GET`/`PUT /api/v1/graph/confidence`.

# Change routing

A proposed change to a data product (steward screen, Changes) consults the owners certain to be affected when it is breaking, and informs the rest; a change that breaks nothing informs everyone. Two rules change that, each on the decision log (setting `change-routing`; `GET`/`PUT /api/v1/changes/settings`): `consultLikely` consults those only likely to be affected by a breaking change too, and `consultNonBreaking` consults on every change. Notices go by the channels set for decisions (Administration > Notices).

# The AI model

*Administration > AI model* sets the language model VeroMesh may use. VeroMesh ships no model and picks none: give the address of your own endpoint that speaks the OpenAI-compatible API (a private AI gateway such as Iterate.ai AgentWatch or Azure OpenAI, or an inference server in your network such as Iterate.ai Lifeboat, vLLM or Ollama) and the model's name, tick *On* and save. The key, if the endpoint needs one, comes from the install's secrets (`api.ai.existingSecret` in the Helm chart), never from the page. *Check connection* lists what the endpoint offers and has the model answer a one-word question. Nothing in VeroMesh calls the model yet: reading documents is still done by rules.

Each model is shown with its developer, their country, its licence and how VeroMesh regards it: *VeroMesh reference* (OpenAI gpt-oss and IBM Granite: what VeroMesh is built and tested on, and would deploy), *Allowed*, *Read its licence* (Llama, Gemma: terms of their own), *Developer based in China* (Qwen, DeepSeek, GLM, Kimi and others) or *Origin unknown*. A model from a developer based in China may be used: VeroMesh shows a warning, asks you to confirm, and records the choice and the warning on the decision log (setting `ai-model`). A fine-tune that names its base model is placed by that base. A gateway can rename models, so your gateway's own allowlist and procurement remain the controls. More in `docs/ai.md`.

# Importing an ontology, vocabulary or capability map

An organization often already holds part of its model in W3C standards: an enterprise ontology in OWL, a capability map or taxonomy in SKOS. Load it on **Administration > Import** (uploads are for administrators): choose the file (Turtle, JSON-LD, RDF/XML or N-Triples), name the source its facts will carry, and, if it holds a SKOS concept scheme, what its concepts are (business capabilities, objectives or processes; each under its broader concept). **Preview** shows what would come in and what does not fit; **Load and check** loads what fits as a changeset and checks it against the whole model; **Commit** puts it in the model, each fact unconfirmed until its owner attests it. Individuals of the model's classes come in, and so do individuals of the organization's own classes declared a kind of them (`rdfs:subClassOf` or `owl:equivalentClass`, such as their Application as a kind of System). Other classes, properties the model does not have, and SKOS concepts with no type chosen are listed, not loaded, for a steward to place. A connector can do the same over the API (`POST /api/v1/import/standards`). The whole model goes out the same way from the steward screen's Model map (Download).

## Documents

The same tab reads documents for candidate facts: KPI registers, capability lists, spreadsheets and Word documents (.xlsx, .csv, .docx, .md, .txt). Tables (every sheet of a workbook, every table in a Word document, Markdown tables) and "Field: value" lines (*KPI: Duplicate payment rate*, *Owner: Accounts payable manager*) are placed against the model's types by their title and headings, and each candidate gets a fit from 0 to 100 with notes: headings the model does not have, names that are nothing in the model, values outside a field's list, missing required fields, and whether it updates an entity already held (matched by name or ID). Tick what to propose (a fit of 50 or more is ticked for you), **Load the ticked and check**, then **Commit**. The facts come in as the document source's claims: documents get a source of their own in the `document` category, which ranks below every system of record and the workbook, so a document never outweighs them, and like any source's facts they wait for their owners' attestation. Reading is rule-based and stays inside the install; nothing is sent to an outside service. People's details and authorities are not read from documents. Over the API: `POST /api/v1/import/documents` (administrators and connectors).

## Data contracts

The same tab loads data contracts in the Open Data Contract Standard (ODCS v3, YAML or JSON): what a data product promises its consumers, field by field. Give the contract file, the data product it is for (by ID; or leave it to the contract's own `dataProduct`, a name or catalog URN) and a source name (a new one is registered with the catalog), then Preview, Load and check, and Commit. Each field is bound to the business data element it carries, in this order: a custom property `dataElement` naming the element, an authoritative definition (`businessDefinition`) or a tag that is one of the element's catalog terms, or the field's `businessName` matching the element's name. The preview shows each field's binding and problems. Once committed, three kinds of finding go to the contract's owner, else the data product's: a field classified below the sensitivity of the element it carries (high), one carrying an element the product does not list among those it contains (medium), and one bound to nothing (info). A later version of the same contract (the same ODCS `id`) updates it. Connectors can send contracts to `POST /api/v1/import/contracts`.

# Notices to owners

When a steward records in a meeting what owners confirmed (User Guide, *Attesting in meetings*), each owner is told what was recorded and until when they may object, with one reminder. Set it up on **Administration > Notices**:

- **Tell owners by:** email; Teams, or email when Teams cannot reach them; Teams only; or nobody (the steward screen only).
- **Notices show:** the values recorded, or only which facts. Personal details (an email, an employee ID, a reporting line) are never shown.
- **Reminder:** none, or after one to four business days (default three).
- **Decisions waiting for owners:** when an agent's action needs an owner's approval (above a materiality threshold or the agent's limit, or a tool call the MCP gateway holds), each person filling a consulted role is told what the agent asks, for whom and why they are asked. In Teams the card has **Approve** and **Reject**; by email it links to the steward screen. Set to "Steward screen only" to turn this off.

Email goes through the mail adapter set on Administration > Usage, to each person's email in the model. Links in notices go to `VEROMESH_PUBLIC_URL` (Helm `api.publicUrl`). Teams needs a bot registered in your Microsoft tenant (a free Azure Bot registration, whatever cloud VeroMesh runs on) and the VeroMesh app installed for owners by a Teams administrator: see `deploy/teams/README.md`. Every notice sent is on the decision log; a notice that cannot be sent is retried every hour, and the Meetings tab says why. Decision notices are sent straight after the decision and cover decisions of the last 14 days (Administration > Governance).

# Replicas and failover

To write: the replicated store (one writer, read replicas fed through Kafka), `read_fallback`, the measured lag and failover times, and rebuilding a replica.

# Backup and restore

To write: what is backed up (Fuseki datasets, the decision log), the backup CronJob in the chart, `scripts/veromesh-backup.sh`, and a tested restore procedure.

# Security

- **In transit:** TLS everywhere; connectors trust a private CA with `VEROMESH_CA_BUNDLE`.
- **At rest:** encrypted volumes for Fuseki and PostgreSQL (your storage class).
- **Audit:** every decision and attestation is appended to a hash chain in the decision log. Stewards can check it at any time: `GET /api/v1/decisions/verify` and `GET /api/v1/attestations/verify` report entries that were altered, missing or never recorded.
- **Personal data:** which fields hold personal data, and how they are handled in exports and logs.

To write: secrets handling and rotation, and the penetration-test summary once available.

# Upgrades

To write: version policy, reading the release notes, the upgrade with Helm, migrations of the store and the decision log, and rolling back.

# Monitoring and troubleshooting

## Health

`GET /health` reports the store, the decision log and the planner (`not started`, `warming`, `ready`, `not warmed`).

## Common problems

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| Every call answers 401 after an upgrade | The API's audience or issuer changed, or a list of audiences was split by `helm --set` at its comma | Check `api.auth`; escape commas in `--set` (`\,`) or use a values file |
| A connector run is refused with 409 | Another run of the same source is still committing | Wait for it, then run again |
| Validation violations after a load | Rows that break the model's rules | The run lists each one with its sheet or record; fix at the source and load again |
| The first decision after a start is slow | The planner state is still being built | `/health` shows `planner: warming` until `ready` |
| A replica is behind | It is rebuilding after a large load | It follows within seconds once the load commits; see Replicas and failover |
| Owners are not told of recorded attestations | No channel reaches them: no mail adapter, no email in the model, or the Teams app not installed for them | The Meetings tab says why for each; fix it and the hourly run sends it |
| A pod stays in `ImagePullBackOff` after its image was fixed | A StatefulSet does not replace a pod stuck pulling | Delete the pod; it is recreated with the fixed image |

The dev install on Azure lists every problem met on its first install and where each is now handled: `deploy/azure/README.md`.

# Configuration reference

To write: every `VEROMESH_*` setting with its default, from `service/README.md`, and the chart values that set it.
