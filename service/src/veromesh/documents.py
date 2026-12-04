"""Unstructured content (issue #147): KPI documents, spreadsheets and shared-drive files read for
candidate facts, each assessed for fit against the meta-model, and proposed as a source's claims
for owners to attest; never as stated facts.

What is read (deterministic, inside the install; nothing leaves it):

- tables: every sheet of a workbook (.xlsx), a CSV file, every table in a Word document (.docx)
  and Markdown pipe tables, each row a candidate;
- "Field: value" blocks in text (.docx paragraphs, .md, .txt): consecutive lines such as
  ``KPI: Duplicate payment rate`` / ``Owner: Accounts payable manager`` form one candidate.

Each block is placed against the meta-model's types by its title (a sheet or heading named
"KPIs", "Capabilities") and its headings (a column named "Owner", "Unit", "Definition"). Each
candidate gets a fit from 0 to 1 and notes: its type, the fields recognized and not, references
that name nothing in the model, values outside a field's allowed list, missing required fields,
and whether it matches an entity already held (by ID or name), in which case it updates that one.

Loaded, the candidates are a changeset of a source in the ``document`` category, which ranks
below every system of record and the workbook: a document never outweighs them, and like any
source's facts these wait for their owners' attestation before an agent relies on them.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field

from . import entities as E

#: The types a document is read for. People and their personal details are not read from
#: documents; authorities come from approval systems.
TYPES = ("kpis", "objectives", "capabilities", "processes", "systems", "roles", "policies", "data-products")
#: Words that name each type, in a block's title or as the heading of its name column.
TYPE_WORDS: dict[str, tuple[str, ...]] = {
    "kpis": ("kpi", "kpis", "metric", "metrics", "measure", "measures", "indicator", "indicators"),
    "objectives": ("objective", "objectives", "goal", "goals", "okr", "okrs"),
    "capabilities": ("capability", "capabilities", "business capability", "business capabilities"),
    "processes": ("process", "processes"),
    "systems": ("system", "systems", "application", "applications", "app", "apps"),
    "roles": ("role", "roles", "position", "positions", "job", "jobs"),
    "policies": ("policy", "policies", "regulation", "regulations"),
    "data-products": ("data product", "data products", "dataset", "datasets"),
}
#: Other headings that mean a field, beyond the field's own column header.
SYNONYMS: dict[str, tuple[str, ...]] = {
    "name": ("name", "title"),
    "ownerRole": ("owner", "owner role", "owned by", "accountable", "accountable role", "responsible"),
    "businessOwner": ("owner", "business owner", "owned by"),
    "technicalOwner": ("technical owner", "it owner"),
    "definition": ("definition", "description", "what it measures", "purpose"),
    "unit": ("unit", "units", "unit of measure"),
    "criticality": ("criticality", "tier"),
    "parentCapability": ("parent", "parent capability", "level 1", "l1"),
    "parentObjective": ("parent", "parent objective"),
    "measuredBy": ("kpi", "kpis", "measured by", "metrics"),
}
MIN_FIT = 0.5
KV = re.compile(r"^\s*([A-Za-z][A-Za-z /&()-]{0,40}?)\s*[:=]\s*(.+?)\s*$")


@dataclass
class Block:
    where: str
    title: str | None
    rows: list[dict[str, str]] = field(default_factory=list)


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[_*#`]+", " ", str(s))).strip().lower()


# ---------------------------------------------------------------------------- reading files


def _table(rows: list[list[str]], where: str, title: str | None) -> Block | None:
    """A table whose first row with two or more filled cells is its header."""
    rows = [[str(c).strip() if c is not None else "" for c in r] for r in rows]
    start = next((i for i, r in enumerate(rows) if sum(1 for c in r if c) >= 2), None)
    if start is None:
        return None
    head = rows[start]
    out = []
    for r in rows[start + 1 :]:
        if not any(r):
            if out:
                break
            continue
        out.append({h: v for h, v in zip(head, r, strict=False) if h and v})
    return Block(where, title, out) if out else None


def _kv_blocks(lines: list[str], where: str) -> list[Block]:
    """'Field: value' lines grouped into records; a heading line names the next records."""
    blocks: list[Block] = []
    title: str | None = None
    cur: dict[str, str] = {}
    start = 0

    def flush(end: int) -> None:
        nonlocal cur
        if len(cur) >= 2:
            blocks.append(Block(f"{where}, lines {start + 1}-{end}", title, [cur]))
        cur = {}

    for i, raw in enumerate(lines):
        line = raw.strip()
        m = KV.match(line)
        if m and not line.startswith("|"):
            if not cur:
                start = i
            key = m.group(1).strip()
            if key in cur:  # a field again: a new record of the same kind
                flush(i)
                start = i
            cur[key] = m.group(2).strip()
            continue
        flush(i)
        if line.startswith("|"):
            title = None  # a table's heading is the table's, not the text after it
        elif line and len(line) < 80:
            title = line.lstrip("#").strip()
    flush(len(lines))
    return blocks


def _md_tables(lines: list[str], where: str) -> list[Block]:
    out, i, title = [], 0, None
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("|") and i + 1 < len(lines) and re.match(r"^\|?\s*:?-{2,}", lines[i + 1].strip()):
            rows = []
            j = i
            while j < len(lines) and lines[j].strip().startswith("|"):
                if j != i + 1:
                    rows.append([c.strip() for c in lines[j].strip().strip("|").split("|")])
                j += 1
            b = _table(rows, f"{where}, table at line {i + 1}", title)
            if b:
                out.append(b)
            i = j
            continue
        if line and not line.startswith("|"):
            title = line.lstrip("#").strip()
        i += 1
    return out


def read(filename: str, data: bytes) -> list[Block]:
    """The blocks of a file: its tables and its 'Field: value' records."""
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    if ext == "xlsx":
        from openpyxl import load_workbook

        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        out = []
        for ws in wb.worksheets:
            b = _table([list(r) for r in ws.iter_rows(values_only=True)], f"sheet {ws.title}", ws.title)
            if b:
                out.append(b)
        return out
    if ext == "csv":
        text = data.decode("utf-8-sig", errors="replace")
        b = _table(list(csv.reader(io.StringIO(text))), filename, filename.rsplit(".", 1)[0])
        return [b] if b else []
    if ext == "docx":
        import docx

        doc = docx.Document(io.BytesIO(data))
        out = []
        # Tables, each titled by the heading or paragraph just before it.
        body = doc.element.body
        title = None
        n = 0
        for child in body.iterchildren():
            tag = child.tag.rsplit("}", 1)[-1]
            if tag == "p":
                text = "".join(t.text or "" for t in child.iter() if t.tag.endswith("}t")).strip()
                if text and len(text) < 80:
                    title = text
            elif tag == "tbl":
                n += 1
                table = docx.table.Table(child, doc)
                b = _table([[c.text for c in r.cells] for r in table.rows], f"table {n}", title)
                if b:
                    out.append(b)
        out += _kv_blocks([p.text for p in doc.paragraphs], "text")
        return out
    if ext in ("md", "markdown", "txt"):
        lines = data.decode("utf-8", errors="replace").splitlines()
        return _md_tables(lines, "text") + _kv_blocks(lines, "text")
    raise ValueError("Send a .xlsx, .csv, .docx, .md or .txt file.")


# ---------------------------------------------------------------------------- placing and fit


def _fields(t: str) -> dict[str, E.Col]:
    """Each heading this type's fields answer to (normalized) and the field's column."""
    out: dict[str, E.Col] = {}
    for col in E.TYPES[t].cols:
        if col.kind in ("id", "class"):
            continue
        key = E.field_key(col)
        for h in (col.header, key, *SYNONYMS.get(key, ())):
            out.setdefault(_norm(h), col)
    for w in TYPE_WORDS[t]:  # a column headed "KPI" names the KPI
        out.setdefault(w, E.TYPES[t].col("Name"))
    return out


def _place(b: Block) -> tuple[str | None, float]:
    """The type a block's rows are, and how sure (0-1)."""
    title = _norm(b.title or "")
    heads = {_norm(h) for r in b.rows for h in r}
    scores = {}
    for t in TYPES:
        f = _fields(t)
        s = 0.0
        if any(re.search(rf"\b{re.escape(w)}\b", title) for w in TYPE_WORDS[t]):
            s += 3
        if heads & set(TYPE_WORDS[t]):
            s += 4  # a column (or field) named after the type says what the rows are
        s += sum(1 for h in heads if h in f and f[h].header != "Name") * 0.5
        scores[t] = s
    best = max(scores, key=scores.get)
    if scores[best] < 2:
        return None, 0.0
    total = sum(scores.values()) or 1
    return best, round(scores[best] / total, 2)


def _id_for(name: str) -> str:
    words = re.findall(r"[A-Za-z0-9]+", name)
    rid = "".join(w[:1].upper() + w[1:] for w in words)[:120] or "Item"
    return rid if rid[0].isalnum() else "X" + rid


def assess(blocks: list[Block], resolved: dict) -> dict:
    """Candidates with their fit and notes, and the blocks that fit no type."""
    by_name: dict[tuple[str, str], str] = {}
    for (t, rid), r in resolved.items():
        by_name[(t, rid.lower())] = rid
        n = r.values.get("name")
        if n:
            by_name.setdefault((t, str(n).strip().lower()), rid)
    candidates, unplaced = [], []
    for b in blocks:
        t, sure = _place(b)
        if t is None:
            heads = sorted({h for r in b.rows for h in r})
            unplaced.append({"where": b.where, "title": b.title, "headings": heads, "rows": len(b.rows)})
            continue
        f = _fields(t)
        for row in b.rows:
            ent: dict = {}
            notes: list[str] = []
            unknown = []
            for h, v in row.items():
                col = f.get(_norm(h))
                if col is None:
                    unknown.append(h)
                    continue
                key = E.field_key(col)
                if col.kind == "ref":
                    ttypes = [tt for tt, sh in E.TYPES.items() if sh.name in col.targets]
                    vals = [x.strip() for x in re.split(r"[;,\n]", v) if x.strip()] if col.multi else [v]
                    got = []
                    for x in vals:
                        hit = next(
                            (by_name[(tt, x.lower())] for tt in ttypes if (tt, x.lower()) in by_name), None
                        )
                        if hit:
                            got.append(hit)
                        else:
                            notes.append(f"{col.header}: “{x}” names nothing in the model")
                    if got:
                        ent[key] = got if col.multi else got[0]
                elif col.kind in ("str_enum", "iri_enum"):
                    allowed = list(col.values)
                    hit = next((a for a in allowed if a.lower() == v.lower()), None)
                    if hit is None:
                        notes.append(f"{col.header}: “{v}” is not one of {', '.join(allowed)}")
                    else:
                        ent[key] = hit
                elif col.kind == "bool":
                    ent[key] = v.lower() in ("yes", "true", "y", "1")
                else:
                    ent[key] = v
            name = ent.get("name")
            if not name:
                unplaced.append({"where": b.where, "title": b.title, "headings": sorted(row), "rows": 1})
                continue
            held = by_name.get((t, str(name).strip().lower()))
            ent["id"] = held or _id_for(str(name))
            for col in E.TYPES[t].cols:
                if col.required and col.kind not in ("id",) and E.field_key(col) not in ent:
                    notes.append(f"{col.header} is required and not given")
            mapped = len([k for k in ent if k != "id"])
            fit = sure * (mapped / max(1, mapped + len(unknown))) * (0.7 if notes else 1.0)
            if unknown:
                notes.append(f"Not recognized: {', '.join(unknown)}")
            candidates.append(
                {
                    "type": t,
                    "entity": ent,
                    "fit": round(min(1.0, fit + 0.2 * (mapped >= 2)), 2),
                    "status": f"updates {held}" if held else "new",
                    "where": b.where,
                    "notes": notes,
                }
            )
    return {"candidates": candidates, "unplaced": unplaced}
