"""Visual canon: the entity registry and visual specs.

An ENTITY is something the pictures must keep consistent: a culture kit (palette, motifs and
materials shared by a people), an archetype (a whole figure such as a Sherden mercenary), an
item, a creature, a mark (a visible trait such as purple eyes, attached to a group and
inherited by its members), later a named character. Its id is an immutable typed slug
(`arch-sherden-mercenary`), so later runs and later images can point at it.

A VISUAL SPEC is the canonical text record of what an entity looks like. It says nothing about
rendering style: the same spec is rendered in the book's style and in a game's. Images are
renders of the spec, never the other way round.

Inheritance: an entity lists `parents` (kit -> archetype -> character). resolve() merges the
specs along that chain root-first, the child winning per field; list fields merge by name.
Marks attached to any entity in the chain apply to every descendant.

Both reach canon through ledger rows (kinds `entity` and `visual_spec`, folded in lore.py), so
reverting a run removes what it designed, exactly like its lore.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

ENTITY_TYPES = ("kit", "archetype", "item", "creature", "mark", "character", "style")
# What a design run may create. Styles come from style runs.
DESIGNABLE_TYPES = ("kit", "archetype", "item", "creature", "mark", "character")
ID_PREFIX = {"kit": "kit", "archetype": "arch", "item": "item", "creature": "creature", "mark": "mark",
             "character": "char", "style": "style"}
TYPE_LABELS = {"kit": "culture kit", "archetype": "archetype", "item": "item", "creature": "creature",
               "mark": "mark", "character": "character", "style": "style"}
ENTITY_ID_RE = re.compile(r"^(kit|arch|item|creature|mark|char|style)-[a-z0-9]+(?:-[a-z0-9]+)*$")
MAX_ID = 64
HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

# Spec fields that describe the look. spec_hash covers only these, so rewording the summary
# or renaming the entity never marks the images made from it stale.
VISUAL_FIELDS = ("silhouette", "height_cm", "build", "palette", "materials", "motifs", "components", "marks", "avoid")
TEXT_FIELDS = ("summary", "silhouette", "build")
LIST_FIELDS = ("motifs", "marks", "avoid")
ROW_FIELDS = {"palette": ("name", "hex", "where"), "materials": ("name", "where"),
              "components": ("name", "description", "item_id")}


def _rows(keys: tuple[str, ...]) -> dict:
    return {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": list(keys),
                                       "properties": {k: {"type": "string"} for k in keys}}}


SPEC_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["summary", "silhouette", "height_cm", "build", "palette", "materials", "motifs", "components",
                 "marks", "avoid"],
    "properties": {
        "summary": {"type": "string"},
        "silhouette": {"type": "string"},
        "height_cm": {"type": "integer"},
        "build": {"type": "string"},
        "palette": _rows(ROW_FIELDS["palette"]),
        "materials": _rows(ROW_FIELDS["materials"]),
        "motifs": {"type": "array", "items": {"type": "string"}},
        "components": _rows(ROW_FIELDS["components"]),
        "marks": {"type": "array", "items": {"type": "string"}},
        "avoid": {"type": "array", "items": {"type": "string"}},
    },
}


# ---------------- entities ----------------

def slug(text: str, limit: int = 56) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:limit].strip("-")


def entity_id_for(entity_type: str, name: str) -> str:
    return f"{ID_PREFIX.get(entity_type, 'arch')}-{slug(name) or 'untitled'}"


def _str_list(raw: Any) -> list[str]:
    if isinstance(raw, str):
        raw = raw.split(",")
    out: list[str] = []
    for x in raw or []:
        s = str(x).strip()
        if s and s.lower() not in {o.lower() for o in out}:
            out.append(s)
    return out


def clean_entity(raw: Any) -> dict:
    """The stored shape of an entity. Missing fields get defaults; nothing is validated here."""
    r = raw if isinstance(raw, dict) else {}
    etype = r.get("type") if r.get("type") in ENTITY_TYPES else "archetype"
    name = str(r.get("name") or "").strip()
    return {
        "id": str(r.get("id") or "").strip() or (entity_id_for(etype, name) if name else ""),
        "type": etype,
        "name": name,
        "aliases": _str_list(r.get("aliases")),
        "parents": _str_list(r.get("parents")),
        "marks": _str_list(r.get("marks")),
        "of": str(r.get("of") or "").strip(),
    }


def check_entity(entity: dict, known: dict[str, dict], *, new: bool,
                 types: tuple[str, ...] = DESIGNABLE_TYPES) -> str | None:
    """Why this entity can't be designed, or None. `known` is the current registry by id; `types` are the
    entity types the run may create (design runs: DESIGNABLE_TYPES; style runs: style)."""
    eid = entity.get("id") or ""
    if entity.get("type") not in types:
        return f"entity type must be one of {', '.join(types)}"
    if not entity.get("name"):
        return "the entity needs a name"
    if len(eid) > MAX_ID or not ENTITY_ID_RE.match(eid):
        return f"invalid entity id {eid!r}: a type prefix ({ID_PREFIX[entity['type']]}-) then lowercase words joined by -"
    if not eid.startswith(ID_PREFIX[entity["type"]] + "-"):
        return f"a {entity['type']} id starts with {ID_PREFIX[entity['type']]}-"
    if new and eid in known:
        return f"{eid} already exists; design a new version of it instead"
    if not new and eid not in known:
        return f"unknown entity {eid}"
    if entity["type"] == "style" and (entity.get("parents") or entity.get("marks") or entity.get("of")):
        return "a style has no parents, marks or owner"
    for p in entity.get("parents") or []:
        if p == eid:
            return "an entity can't be its own parent"
        if p not in known:
            return f"unknown parent {p}"
        if known[p]["type"] in ("mark", "item", "style"):
            return f"{p} is a {known[p]['type']}; parents are kits, archetypes, creatures or characters"
        if eid in ancestors(p, known):
            return f"{p} already descends from {eid}"
    for m in entity.get("marks") or []:
        if m not in known or known[m]["type"] != "mark":
            return f"{m} is not a known mark"
    if entity.get("of"):
        if entity["type"] != "item":
            return "only items are derived from an archetype"
        if entity["of"] not in known or known[entity["of"]]["type"] not in ("archetype", "character", "creature"):
            return f"{entity['of']} is not a known archetype, character or creature"
    return None


def ancestors(entity_id: str, known: dict[str, dict]) -> list[str]:
    """Every ancestor id, root-first, each once. Unknown ids and cycles are skipped."""
    out: list[str] = []
    seen: set[str] = set()

    def walk(eid: str) -> None:
        if eid in seen or eid not in known:
            return
        seen.add(eid)
        for p in known[eid].get("parents") or []:
            walk(p)
            if p in known and p not in out:
                out.append(p)

    walk(entity_id)
    return out


# ---------------- specs ----------------

def _text(v: Any) -> str:
    return str(v).strip() if v is not None else ""


def clean_spec(raw: Any) -> dict:
    """Every field present and typed; empty rows dropped; a bad hex code becomes ''."""
    r = raw if isinstance(raw, dict) else {}
    out: dict[str, Any] = {f: _text(r.get(f)) for f in TEXT_FIELDS}
    try:
        out["height_cm"] = max(0, int(r.get("height_cm") or 0))
    except (TypeError, ValueError):
        out["height_cm"] = 0
    for f, keys in ROW_FIELDS.items():
        rows = []
        for row in r.get(f) or []:
            if not isinstance(row, dict):
                continue
            clean = {k: _text(row.get(k)) for k in keys}
            if f == "palette" and clean["hex"] and not HEX_RE.match(clean["hex"]):
                clean["hex"] = ""
            if any(clean[k] for k in keys if k != "item_id"):
                rows.append(clean)
        out[f] = rows
    for f in LIST_FIELDS:
        out[f] = [s for s in (_text(x) for x in (r.get(f) or [])) if s]
    return out


def spec_hash(spec: dict) -> str:
    """A short hash of the look. Images record it, so a later change to the spec flags them stale."""
    s = clean_spec(spec)
    payload = json.dumps({k: s[k] for k in VISUAL_FIELDS}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def _merge_rows(base: list[dict], over: list[dict]) -> list[dict]:
    """Rows keyed by name (case-insensitive): the child's row replaces the parent's, new ones are added."""
    out = {r["name"].lower() or f"#{i}": r for i, r in enumerate(base)}
    for i, r in enumerate(over):
        out[r["name"].lower() or f"over#{i}"] = r
    return list(out.values())


def _merge_list(base: list[str], over: list[str]) -> list[str]:
    seen, out = set(), []
    for s in [*base, *over]:
        if s.lower() not in seen:
            seen.add(s.lower())
            out.append(s)
    return out


def merge(base: dict, over: dict) -> dict:
    """`over` (the child) wins per field; list fields accumulate."""
    b, o = clean_spec(base), clean_spec(over)
    out: dict[str, Any] = {}
    for f in TEXT_FIELDS:
        out[f] = o[f] or b[f]
    out["height_cm"] = o["height_cm"] or b["height_cm"]
    for f in ROW_FIELDS:
        out[f] = _merge_rows(b[f], o[f])
    for f in LIST_FIELDS:
        out[f] = _merge_list(b[f], o[f])
    return out


def resolve(entity_id: str, known: dict[str, dict], specs: dict[str, dict]) -> dict:
    """The entity's effective spec: its ancestors' specs then its own, plus every inherited mark.

    `specs` maps entity id -> that entity's own (base variant) spec. A mark entity contributes
    "Name: summary" to `marks`, so a member of a group carries the group's traits without copying them.
    """
    chain = [*ancestors(entity_id, known), entity_id]
    out = clean_spec({})
    mark_ids: list[str] = []
    for eid in chain:
        if eid in specs:
            own = clean_spec(specs[eid])
            if eid != entity_id:
                own["summary"] = ""  # a parent's summary describes the parent, not this entity
            out = merge(out, own)
        for m in (known.get(eid) or {}).get("marks") or []:
            if m not in mark_ids:
                mark_ids.append(m)
    inherited = []
    for m in mark_ids:
        mark = known.get(m)
        if not mark:
            continue
        summary = clean_spec(specs.get(m)).get("summary")
        inherited.append(f"{mark['name']}: {summary}" if summary else mark["name"])
    out["marks"] = _merge_list(inherited, out["marks"])
    return out


def resolve_draft(entity: dict, spec: dict, visuals: list[dict]) -> dict:
    """A run's draft entity resolved against canon: what its parents and marks establish, then its own
    spec as it stands in the run. `visuals` is canon's entity list (lore.entities()). This is what an
    image of the entity must show, and what its images' spec_hash is taken from."""
    entity = clean_entity(entity)
    known = {e["id"]: e for e in visuals if e.get("type") != "style"}
    specs = {k: v["spec"] for k, v in known.items() if v.get("spec") and k != entity["id"]}
    specs[entity["id"]] = clean_spec(spec)
    parents = [p for p in entity["parents"] if p in known]
    return resolve(entity["id"], {**known, entity["id"]: {**entity, "parents": parents}}, specs)


# ---------------- rendering ----------------

def render_spec(spec: Any, *, heading: str | None = None) -> str:
    """Markdown for prompts, the run's spec artifact and edit metrics. Empty fields are left out."""
    s = clean_spec(spec)
    out = [f"### {heading}"] if heading else []
    if s["summary"]:
        out.append(s["summary"])
    for label, f in (("Silhouette", "silhouette"), ("Build", "build")):
        if s[f]:
            out.append(f"- {label}: {s[f]}")
    if s["height_cm"]:
        out.append(f"- Height or length: {s['height_cm']} cm")
    def row(r: dict) -> str:
        text = r["name"]
        if r.get("hex"):
            text += f" ({r['hex']})"
        if r.get("where"):
            text += f", {r['where']}"
        return text

    if s["palette"]:
        out.append("- Palette: " + "; ".join(row(r) for r in s["palette"]))
    if s["materials"]:
        out.append("- Materials: " + "; ".join(row(r) for r in s["materials"]))
    if s["motifs"]:
        out.append("- Motifs: " + "; ".join(s["motifs"]))
    if s["components"]:
        out.append("- Components:")
        out += [f"  - {r['name']}: {r['description']}" + (f" [{r['item_id']}]" if r["item_id"] else "")
                for r in s["components"]]
    if s["marks"]:
        out.append("- Marks: " + "; ".join(s["marks"]))
    if s["avoid"]:
        out.append("- Avoid: " + "; ".join(s["avoid"]))
    return "\n".join(out).strip()


def render_entity(entity: dict, known: dict[str, dict]) -> str:
    """The entity's identity block for a prompt: type, id, aliases, parents, marks."""
    def names(ids: list[str]) -> str:
        return ", ".join(f"{known[i]['name']} [{i}]" if i in known else i for i in ids)
    lines = [f"- name: {entity.get('name')}", f"- type: {TYPE_LABELS.get(entity.get('type'), entity.get('type'))}",
             f"- id: {entity.get('id')}"]
    if entity.get("aliases"):
        lines.append(f"- also called: {', '.join(entity['aliases'])}")
    if entity.get("parents"):
        lines.append(f"- inherits from: {names(entity['parents'])}")
    if entity.get("marks"):
        lines.append(f"- marks: {names(entity['marks'])}")
    if entity.get("of"):
        lines.append(f"- derived from: {names([entity['of']])}")
    return "\n".join(lines)


# ---------------- style guides ----------------
# A style says how things are rendered, never what they look like. It is split in two (decided):
# the TREATMENT (how surfaces and forms are rendered) applies to every image in the style, including
# turnarounds; the DIRECTION (lighting, composition, palette, mood) applies to illustrations only,
# because a turnaround's flat light and orthographic views are fixed by its format.

DIRECTION_FIELDS = ("lighting", "composition", "palette", "mood")

STYLE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["summary", "treatment", "direction", "avoid"],
    "properties": {
        "summary": {"type": "string"},
        "treatment": {"type": "string"},
        "direction": {"type": "object", "additionalProperties": False, "required": list(DIRECTION_FIELDS),
                      "properties": {k: {"type": "string"} for k in DIRECTION_FIELDS}},
        "avoid": {"type": "array", "items": {"type": "string"}},
    },
}


def clean_style(raw: Any) -> dict:
    r = raw if isinstance(raw, dict) else {}
    d = r.get("direction") if isinstance(r.get("direction"), dict) else {}
    return {"summary": _text(r.get("summary")), "treatment": _text(r.get("treatment")),
            "direction": {k: _text(d.get(k)) for k in DIRECTION_FIELDS},
            "avoid": [s for s in (_text(x) for x in (r.get("avoid") or [])) if s]}


def style_hash(guide: dict, scope: str = "full") -> str:
    """`treatment` covers what turnarounds depend on; `full` adds the direction (illustrations, samples)."""
    g = clean_style(guide)
    payload = {"treatment": g["treatment"], "avoid": g["avoid"]}
    if scope == "full":
        payload["direction"] = g["direction"]
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def render_style(guide: Any, *, heading: str | None = None, treatment_only: bool = False) -> str:
    g = clean_style(guide)
    out = [f"### {heading}"] if heading else []
    if g["summary"]:
        out.append(g["summary"])
    if g["treatment"]:
        out.append(f"- Treatment: {g['treatment']}")
    if not treatment_only:
        out += [f"- {k.capitalize()}: {g['direction'][k]}" for k in DIRECTION_FIELDS if g["direction"][k]]
    if g["avoid"]:
        out.append("- Avoid: " + "; ".join(g["avoid"]))
    return "\n".join(out).strip()


def asset_row(rec: dict, *, ref_id: str, name: str, depicts: dict, style_id: str = "") -> dict:
    """The ledger row that commits one picked image to canon. Its file is copied into assets/ at commit."""
    role = rec.get("role") or "image"
    return {"kind": "asset", "entity": name, "change": role,
            "detail": f"{role.replace('_', ' ')} {rec['id']}", "ref_id": ref_id,
            "characters": [], "confidence": "high", "source": "ai", "accepted": True,
            "data": {"asset_id": rec["id"], "role": role, "style_id": style_id, "variant": "base",
                     "sha256": rec.get("sha256"), "depicts": depicts,
                     "parents": [{"asset_id": p, "sha256": (rec.get("parent_hashes") or {}).get(p)}
                                 for p in rec.get("parents") or []],
                     "subjects": rec.get("subjects") or []}}


def style_rows(entity: dict, guide: dict, samples: list[dict], existing: dict | None) -> list[dict]:
    """A style run's rows: the style entity (when new or renamed), its guide, and one asset row per sample."""
    entity = clean_entity(entity)
    guide = clean_style(guide)
    rows = [r for r in ledger_rows(entity, {}, existing) if r["kind"] == "entity"]
    sample_ids = [s["id"] for s in samples]
    h = style_hash(guide)
    rows.append({"kind": "style_guide", "entity": entity["name"], "change": "create" if existing is None else "update",
                 "detail": guide["summary"] or f"Style guide for {entity['name']}", "ref_id": entity["id"],
                 "characters": [], "confidence": "high", "source": "ai", "accepted": True,
                 "data": {**guide, "style_id": entity["id"], "samples": sample_ids, "style_hash": h,
                          "treatment_hash": style_hash(guide, "treatment")}})
    rows += [asset_row(s, ref_id=entity["id"], name=entity["name"], style_id=entity["id"],
                       depicts={"spec_hash": "", "style_hash": h}) for s in samples]
    return rows


# ---------------- ledger rows ----------------

def ledger_rows(entity: dict, spec: dict, existing: dict | None, images: list[dict] | None = None,
                depicts_hash: str = "") -> list[dict]:
    """The rows a design run commits: the entity (when new or changed), its spec, and one asset row per
    picked image (`images`: their sidecars), all ticked by default. `depicts_hash` is the hash of the
    resolved spec the images show, so a later change to the spec or a parent's flags them stale.

    Built in code rather than by the archivist so the approved spec reaches canon exactly as approved.
    """
    entity = clean_entity(entity)
    spec = clean_spec(spec)
    rows = []
    identity = {k: entity[k] for k in ("id", "type", "name", "aliases", "parents", "marks", "of")}
    if existing is None or any(existing.get(k) != v for k, v in identity.items() if k != "id"):
        parents = f"; inherits from {', '.join(entity['parents'])}" if entity["parents"] else ""
        rows.append({"kind": "entity", "entity": entity["name"], "change": "create" if existing is None else "update",
                     "detail": f"{TYPE_LABELS[entity['type']]} {entity['name']}{parents}", "ref_id": entity["id"],
                     "characters": [], "confidence": "high", "source": "ai", "accepted": True, "data": identity})
    rows.append({"kind": "visual_spec", "entity": entity["name"], "change": "base",
                 "detail": spec["summary"] or f"Visual spec for {entity['name']}", "ref_id": entity["id"],
                 "characters": [], "confidence": "high", "source": "ai", "accepted": True,
                 "data": {**spec, "entity_id": entity["id"], "variant": "base", "spec_hash": spec_hash(spec)}})
    rows += [asset_row(rec, ref_id=entity["id"], name=entity["name"],
                       depicts={"spec_hash": depicts_hash or spec_hash(spec), "style_hash": ""})
             for rec in images or []]
    return rows
