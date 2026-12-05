---
title: VeroMesh Ontology — User Guide
---

<!--
Source of the Word copy: scripts/guides/build_docx.py builds user-guide.docx from this file
in CI. Edit here, never in Word. Sections marked "To write" are still skeleton.
-->

# About this guide

This guide is for the people who keep the VeroMesh model right and the people who build on it:

- **Owners and stewards**, who confirm or correct what the model says about the things they own;
- **Model editors**, who maintain parts of the model in the workbook;
- **Agent builders**, who connect AI agents to VeroMesh so they check before they act.

Installing and running VeroMesh is covered in the **Administrator Guide**.

# Concepts

## The model

The model describes how your organization works, in terms an AI agent can check:

| Kind | Examples | What it answers |
| --- | --- | --- |
| Objectives and KPIs | Reduce days payable outstanding; DPO | What the organization is trying to achieve, and how it is measured |
| Capabilities and processes | Procure to pay; approve an invoice | What the organization does, and how |
| Roles and people | AP manager; who fills it, who they report to | Who is accountable |
| Authorities | Approve invoices up to 25,000 USD | Who may decide what, up to what limit, until when |
| Policies and regulations | Delegation of authority policy | The rules authorities sit within |
| Systems, data products and data elements | ERP; invoices; invoice amount | Where the work and its data live, and who owns them |
| Agents and AI use cases | An invoice assistant; approved to draft approvals | What each agent may do, and for whom |

To write: one worked example (an agent asking to approve an invoice) traced through the model.

## Seeing the model: the Model map

The steward screen's **Model map** tab draws the model, in five views:

- **Solar** (the view it opens on) starts with the **types**: the organization is the sun and each kind of entity (Systems, People, KPIs and so on) a planet, sized by how many entities it has. Click a type to see all of its entities round a sun of that type, the closer the more confident; click one of them to put it at the centre with what it is related to around it. The trail above the map (The organization › Systems › Payment system) goes back a step, and *Reset* returns to the types. Click the organization itself to see every entity at once: the organization is the sun and every entity a planet in orbit. Its colour is its kind and its size its importance. How close it orbits is its **attestation confidence**: how much of what is held about it is attested by its owner, from sources of good fidelity, with no findings naming it. The rings mark high, good, moderate and low confidence, and each kind of entity has its own sector of the sky. Click a planet for its details on the right, including its confidence and what it is made of; what is not connected to it fades. **Right-click** a planet (or *Put at the centre*) to make it the sun, with what it is related to in orbit and a line to each; **Steps** sets how far out. Each centre you visit is added to the trail above the map; click one to go back. **Solar in 3D** puts the planets on spheres round the sun, closer still meaning more confident and each kind in its own band of the sky, to fly around (drag to turn, scroll to zoom, right-drag to move).
- **Galaxy:** every entity as a planet. Its colour is its kind and its size its importance (by default how much depends on it: the people who report to someone, the capabilities a system supports). Entities gather in solar systems around the most important ones, each system named after its star, which wears a ring. A halo shows whether the entity's facts are attested (green), unconfirmed (amber), or disputed or expired (red); a moon, that findings name it. Drag to move and scroll to zoom: names appear as you get close. Click a planet to see its details and its references on the right, with a line to each; click a reference to fly there. **Find** flies to an entity by name.
- **Galaxy in 3D:** the same galaxy to fly around: drag to turn, scroll to zoom, right-drag to move. In either galaxy, right-click a planet to see it at the centre of the solar view (in 3D from the 3D galaxy).

- **Model:** each kind of entity, with how many are held, and an arrow for each way one kind refers to another (hover an arrow for its name and count). Click a kind to see it; *Show one of these and its neighbours* opens the entity view.
- **Entity:** one entity and what it is connected to, a chosen number of steps out. Each kind of entity has its own colour and shape. The border shows whether its facts are attested (green), unconfirmed (amber), or disputed or expired (red); ⚠ and a number count the findings that name it; +n means it has neighbours not shown yet: double-click it to open them. Click any entity to see its details on the right, and *Centre the map here* (or right-click it) to start again from it. In the model view, right-click a kind to see only that kind in the solar view.

In every view: **Types** shows only the kinds you choose (with a planet at the centre, only what it is related to of those kinds); clicking an entity fades what is not connected to it; **Reset** goes back to the start (the whole organization in the solar view, no filters, nothing selected). **Query…** shows only the entities that match conditions you set: a name, a value of one of their fields, their attestation, a range of confidence, with or without findings, or within the chosen steps of the planet at the centre. Hover any field for what it means. You can only search by fields you are allowed to see. **Put the matches at the centre** turns the matches into an *aspect*, such as all critical systems or everything a team owns: the sun takes the query's name, the matches ring it, and everything related to any of them within the chosen steps orbits outside, each joined to the member it relates to; the side panel lists the members. The type filters chose the matches; once they are at the centre, the type filters choose which related entities show. Above 2,000 matches, the members fold into the sun and only what they relate to is drawn.

**Saved aspects.** *Save as aspect* in the query panel keeps the query under a name, and **Aspects** on the toolbar opens it again in one click. What is saved is the query, not a list of entities, so a system marked critical tomorrow is in "Critical systems" the next time it is opened. Your own aspects are seen only by you. An administrator can share an aspect with everyone who may read the model; shared aspects are listed first, and only an administrator can change or remove one (each change is on the decision log). An open aspect has *Copy link*, which gives a link that opens the Model map centred on it, for a message or a document. An aspect whose query searches a personal field you may not see is listed for you but cannot be opened.

**Group by.** Choose *Group by* in View, then the kind of entity and the field: one solar system appears for each value, such as systems by criticality, policies by status, or KPIs by owner role. **Department** groups anything with an owner role by the department of the people who fill that role (the most common one when they differ), and people by their own department. Each sun shows only its own members, and a line between two suns counts how often members of one refer to members of the other. Entities with no value go in *Unassigned*: a gap worth closing. Click a sun for its members; right-click it (or *Put at the centre*) to make the group an aspect, with what its members relate to in orbit. At most 200 groups are drawn; the rest are gathered into *Other*. Grouping by department is an inference, and labelled as one.

**Inferred.** An entity's side panel ends with what VeroMesh infers about it, each with how: a KPI's department (its owner role's) and the capability it measures (through an objective it measures, when the KPI does not say), any owned entity's department, and the systems whose catalog datasets hold a data element. Inferred relationships are never written into the model and never count as attested; to make one a fact, state it in the workbook or its source.

Right after a change to the model the galaxy shows the layout from before it, says so, and swaps in the new one by itself once it is ready. **Download** saves what is on the map for Cytoscape desktop, yEd or Gephi. For other tools (an ontology editor such as Protégé, a triple store, a knowledge graph), **Download** also saves the whole model in W3C standards: OWL 2 / RDF in Turtle, JSON-LD or RDF/XML (`/api/v1/export/model`), and its vocabulary, including the capability map, as SKOS (`/api/v1/export/vocabulary`). An ontology, vocabulary or capability map the organization already holds comes in the other way, uploaded by an administrator on **Administration > Import** (or by a connector, `POST /api/v1/import/standards`): what fits the meta-model's types becomes a changeset to validate and commit like any source, and what does not is listed for a steward to place. You see, and download, only what you are allowed to see: people's personal details, and the reporting lines held in them, are left out unless you have the need.

## Sources, the effective model and conflicts

Every fact comes from a **source** (Workday, Entra ID, the CMDB, a workbook, a steward's correction). When sources disagree, precedence decides which value VeroMesh uses (the **effective model**) and the disagreement is listed as a **conflict** for the owner to resolve. Nothing is silently overwritten, and the model can be read as it stood on any past date.

## Attestation

Owners confirm (**attest**) that what the model says about their entities is right, or **dispute** it with a correction. Attestations expire and must be renewed. Each one is recorded on the decision log's hash chain, so it cannot be changed afterwards without it showing.

## Attesting in meetings

Owners do not have to visit a screen. In a meeting they already hold (a monthly review, a governance board), a **steward** records what each owner confirmed:

1. **Before the meeting**, on the steward screen's **Meetings** tab: create the meeting (name, date, a link to its minutes or recording), choose who attends, and press **Pre-read**: for each person, the facts waiting for them in the roles they fill.
2. **In the meeting**, tick what each owner confirmed and press **Record what was confirmed**. Each attestation is the owner's, with who recorded it and the meeting beside it. It counts at once.
3. **Afterwards**, the owner is told by email or by a card in Teams: what was recorded, by whom, in which meeting, and until when they may object (five business days unless your administrator set another number). One reminder follows after three business days if they have not answered.
4. **The owner confirms or objects**, in Teams, or on the steward screen under *Waiting for you*, *Recorded for you in meetings*. Objecting is an ordinary dispute. When the window closes, what was not objected to **stands**.

The Meetings tab shows, for each recorded fact, how its owner was told and where it stands now: open, confirmed, disputed or stands.

# Help on screen

Every panel of the steward screen and of Administration has a **?** button at its top right: it opens that panel's help beside it (press **?** on the keyboard to do the same, **Esc** to close). *Open as a page* shows it on its own; all the help pages are at `/help/`, with a list of what the words mean. Hover any field, button, column heading or tile for what it is; the descriptions of the model's fields are the same ones the workbook shows.

# Signing in

Sign in with your organization account. What you can do depends on your role: `reader`, `steward`, `connector`, `agent` or `admin` (see the Administrator Guide).

# Reviewing the model (owners and stewards)

To write, with screenshots of the steward screen:

- **Your review queue:** entities with fields that are unconfirmed, disputed or expired, filtered to the roles you fill.
- **Attesting:** confirming fields, and what the expiry date means.
- **Correcting:** disputing a value and entering the right one; when a correction takes effect.
- **Conflicts:** where two sources disagree, which value is being used, and how to fix it at the source.
- **History:** the provenance of a value, and the model as of a date.

# Maintaining the model in the workbook (model editors)

The **VeroMesh model workbook** is the standard format in which an organization gives VeroMesh what its systems of record do not hold: who may decide what and up to what limit, which AI uses are approved, which actions move which KPIs, and the operating model around them. It is an Excel workbook with one sheet per kind of thing; every column is explained in the **Workbook Reference**, generated from the same rules VeroMesh checks against.

## What goes in the workbook, and what comes from systems

Use the workbook for facts no system holds, and let connectors bring the rest:

| Facts | Usually from | Workbook sheets |
| --- | --- | --- |
| People, managers, job roles | Workday or another HR system, through its connector | People and Roles only for roles HR does not hold (boards, committees) |
| Accounts, groups, AI agents' sign-ins | Microsoft Entra ID, through its connector | Agents, for what Entra ID does not say: the actions an agent performs |
| Approval limits and delegations | Often a delegation of authority policy, not a system | Authorities, Co-approvals, Policies |
| Approved AI uses | The AI review board's register or minutes | AI use cases |
| Consequential actions and what they affect | The process owners | Actions, Impacts, Processes |
| Objectives, KPIs, capabilities | The operating model, the strategy office | Objectives, KPIs, Capabilities |
| Systems, data products, data elements | The CMDB and the data catalog, once connected | Systems, Data products, Data elements, Column bindings |

A workbook may cover only some sheets. Each workbook is loaded as its own **source** (for example `governance`), so the AI board's sheets and finance's sheets can be kept by different teams and loaded separately.

## Filling it in

1. **Get the template.** `veromesh-connect spreadsheet template -o model.xlsx` writes an empty workbook built from your installation's own rules, with a "How to use" sheet; `--example` fills it with a worked procure-to-pay example to copy from. Both are also in the repository, ready to download: [docs/guides/examples](examples/). To change a source that is already loaded, start from its export: `veromesh-connect spreadsheet export --source governance -o governance.xlsx`.
2. **Fill the sheets in order.** Rows refer to each other by ID, so fill the things referred to first:
    1. Roles (only those HR does not hold), Objectives, KPIs, Capabilities, Processes;
    2. Policies, then Actions, then Impacts (which KPI or capability each action moves, and from what amount it is material);
    3. Authorities (who may take which actions, up to what limit, from when to when), then Co-approvals (second sign-offs above an amount);
    4. Agents (each acts for one person), then AI use cases (which agents may run, for which actions).
3. **Follow the conventions.** IDs are short and stable: letters, digits, `.`, `_` or `-` (`APManager`, `ApproveSupplierInvoice`). Several values in one cell are separated by `;`. Dates are `YYYY-MM-DD`; amounts are plain numbers with the currency in its own column. Required columns are in dark blue; hover over a header for its meaning.
4. **Refer to what VeroMesh already holds.** A reference may point at a person loaded from Workday or a role from Entra ID: use their ID in VeroMesh (an employee ID, or a role's ID). You do not need to copy them into the workbook.

## Checking and loading it

1. **Check it first:** `veromesh-connect spreadsheet import governance.xlsx --source governance --dry-run`. Nothing is written. Every finding names the sheet, row and column, for example *Authorities row 7, Limit amount: not a number*, or *Agents row 3, Acts for: No entity with ID 'E1234'*.
2. **Fix and repeat** until it reports no errors or violations. Warnings (for example a person with no employee ID) do not block a load.
3. **Load it** with the same command without `--dry-run`. The workbook becomes the whole of that source: a row removed from the workbook is removed from VeroMesh. Loading the same file again changes nothing.
4. **Keep it current.** Change the workbook and load it again whenever a limit, a delegation or an approval changes. Owners then confirm what the workbook says on the steward screen, like any other fact.

## Common findings

| Finding | What it means | Fix |
| --- | --- | --- |
| No entity with ID '…' | The row refers to an ID that is in neither this workbook nor VeroMesh | Check the spelling, or load the source that holds it first |
| Required value missing | A dark blue column is empty | Fill it in |
| Only one value allowed | A single-value column has several, separated by `;` | Keep one |
| Unknown column | A header does not match the template | Start from a fresh template, or correct the header |
| Still referenced by … | A row you removed is used elsewhere (for example a person an agent acts for) | Change the rows that use it first |

# Data elements and column bindings

To write: defining critical data elements, binding them to catalog columns, and what agents see about sensitivity and data categories.

# Changing a data product

The steward screen's **Changes** tab routes a change to a data product before it is made. Choose the product, say what changes, whether it is breaking, and which business data elements it touches (none for the whole product), then *Show impact*: every downstream data product, KPI, objective, capability and agent it reaches, and the systems that create, manage, consume, transform or hold the elements ticked, each **certain** (every link on the way attested by its owner and, for the elements ticked, the dependent known to hold them) or only **likely**, with why; and the owners it would consult or inform. *Propose* puts it on the decision log. A breaking change consults the owners certain to be affected, who are told by email or a Teams card and answer there or under *Waiting for you*; it may go ahead once every one approves, and one rejection stops it. Everyone else it reaches is informed. A change that breaks nothing informs them all and may go ahead. When it has been made, its proposer says so on its card. Pipelines and agents can propose changes too (`POST /api/v1/changes`).

A schema change a pipeline or an agent sends to a data contract (a field's type, whether it is required, its data element or classification) waits for the data product owner's attestation before it applies; the Changes tab lists those waiting for the chosen product.

# How agents check before they act

An agent asks VeroMesh whether an action is allowed **before** it takes it. VeroMesh answers allow, deny or escalate, with the reasons: the authority relied on, its limit and validity, the approved use case, and any conditions. Every answer is written to the decision log.

To write:

- Reading a decision and its reasons.
- Overrides: who may override a denial, and how it is recorded.
- Looking up past decisions, and checking the log has not been altered.

# Building on VeroMesh (agent builders)

To write:

- **REST API:** signing in as an agent, the decision check, impact queries. The interactive reference is at `/docs` on your installation.
- **MCP:** the tools the MCP server offers and how to connect an MCP client.
- **Microsoft Copilot Studio:** see `docs/copilot-studio.md`.

# Glossary

See also the **Workbook Reference** for every sheet and column of the model workbook.


To write: the shared terms (attestation, authority, changeset, conflict, effective model, source, steward and so on).
