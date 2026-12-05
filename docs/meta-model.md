# Organizational meta-model v1

The meta-model defines the 12 entity types from the white paper and how they relate. Customers fill it with their own objectives, roles, people, authority, agents, data and systems; it ships with the product and changes only through review.

Files:
- `ontology/veromesh-org.ttl`: the model (OWL)
- `ontology/shapes/veromesh-org-shapes.ttl`: the validation rules (SHACL)
- `ontology/examples/org-procure-to-pay.ttl`: a worked example, one value stream at a fictional company
- `ontology/tests/test_shapes.py`: 24 tests; each breaks the example one way and checks the right rule fires

## The model at a glance

```mermaid
flowchart LR
  Policy["Policy / regulation"]:::intent
  Objective:::intent
  KPI:::intent
  Capability["Business capability"]:::intent
  Process:::intent
  Person:::people
  Role:::people
  Authority["Delegated authority"]:::people
  Agent["AI agent"]:::agents
  Action:::agents
  DataProduct["Data product"]:::agents
  System:::agents

  Capability -- serves --> Objective
  Objective -- "measured by" --> KPI
  Capability -- "realized by" --> Process
  Capability -- "supported by" --> System
  Person -- fills --> Role
  Role -- holds --> Authority
  Role -- owns --> KPI
  Policy -- bounds --> Authority
  Agent == "acts for" ==> Person
  Agent -- "holds (bounded subset)" --> Authority
  Authority -- covers --> Action
  Agent -- performs --> Action
  Action == "affects (impact map)" ==> KPI
  Capability -- "produces / consumes" --> DataProduct
  KPI -- "computed from" --> DataProduct
  DataProduct -- feeds --> DataProduct
  DataProduct -- "runs on" --> System
  Process -- "runs on" --> System
  System -- "sends data to (declared)" --> System

  classDef intent fill:#e8f1fb,stroke:#3b6fb6
  classDef people fill:#fdf1e3,stroke:#b9772a
  classDef agents fill:#eaf6ec,stroke:#3c8a4a
```

Blue: business intent. Orange: people and authority. Green: agents and data. Ownership is drawn once (Role owns KPI) to keep the picture readable; roles also own capabilities, processes, policies, data products, systems and data elements.

The two thick arrows make the model organizational rather than semantic: **acts for** (borrowed authority) and **affects** (impact routed to the KPI's owner).

## Entity types

| Type | What it is | Key facts recorded | Usual source |
| --- | --- | --- | --- |
| Objective | An outcome the organization intends | name, KPIs measuring it, owner role, level (enterprise, function, capability, process), parent objective, priority, objectives it supports and conflicts with | Strategy / OKR tools, goal-setting in the HR suite |
| KPI | A measure of progress toward objectives; used for routing, not as a target | definition, unit, one owning role, data products it is computed from; as a health measure: capabilities it shows the health of, health threshold, better when higher or lower, current value and date | Metrics layer, performance tools |
| Policy, Regulation | An internal rule or external law | name, jurisdiction, what it bounds | GRC / policy library |
| Business capability | What the organization can do | owner, objectives served, parent capability, processes, the applications that support it, data produced and consumed | Enterprise architecture tools |
| Process | A business process realizing a capability | owner, systems it runs on | Process repository |
| Person | A human filling roles; principal for agents | name, employee ID, email, roles, reporting line, department, cost centre, the systems they can access, nothing else | HR, identity |
| Role | A job role or position; ownership attaches here | name, who fills it, authority held, the systems anyone filling it needs | HR |
| Delegated authority | A grant to decide or act | holder, actions covered, capability scope, limit and currency (or a limit of another kind: percent, grade steps, headcount), scope over whom (reporting line, department, cost centre), co-approval tiers and approval chain steps, validity dates, delegated by (person, role or policy), parent grant | ERP approval matrix, HR business processes (Workday), credentialing, credit authority |
| AI agent | Software that acts for exactly one person | principal, authority held, actions performed, data consumed, system, sign-in client ID | Agent registry, identity provider |
| Action | A type of consequential action | process, KPIs and capabilities affected, materiality thresholds | Process owners |
| Data product | Governed, owned data with known producers and consumers | owner, system, lineage (feeds), elements, sensitivity, catalog URN | DataHub |
| System | An application or platform | business and technical owner, CMDB ID, criticality, lifecycle, regulatory scope, the systems it sends data to (declared flows), where the catalog finds its datasets (catalog platforms) and the flows the catalog's lineage shows | CMDB, DataHub lineage |
| System instance | One running instance of a system: its production, test or disaster-recovery environment | the system, environment, CMDB ID, technical owner, criticality, lifecycle, catalog platforms | CMDB, owners |
| Approved AI use case (governance) | A governance board's decision that an AI use may run. Outside the 12 core types: it records a board decision about agents, not a new kind of authority | approving board (a role), status (approved, conditional, suspended, retired), agents covered, actions allowed, approved on, review by, conditions | AI review board register or minutes (source category `governance`) |

Five supporting types: **Access exception** (a person's access to a system beyond what the roles they fill need, with its reason, who approved it and until when; added 3 December 2026, issue #150), **Impact** (attaches a materiality threshold to "action affects KPI"), **Co-approval** (a further sign-off above an amount or value, or a step of an approval chain: by a role, or by the manager or manager's manager of the person the action is about), **Business data element** (a business-level data item) and **Column binding** (a DataHub column holds a data element; one per column, kept per source so it can be attested or disputed like any fact).

**Decision criteria** (24 November 2026). Objectives form a cascade (parent objective, level) and carry a priority and the objectives they conflict with, so an agent knows which measure wins when two pull against each other and who settles it: the owner of the nearest common parent objective. KPIs with a health threshold show whether a capability is degraded. The decision check uses both (`service/README.md`, steps 7 and 8).

## Validation rules

**Violations** reject the data. **Warnings** accept it and report the gap; warnings drive the coverage measures.

| Rule | Severity |
| --- | --- |
| An agent acts for exactly one person | Violation |
| An agent's authority is a bounded subset of an authority its principal holds, directly or through a role | Violation |
| A bounded subset never exceeds its parent: limit, currency, actions, validity dates, capability scope, and it keeps every co-approval its parent requires | Violation |
| A co-approval names exactly one approver: a role or a relation; at most one amount | Violation |
| A limit kind other than amount has a limit value; a bounded subset limits the same kind as its parent, no more | Violation |
| An agent only performs actions one of its authorities covers | Violation |
| Each authority has exactly one holder and covers at least one action; a limit needs a currency; validity cannot end before it starts | Violation |
| Only role-relevant facts may be recorded about a person (closed shape: no performance data, no informal networks) | Violation |
| KPIs, capabilities and data products have at most one owning role | Violation |
| A critical data element has an owner, a steward and an authoritative source system | Violation |
| Sensitivity and data category use the controlled lists | Violation |
| A column binding names one data element and a DataHub schema field URN | Violation |
| A column is bound to more than one data element | Warning |
| A data element's catalog terms are DataHub glossary term or tag URNs | Violation |
| An approved AI use case names one approving board (a role), a status from the list and at least one agent; it allows only actions its agents perform; its review date is not before its approval date | Violation |
| Every impact with a threshold is also listed under "affects" | Violation |
| Whoever delegated an authority holds one covering the same actions (top-level grants come from a policy) | Warning |
| A co-approval above the authority's own limit never applies | Warning |
| Missing owner, KPI, definition, employee ID, unfilled role, action with no impact map, KPI not traced to data, system without owners | Warning |

## Choices made in this draft

1. **Facts carry their time and source outside the model.** When someone started in a role, and which system said so, are recorded by the provenance layer (one named graph per source). Only validity intrinsic to the thing itself, a delegation's dates, is modeled here. This keeps the model small and makes every fact traceable the same way.
2. **Ownership always points to a Role, never a Person.** It survives staff changes, and routing goes to whoever fills the role today.
3. **Action is a type, not an event.** "Approve supplier invoice" is in the model; each approval an agent made is in the decision log.
4. **Authority can be held by a Role, a Person or an Agent.** Most grants sit on roles; personal grants exist (e.g. clinical privileges); agents only ever hold bounded subsets.
5. **Materiality is per action and KPI pair.** The same action can be minor for one KPI and material for another.
6. **Standards are aligned, not imported.** Person is a FOAF and PROV Person, Role is a W3C ORG Role, AI agent is a PROV software agent, acts-for is a kind of PROV acted-on-behalf-of, and data product is a DCAT resource. Tools that understand those standards can read our data; nothing is fetched at runtime.
7. **Industry specifics are subclasses.** A clinical privilege or a credit limit becomes a subclass of Delegated authority in an extension pack; the decision protocol treats it like any other authority.

## Review decisions (4 November 2026)

| Question | Decision |
| --- | --- |
| Organizational units (departments, legal entities) | Deferred to a later version; v1 keeps the 12 core types |
| Approval chains (second approver above a limit) | In the model: an authority lists co-approval tiers (approver role and amount); agents' authorities must keep them |
| Who may delegate | Checked as a warning: a delegator should hold an authority covering the same actions; top-level grants are delegated by a policy |
| Formal reporting lines | Kept (W3C ORG "reports to"), for escalation when an owner cannot be reached |
| KPI targets | None; KPIs route impact to owners and are not targets for agents |
| Data contracts | Added in Phase 3 |

Still open: whether customers see this model named "organizational ontology" or "organizational context model" (the white paper's open question).

## System flows: observed and declared

A flow between two systems is **declared** when the CMDB records it (ServiceNow's *Sends data to::Receives data from*) or a system's owner does (`sendsDataTo`, the Systems sheet's "Sends data to systems"). It is **observed** when lineage shows it: a data product that feeds another carries data from every system the first runs on to every other system the second runs on, and the DataHub lineage connector rolls the catalog's own dataset lineage up to systems (`lineageFlowsTo`, each dataset placed on a system by the system's `catalogPlatform`). `GET /api/v1/flows` lists both, with the product pairs and sources behind each observed flow, and the systems lineage covers. Where they differ, a finding goes to the sending system's technical owner (or business owner):

| Finding | Severity | When |
| --- | --- | --- |
| `undeclared-flow` | medium | Lineage shows data moving between two systems and nothing declares the flow |
| `declared-flow-not-observed` | info | A declared flow between two systems lineage covers, with no lineage between them: the declaration may be stale. Systems lineage does not reach are not judged |
| `flow-with-retired-system` | medium | Lineage still shows data moving to or from a retired system |

A **system instance** (its production, test or disaster-recovery environment) has its own technical owner and catalog platforms, usually a platform and instance such as `oracle/fusion_prod`. Its datasets count as its system's: flows stay between systems, so data copied from production to test stays inside the ERP. Two different systems, or instances of two systems, claiming one platform stop the roll-up until one gives it up.

A system with catalog platforms (or an instance with some) counts as reached by lineage even with no flows, so a declared flow from or to it is judged. Where VeroMesh can reach DataHub, the service keeps the catalog's flows current itself: nightly, and soon after DataHub reports a lineage change (`GET /api/v1/catalog/lineage` says when it last ran and what it found; deploy/datahub-actions/README.md).

## Access beyond a person's roles

A person in a role has everything the role has (issue #150, 3 December 2026). A role records the systems anyone filling it needs (`vmo:needsAccessTo`); the identity system records what each person can actually access (`vmo:hasAccessTo`, and the identity system's word wins). What a person can access is shown in two parts: what comes with the roles they fill, and what goes beyond them (`GET /api/v1/people/{id}/access`, and on the Model map). Each system beyond a person's roles needs an **access exception** (`vmo:AccessException`: the system, the reason, the approving role, until when), recorded where access is granted (ranked: identity system, then workbook) and re-attested every 90 days. Access beyond the roles with no current exception (none, or one that has ended) is an `access-beyond-role` finding for the system's business owner. What a person's roles need that the identity system does not show them having is listed too, as access not yet granted.

## Data contracts

What a data product promises its consumers (Phase 3, 4 December 2026, a meta-model change). A **data contract** (`vmo:DataContract`) is one version of those promises for one data product (`vmo:contractFor`), with its version, its status (proposed, draft, active, deprecated, retired) and the ID of its Open Data Contract Standard document (`vmo:odcsId`), so the next version of the same document updates it. Its **contract fields** (`vmo:ContractField`, keyed `contract.object.property`) each carry a logical type, whether the field is required, a classification (the sensitivity scheme) and, above all, the **business data element** it carries (`vmo:carriesElement`): that binding is what lets a change to the contract be traced to the KPIs, capabilities and agents that depend on the element.

Contracts usually come from ODCS v3 documents (`POST /api/v1/import/contracts`, Administration > Import; `contracts.py`), each field bound by a custom property naming the element, an authoritative definition or tag that is one of the element's catalog terms, or its business name. They rank with the catalog (`catalog`, then the workbook), and the contract document is the record of what it promises (name, product, version, status; a field's name, type and whether it is required); a steward may bind a field to another element, and that correction wins. Three findings go to the contract's owner, else the data product's: `contract-less-sensitive` (high: a field classified below the element it carries), `contract-element-not-in-product` (medium: an element the product does not list among those it contains) and `contract-field-unbound` (info). A change to a contract's version, status or product, or to a field's type, required, element or classification, waits for the data product owner's attestation before it applies (the proposal step, docs/provenance.md; issue #145). Change impact from a data product marks each effect certain or likely: certain when every link on the way is attested and, for a change to given elements or contract fields, the dependent is known to hold them (issue #144).

## How systems relate to data

Which systems create, manage, consume or transform each business data element (5 December 2026, issue #146, a meta-model change). A system has four relationships to data elements: `vmo:createsElement` (where the data is first captured), `vmo:managesElement` (where it is maintained), `vmo:consumesElement` and `vmo:transformsElement`, filled from the Systems sheet's *Creates*, *Manages*, *Consumes* and *Transforms data elements* columns or a source such as the CMDB. They are stated facts, owned by the system's technical owner and attested like any other. Alongside them VeroMesh infers that a system **holds** an element when a column bound to the element is in one of the system's catalog datasets (its catalog platforms); an inferred hold is shown as such and never counts as attested.

Three findings go to the element's owner: `element-created-twice` (medium: more than one system says it creates it), `source-not-creator` (medium: the authoritative source neither creates nor manages it, while another system creates it) and `element-created-nowhere` (info: a critical element no system creates). A change to a data product that names its elements reaches the systems that use them: their technical owners are consulted or informed with the rest, certain once the system's statement is attested, likely while it is only stated or inferred. Read them at `GET /api/v1/data-elements/{id}/systems` and `GET /api/v1/systems/{id}/data-elements`.

## Inferred relationships

What VeroMesh works out from what is stated (issue #143). A **department** is not an entity: a person has one, and a role's department is the most common one among the people filling it. So a KPI's department is its owner role's, and a KPI's capability is the one it states (*health of capabilities*) or, failing that, the capability serving an objective the KPI measures, or a capability its owner role owns. The **KPI triangle** (`GET /api/v1/inferred/kpi-triangle`) lists each KPI with its department and capabilities, stated or inferred with how, and flags KPIs with a corner missing. Any entity's inferred relationships are at `GET /api/v1/inferred/{type}/{id}` and in the Model map's side panel under *Inferred*. Inferred relationships are shown, never written into the model and never attested; departments are withheld from callers not allowed to see people's departments.

## One system, however each source names it

The CMDB, the enterprise architecture tool, the ITSM and the catalog each know the systems, under their own IDs and slightly different names. VeroMesh keeps one system (`matching.py`, version 1, 1 December 2026):

- **When a source writes a system (or instance) VeroMesh does not hold**, it is the same as one already held when a decision says so (an alias), else when exactly one held system has the same **CMDB ID**, else when exactly one has the same **name**, compared normalized ("Oracle Fusion ERP application" is "ORACLE-FUSION ERP"; case, punctuation, "&" and words such as *system*, *application* or *platform* do not count). Only systems another source holds count: a source that writes two systems says they are two. The item takes the held system's ID, the changeset's references follow, and the match is kept as an alias, so the next load matches at once. The changeset's report lists each match.
- **Precedence** then decides each field: the `systems` domain (the CMDB decides names, owners, criticality and lifecycle; the EA tool, the catalog and the workbook are evidence), `declared-flows` (the CMDB decides; flows declared by the EA tool or an owner are combined with it), and `catalog-placement` (the catalog decides the observed flows; catalog platforms usually come from an owner).
- **Systems that may be the same** but did not match (similar names, or the same CMDB ID on two held systems) are a `possible-duplicate` finding for stewards, and are listed by `GET /api/v1/matching`. A steward decides with `POST /api/v1/matching/decisions`: **same** keeps one ID and rewrites every source that holds or names the other through a changeset of its own (checked, versioned and on the record like any load); the other ID becomes an alias. Attestations of the old ID's facts do not carry over. **Different** stops the pair being listed or matched.

Version 1 matches systems and system instances. People are matched by the connectors (employee ID, email); other types by ID.
