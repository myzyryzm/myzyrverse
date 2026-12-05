"""Two-layer lore.

PREHISTORY: free-form markdown files in lore/prehistory/, written only by you.
PRESENT: everything that has changed since the story began. It is never stored
as one file. It is derived by folding the ledgers of committed runs in commit
order (event sourcing, like replaying git commits). Reverting a run just marks
it reverted, and the next fold leaves its entries out, so its lore changes,
answered questions, new questions and event progress all disappear together.

Open questions and planned events work the same way: the JSON files hold what
you created by hand (base items) plus your manual edits (overrides). Runs add
to them through ledger entries. The effective view is base -> ledgers -> overrides,
so your manual edits always win.

HOOKS: story ideas worth thinking about, not canon. lore/hooks.json holds the ones
you add by hand; lore runs add theirs through `hook` ledger entries (you untick
the ones you don't want at the ledger gate). Same base -> ledgers -> overrides
view as open questions. Agents never see hooks: they are notes for you.

VISUAL CANON: the entity registry and each entity's visual spec (backend/visual.py). Design
runs add them through `entity` and `visual_spec` ledger rows; lore/entities.json holds base
items and your overrides. Same base -> ledgers -> overrides view, so a reverted design run's
entities and specs drop out with it.

TIMELINES: lore/timelines.json orders events per character ("lanes"). Who takes
part in an event is still event.characters; a lane only says in what order that
character lives through their events. The global story order is derived from
all lanes together (a partial order), never stored.
"""

from __future__ import annotations

import json
import re
import uuid
from collections import OrderedDict, defaultdict

from . import config, runs, visual

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,63}$")


def _manual_file():
    return config.LORE_DIR / "present_manual.json"


# ---------- prehistory ----------

def _prehistory_path(name: str):
    name = name.removesuffix(".md")
    if not NAME_RE.match(name):
        raise ValueError(f"invalid prehistory file name {name!r}")
    return config.PREHISTORY_DIR / f"{name}.md"


def list_prehistory() -> list[str]:
    config.PREHISTORY_DIR.mkdir(parents=True, exist_ok=True)
    return sorted(p.stem for p in config.PREHISTORY_DIR.glob("*.md"))


def read_prehistory(name: str) -> str:
    p = _prehistory_path(name)
    return p.read_text() if p.exists() else ""


def write_prehistory(name: str, text: str) -> None:
    p = _prehistory_path(name)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def delete_prehistory(name: str) -> None:
    _prehistory_path(name).unlink(missing_ok=True)


def all_prehistory() -> dict[str, str]:
    return {name: read_prehistory(name) for name in list_prehistory()}


# ---------- prehistory edits (lore runs told to change canon) ----------
#
# A `prehistory_edit` ledger row replaces one passage of a prehistory file: ref_id = the file (no .md),
# data.old = the passage as it stands, data.new = what replaces it ("" removes it). Commit writes them
# and keeps the files' before/after text in runs/<id>/prehistory_undo.json so Revert can put them back.

def _passage_pattern(old: str) -> re.Pattern:
    """`old` with any run of whitespace matching any other: a model or the author may rewrap a passage."""
    return re.compile(r"\s+".join(re.escape(w) for w in old.split()))


def find_passage(text: str, old: str) -> tuple[int, int]:
    """The span of `old` in `text`. It must occur exactly once. Raises ValueError saying why not."""
    if not old.strip():
        raise ValueError("no passage to replace")
    # Counted with whitespace relaxed, so a copy wrapped differently still makes the passage ambiguous.
    matches = list(_passage_pattern(old.strip()).finditer(text))
    if len(matches) == 1:
        return matches[0].span()
    if matches:
        raise ValueError(f"the passage appears {len(matches)} times; quote more of it")
    raise ValueError("the passage is not in the file (it may have been edited since)")


def _replace_passage(text: str, span: tuple[int, int], new: str) -> str:
    start, end = span
    if not new and text[end:end + 1] == "\n" and (start == 0 or text[start - 1] == "\n"):
        end += 1  # removing a whole line: take its line break too
    return text[:start] + new + text[end:]


def _short(text: str, n: int = 80) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[:n - 1] + "…"


def plan_prehistory_edits(rows: list[dict]) -> tuple[dict[str, tuple[str, str]], list[str]]:
    """Apply prehistory_edit rows in memory, in order. Returns ({file: (before, after)}, problems)."""
    texts: dict[str, tuple[str, str]] = {}
    problems = []
    for r in rows:
        name = (r.get("ref_id") or "").removesuffix(".md")
        data = r.get("data") or {}
        old, new = data.get("old") or "", data.get("new") or ""
        try:
            _prehistory_path(name)
        except ValueError as e:
            problems.append(str(e))
            continue
        if name not in texts:
            if name not in list_prehistory():
                problems.append(f"prehistory/{name}.md does not exist")
                continue
            text = read_prehistory(name)
            texts[name] = (text, text)
        before, current = texts[name]
        try:
            texts[name] = (before, _replace_passage(current, find_passage(current, old), new))
        except ValueError as e:
            problems.append(f"prehistory/{name}.md: {e}: “{_short(old)}”")
    return texts, problems


def check_prehistory_edits(rows: list[dict]) -> list[str]:
    return plan_prehistory_edits(rows)[1]


def _undo_path(run_id: str):
    return runs.run_dir(run_id) / "prehistory_undo.json"


def _read_undo(run_id: str) -> dict:
    p = _undo_path(run_id)
    return json.loads(p.read_text()) if p.exists() else {}


def apply_prehistory_edits(run_id: str, rows: list[dict]) -> None:
    """Write a run's prehistory edits, all or none. Raises ValueError if any passage can't be placed.
    A retried commit whose edits are already on disk does nothing."""
    if not rows:
        return
    done = _read_undo(run_id)
    if done and all(read_prehistory(f) == t["after"] for f, t in done.items()):
        return
    texts, problems = plan_prehistory_edits(rows)
    if problems:
        raise ValueError("prehistory edits can't be applied: " + "; ".join(problems))
    for name, (_, after) in texts.items():
        write_prehistory(name, after)
    _undo_path(run_id).write_text(json.dumps({f: {"before": b, "after": a} for f, (b, a) in texts.items()},
                                             indent=2, ensure_ascii=False) + "\n")


def _prehistory_rows(run_id: str) -> list[dict]:
    return [e for e in runs.read_ledger(run_id) if e.get("kind") == "prehistory_edit"]


def _undo_prehistory(run_id: str) -> list[str]:
    """Revert: put back what the run's prehistory edits replaced. A file nobody touched since goes back
    whole; otherwise each passage is swapped back where its new text is still found exactly once."""
    warnings = []
    undo = _read_undo(run_id)
    rows = _prehistory_rows(run_id)
    for name, t in undo.items():
        current = read_prehistory(name)
        if current == t["after"]:
            write_prehistory(name, t["before"])
            continue
        for r in reversed([r for r in rows if (r.get("ref_id") or "").removesuffix(".md") == name]):
            data = r.get("data") or {}
            old, new = data.get("old") or "", data.get("new") or ""
            if not new.strip():
                warnings.append(f"prehistory/{name}.md was edited since this run removed “{_short(old)}”; "
                                "put it back by hand if you want it")
                continue
            try:
                current = _replace_passage(current, find_passage(current, new), old)
            except ValueError as e:
                warnings.append(f"prehistory/{name}.md: couldn't put back “{_short(old)}” ({e})")
        write_prehistory(name, current)
    return warnings


def _redo_prehistory(run_id: str) -> list[str]:
    """Restore: apply the run's prehistory edits again, passage by passage, skipping any that no longer fit."""
    warnings = []
    texts: dict[str, tuple[str, str]] = {}
    for r in _prehistory_rows(run_id):
        name = (r.get("ref_id") or "").removesuffix(".md")
        data = r.get("data") or {}
        if name not in texts:
            text = read_prehistory(name)
            texts[name] = (text, text)
        before, current = texts[name]
        try:
            texts[name] = (before, _replace_passage(current, find_passage(current, data.get("old") or ""),
                                                    data.get("new") or ""))
        except ValueError as e:
            warnings.append(f"prehistory/{name}.md: couldn't apply the edit to “{_short(data.get('old'))}” again ({e})")
    for name, (_, after) in texts.items():
        write_prehistory(name, after)
    if texts:
        _undo_path(run_id).write_text(json.dumps({f: {"before": b, "after": a} for f, (b, a) in texts.items()},
                                                 indent=2, ensure_ascii=False) + "\n")
    return warnings


# ---------- base + override stores (open questions, events) ----------

def _load_store(path) -> dict:
    if not path.exists():
        return {"items": [], "overrides": {}}
    data = json.loads(path.read_text())
    if isinstance(data, list):  # tolerate a bare list
        data = {"items": data, "overrides": {}}
    data.setdefault("items", [])
    data.setdefault("overrides", {})
    return data


def _save_store(path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def _apply_overrides(items: "OrderedDict[str, dict]", overrides: dict) -> list[dict]:
    for item_id, patch in overrides.items():
        if item_id in items:
            if patch.get("deleted"):
                del items[item_id]
            else:
                items[item_id].update({k: v for k, v in patch.items() if k != "deleted"})
    return list(items.values())


def _fold_ledgers(questions: "OrderedDict[str, dict]", events: "OrderedDict[str, dict]",
                  exclude_run: str | None = None) -> None:
    for meta in runs.committed_runs():
        if meta["id"] == exclude_run:
            continue
        for entry in runs.read_ledger(meta["id"]):
            kind = entry.get("kind")
            if kind == "new_question":
                # The author may answer a question at the ledger gate; it is then committed already answered.
                answer = (entry.get("answer") or "").strip()
                questions[entry["id"]] = {
                    "id": entry["id"], "question": entry.get("detail", ""), "about": entry.get("entity", ""),
                    "status": "answered" if answer else "open", "answer": answer,
                    "answered_by_run": meta["id"] if answer else None,
                    "created_by": entry.get("source", "ai"), "source_run": meta["id"],
                }
            elif kind == "answer" and entry.get("ref_id") in questions:
                questions[entry["ref_id"]].update(
                    status="answered", answer=entry.get("detail", ""), answered_by_run=meta["id"])
            elif kind == "retire" and entry.get("ref_id") in questions:
                del questions[entry["ref_id"]]  # a lore run the author told to remove it
            elif kind == "event_update" and entry.get("ref_id") in events:
                status = entry.get("change") if entry.get("change") in ("planned", "in_progress", "resolved") else "in_progress"
                ev = events[entry["ref_id"]]
                ev["status"] = status
                ev.setdefault("progress", []).append({"run_id": meta["id"], "detail": entry.get("detail", "")})
            elif kind == "sub_event":
                parent = meta.get("target_event_id") or entry.get("ref_id") or None
                try:
                    order = int(entry.get("change") or 0)
                except ValueError:
                    order = 0
                events[entry["id"]] = {
                    "id": entry["id"], "title": entry.get("entity", ""), "description": entry.get("detail", ""),
                    "scope": "chapter", "parent_id": parent, "characters": entry.get("characters") or [],
                    "category": "personal" if entry.get("characters") else "world",
                    "target_run": "", "order": order, "status": "planned",
                    "created_by": entry.get("source", "ai"), "source_run": meta["id"],
                }


def _effective(exclude_run: str | None = None) -> tuple[list[dict], list[dict]]:
    qstore, estore = _load_store(config.OPEN_QUESTIONS_FILE), _load_store(config.EVENTS_FILE)
    questions = OrderedDict((q["id"], {**q}) for q in qstore["items"])
    events = OrderedDict((e["id"], {**e}) for e in estore["items"])
    _fold_ledgers(questions, events, exclude_run)
    evs = _apply_overrides(events, estore["overrides"])
    for e in evs:
        e.setdefault("category", "world")
        e["characters"] = list(e.get("characters") or [])
    return _apply_overrides(questions, qstore["overrides"]), evs


def open_questions(exclude_run: str | None = None) -> list[dict]:
    return _effective(exclude_run)[0]


def events(exclude_run: str | None = None) -> list[dict]:
    return _effective(exclude_run)[1]


def create_question(question: str, about: str = "") -> dict:
    store = _load_store(config.OPEN_QUESTIONS_FILE)
    item = {"id": _new_id("q"), "question": question, "about": about, "status": "open", "answer": "",
            "answered_by_run": None, "created_by": "user", "source_run": None, "created_at": runs.now_iso()}
    store["items"].append(item)
    _save_store(config.OPEN_QUESTIONS_FILE, store)
    return item


def create_event(title: str, description: str = "", scope: str = "arc", parent_id: str | None = None,
                 characters: list[str] | None = None, target_run: str = "", category: str = "world") -> dict:
    store = _load_store(config.EVENTS_FILE)
    item = {"id": _new_id("ev"), "title": title, "description": description, "scope": scope,
            "category": category, "parent_id": parent_id, "characters": characters or [], "target_run": target_run,
            "order": 0, "status": "planned", "created_by": "user", "source_run": None,
            "created_at": runs.now_iso()}
    store["items"].append(item)
    _save_store(config.EVENTS_FILE, store)
    return item


def _patch(path, item_id: str, patch: dict) -> None:
    """User edits go to overrides (applied after ledgers, so they always win).
    Deleting a base item removes it outright; deleting a run-created item hides it."""
    _patch_many(path, {item_id: patch})


def _patch_many(path, patches: dict[str, dict]) -> None:
    store = _load_store(path)
    for item_id, patch in patches.items():
        if patch.get("deleted") and any(i["id"] == item_id for i in store["items"]):
            store["items"] = [i for i in store["items"] if i["id"] != item_id]
            store["overrides"].pop(item_id, None)
            if path == config.EVENTS_FILE:
                _drop_from_lanes(item_id)
        else:
            store["overrides"].setdefault(item_id, {}).update(patch)
    _save_store(path, store)


def update_question(item_id: str, patch: dict) -> None:
    if patch.get("answer") and "status" not in patch:
        patch = {**patch, "status": "answered", "answered_by_run": None}
    _patch(config.OPEN_QUESTIONS_FILE, item_id, patch)


def update_event(item_id: str, patch: dict) -> None:
    _patch(config.EVENTS_FILE, item_id, patch)


def delete_question(item_id: str) -> None:
    _patch(config.OPEN_QUESTIONS_FILE, item_id, {"deleted": True})


def delete_event(item_id: str) -> None:
    _patch(config.EVENTS_FILE, item_id, {"deleted": True})


# ---------- hooks ----------

def hooks(exclude_run: str | None = None) -> list[dict]:
    store = _load_store(config.HOOKS_FILE)
    items = OrderedDict((h["id"], {**h}) for h in store["items"])
    for meta in runs.committed_runs():
        if meta["id"] == exclude_run:
            continue
        for entry in runs.read_ledger(meta["id"]):
            if entry.get("kind") == "hook":
                items[entry["id"]] = {
                    "id": entry["id"], "text": entry.get("detail", ""), "about": entry.get("entity", ""),
                    "created_by": entry.get("source", "ai"), "source_run": meta["id"],
                    "created_at": entry.get("created_at"),
                }
    return _apply_overrides(items, store["overrides"])


def create_hook(text: str, about: str = "") -> dict:
    store = _load_store(config.HOOKS_FILE)
    item = {"id": _new_id("h"), "text": text, "about": about, "created_by": "user", "source_run": None,
            "created_at": runs.now_iso()}
    store["items"].append(item)
    _save_store(config.HOOKS_FILE, store)
    return item


def delete_hook(item_id: str) -> None:
    _patch(config.HOOKS_FILE, item_id, {"deleted": True})


# ---------- visual canon: entities and their visual specs (backend/visual.py) ----------

def _entities_file():
    return config.LORE_DIR / "entities.json"


def _visual_fold(exclude_run: str | None = None) -> dict:
    """The visual canon: lore/entities.json, then ledgers in commit order, then its overrides.

    Returns {"entities": id -> entity, "specs": id -> own base spec, "styles": id -> style guide,
    "assets": asset id -> committed asset row data}. A later `entity` row for the same id updates
    it; a later `visual_spec` or `style_guide` row replaces the earlier one (last committed wins).
    Specs, guides and assets whose entity no longer exists (its run was reverted) are dropped.
    """
    store = _load_store(_entities_file())
    ents: "OrderedDict[str, dict]" = OrderedDict()
    for item in store["items"]:
        e = visual.clean_entity(item)
        if e["id"]:
            ents[e["id"]] = {**e, "created_by": item.get("created_by", "user"), "source_run": None,
                             "updated_by_run": None}
    specs: dict[str, dict] = {}
    styles: dict[str, dict] = {}
    assets: dict[str, dict] = {}
    for meta in runs.committed_runs():
        if meta["id"] == exclude_run:
            continue
        for entry in runs.read_ledger(meta["id"]):
            kind = entry.get("kind")
            data = entry.get("data") if isinstance(entry.get("data"), dict) else {}
            if kind == "entity":
                e = visual.clean_entity({**data, "id": entry.get("ref_id")})
                if not e["id"]:
                    continue
                prev = ents.get(e["id"])
                ents[e["id"]] = {**e,
                                 "created_by": prev["created_by"] if prev else entry.get("source", "ai"),
                                 "source_run": prev["source_run"] if prev else meta["id"],
                                 "updated_by_run": meta["id"]}
            elif kind == "visual_spec" and entry.get("ref_id") in ents and (entry.get("change") or "base") == "base":
                specs[entry["ref_id"]] = {**visual.clean_spec(data), "source_run": meta["id"]}
            elif kind == "style_guide" and entry.get("ref_id") in ents:
                styles[entry["ref_id"]] = {**visual.clean_style(data), "samples": list(data.get("samples") or []),
                                           "style_hash": data.get("style_hash") or visual.style_hash(data),
                                           "source_run": meta["id"]}
            elif kind == "asset" and data.get("asset_id"):
                assets[data["asset_id"]] = {**data, "ref_id": entry.get("ref_id"), "run_id": meta["id"]}
    for item_id, patch in store["overrides"].items():
        if item_id not in ents:
            continue
        if patch.get("deleted"):
            del ents[item_id]
        else:
            ents[item_id].update({k: v for k, v in patch.items() if k in ("name", "aliases")})
    return {"entities": ents, "specs": {k: v for k, v in specs.items() if k in ents},
            "styles": {k: v for k, v in styles.items() if k in ents},
            "assets": {k: v for k, v in assets.items() if v.get("ref_id") in ents}}


def _entity_images(entity_id: str, spec_hash: str, assets: dict[str, dict]) -> list[dict]:
    """An entity's pictures in canon, newest design run first. The latest run's images of a role are the
    current ones; earlier runs' are superseded. `stale` is derived, never stored: the image was made
    from a spec (its own or an inherited one) that has changed since."""
    mine = [a for a in assets.values() if a.get("ref_id") == entity_id and a.get("role") != "style_sample"]
    latest: dict[str, str] = {}
    for a in mine:  # the fold is in commit order, so the last run seen per role is the newest
        latest[a.get("role") or ""] = a["run_id"]
    return [{"asset_id": a["asset_id"], "role": a.get("role") or "", "run_id": a["run_id"],
             "superseded": latest[a.get("role") or ""] != a["run_id"],
             "stale": bool((a.get("depicts") or {}).get("spec_hash")) and a["depicts"]["spec_hash"] != spec_hash}
            for a in reversed(mine)]


def entities(exclude_run: str | None = None) -> list[dict]:
    """Every entity with its own spec (or None), its resolved spec and that spec's hash; a style entity
    also carries its guide (`style`, with the sample asset ids that are still in canon)."""
    fold = _visual_fold(exclude_run)
    ents, specs, styles = fold["entities"], fold["specs"], fold["styles"]
    out = []
    for eid, e in ents.items():
        resolved = visual.resolve(eid, ents, specs)
        own = specs.get(eid)
        guide = styles.get(eid)
        h = visual.spec_hash(resolved)
        out.append({**e, "spec": {k: v for k, v in own.items() if k != "source_run"} if own else None,
                    "spec_run": own["source_run"] if own else None,
                    "resolved": resolved, "spec_hash": h, "images": _entity_images(eid, h, fold["assets"]),
                    "style": {**guide, "samples": [s for s in guide["samples"] if s in fold["assets"]]} if guide else None})
    return out


def styles(exclude_run: str | None = None) -> list[dict]:
    """Style entities that have a committed guide."""
    return [{k: e[k] for k in ("id", "name", "aliases", "source_run", "style")} for e in entities(exclude_run)
            if e["type"] == "style" and e["style"]]


def committed_assets(exclude_run: str | None = None) -> dict[str, dict]:
    return _visual_fold(exclude_run)["assets"]


def entity_index(exclude_run: str | None = None) -> dict[str, dict]:
    return {e["id"]: e for e in entities(exclude_run)}


# ---------- character timelines (lanes) and derived story order ----------

WORLD = "World"


def _load_timelines() -> dict:
    p = config.TIMELINES_FILE
    data = json.loads(p.read_text()) if p.exists() else {}
    if not isinstance(data, dict):
        data = {}
    data.setdefault("lanes", {})
    return data


def _save_timelines(data: dict) -> None:
    _save_store(config.TIMELINES_FILE, data)


def _drop_from_lanes(event_id: str) -> None:
    data = _load_timelines()
    if any(event_id in ids for ids in data["lanes"].values()):
        data["lanes"] = {k: [i for i in ids if i != event_id] for k, ids in data["lanes"].items()}
        _save_timelines(data)


def _lane_name(name: str) -> str:
    name = (name or "").strip()
    if not NAME_RE.match(name):
        raise ValueError(f"invalid lane name {name!r}")
    return name


def _dedupe(ids) -> list[str]:
    return list(OrderedDict.fromkeys(ids))


def characters(evs: list[dict] | None = None) -> list[str]:
    """Everyone the universe knows about: event participants, run POVs and people present, named lanes."""
    evs = events() if evs is None else evs
    names: set[str] = set()
    for e in evs:
        names.update(e.get("characters") or [])
    for m in runs.list_runs():
        if m.get("pov"):
            names.add(m["pov"])
        names.update(m.get("characters_present") or [])
    names.update(_load_timelines()["lanes"])
    names.discard(WORLD)
    return sorted(n.strip() for n in names if n and n.strip())


def _in_lane(name: str, e: dict) -> bool:
    if name == WORLD:
        return e.get("category", "world") == "world"
    return name in (e.get("characters") or [])


def effective_lanes(evs: list[dict] | None = None) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """(placed, unplaced) per lane.

    placed: the stored order, restricted to events that still belong on the lane.
    unplaced: events that belong on the lane (the character takes part, or it is a
    world event) but that the author has not put in order yet. Only placed events
    create story order.

    The stored list is never pruned on read, so an event that disappears with a
    reverted run comes back at the same place when the run is restored.
    """
    evs = events() if evs is None else evs
    by_id = {e["id"]: e for e in evs}
    raw = _load_timelines()["lanes"]
    placed: dict[str, list[str]] = {}
    unplaced: dict[str, list[str]] = {}
    for name in [WORLD, *characters(evs)]:
        stored = [i for i in _dedupe(raw.get(name, [])) if i in by_id and _in_lane(name, by_id[i])]
        on = set(stored)
        rest = sorted((e for e in evs if e["id"] not in on and _in_lane(name, e)),
                      key=lambda e: (e.get("order") or 0, e.get("created_at") or ""))
        placed[name] = stored
        unplaced[name] = [e["id"] for e in rest]
    return placed, unplaced


def story_order(lanes: dict[str, list[str]]) -> dict:
    """The partial order implied by every lane, as levels (Kahn's algorithm, one level at a time).

    Events in the same level are unordered relative to each other. If lanes
    contradict each other, the events that could not be placed (the cycle and
    everything after it) are returned in "cycle" instead of raising.
    """
    first_seen: dict[str, int] = {}
    succ: dict[str, set[str]] = defaultdict(set)
    indeg: dict[str, int] = defaultdict(int)
    for ids in lanes.values():
        ids = _dedupe(ids)
        for i in ids:
            first_seen.setdefault(i, len(first_seen))
        for a, b in zip(ids, ids[1:]):
            if b not in succ[a]:
                succ[a].add(b)
                indeg[b] += 1
    ready = sorted((n for n in first_seen if indeg[n] == 0), key=first_seen.get)
    levels: list[list[str]] = []
    while ready:
        levels.append(ready)
        nxt = []
        for n in ready:
            for m in succ[n]:
                indeg[m] -= 1
                if indeg[m] == 0:
                    nxt.append(m)
        ready = sorted(nxt, key=first_seen.get)
    placed = {n for lvl in levels for n in lvl}
    stuck = sorted((n for n in first_seen if n not in placed), key=first_seen.get)
    return {"levels": levels, "cycle": stuck or None}


def timelines_view(exclude_run: str | None = None, evs: list[dict] | None = None) -> dict:
    evs = events(exclude_run) if evs is None else evs
    lanes, unplaced = effective_lanes(evs)
    return {"characters": characters(evs), "lanes": lanes, "unplaced": unplaced, "story_order": story_order(lanes)}


def set_lane(name: str, ids: list[str]) -> dict:
    """Replace a lane's placed order. On a character lane this also sets who takes part:
    events placed on the lane gain the character, events taken off the placed lane lose them.
    Events the character takes part in but that were never placed are left alone."""
    name = _lane_name(name)
    all_evs = events()
    evs = {e["id"]: e for e in all_evs}
    ids = _dedupe(ids)
    unknown = [i for i in ids if i not in evs]
    if unknown:
        raise ValueError(f"unknown event ids {unknown}")
    if name != WORLD:
        before = set(effective_lanes(all_evs)[0].get(name, []))
        after = set(ids)
        patches = {}
        for i in after:
            if name not in evs[i]["characters"]:
                patches[i] = {"characters": [*evs[i]["characters"], name]}
        for i in before - after:
            patches[i] = {"characters": [c for c in evs[i]["characters"] if c != name]}
        if patches:
            _patch_many(config.EVENTS_FILE, patches)
    store = _load_timelines()
    store["lanes"][name] = ids
    _save_timelines(store)
    return timelines_view()


# ---------- present (lore ledger) ----------

def _manual_present() -> list[dict]:
    return json.loads(_manual_file().read_text()) if _manual_file().exists() else []


def _save_manual_present(manual: list[dict]) -> None:
    _manual_file().parent.mkdir(parents=True, exist_ok=True)
    _manual_file().write_text(json.dumps(manual, indent=2, ensure_ascii=False) + "\n")


def _present_overrides_file():
    return config.LORE_DIR / "present_overrides.json"


def _load_present_overrides() -> dict:
    p = _present_overrides_file()
    return json.loads(p.read_text()) if p.exists() else {}


def _save_present_overrides(data: dict) -> None:
    p = _present_overrides_file()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


PRESENT_EDITABLE = ("entity", "change", "detail")


def present_entries(exclude_run: str | None = None) -> list[dict]:
    """All accepted 'lore' entries from committed runs, in commit order, plus run-less manual notes.

    Lore runs the author told to change canon also carry `revise` rows (a new version of a fact, which
    takes the old one's place and keeps its own id) and `retire` rows (the fact is gone). They apply in
    commit order after every fact is known, so a run can revise a manual note too. A revise whose target
    is no longer there (its run reverted) stands on its own; a retire of a missing fact does nothing.
    User edits/deletions in present_overrides.json are applied last, so they always win."""
    out, ops = [], []
    for meta in runs.committed_runs():
        if meta["id"] == exclude_run:
            continue
        for entry in runs.read_ledger(meta["id"]):
            row = {**entry, "run_id": meta["id"], "run_title": meta.get("title")}
            if entry.get("kind") == "lore":
                out.append(row)
            elif entry.get("kind") in ("revise", "retire"):
                ops.append(row)
    out.extend({**e, "run_id": None, "run_title": "manual"} for e in _manual_present())
    for op in ops:
        at = next((i for i, e in enumerate(out) if e.get("id") and e.get("id") == op.get("ref_id")), None)
        if op["kind"] == "retire":
            if at is not None:
                del out[at]
        elif at is None:
            out.append(op)
        else:
            out[at] = {**op, "replaces": op["ref_id"]}
    overrides = _load_present_overrides()
    result = []
    for e in out:
        patch = overrides.get(e.get("id"))
        if patch:
            if patch.get("deleted"):
                continue
            e.update({k: v for k, v in patch.items() if k in PRESENT_EDITABLE})
            e["edited"] = True
        result.append(e)
    return result


def update_present_entry(entry_id: str, patch: dict) -> None:
    clean = {k: v for k, v in patch.items() if k in PRESENT_EDITABLE}
    if not clean:
        raise ValueError(f"nothing to update; editable fields are {', '.join(PRESENT_EDITABLE)}")
    if any(not isinstance(v, str) for v in clean.values()):
        raise ValueError("fields must be strings")
    if "detail" in clean and not clean["detail"].strip():
        raise ValueError("a fact needs detail; delete it instead")
    manual = _manual_present()
    for e in manual:
        if e.get("id") == entry_id:
            e.update(clean)
            _save_manual_present(manual)
            return
    if not any(e.get("id") == entry_id for e in present_entries()):
        raise ValueError(f"unknown present entry {entry_id!r}")
    overrides = _load_present_overrides()
    overrides.setdefault(entry_id, {}).update(clean)
    _save_present_overrides(overrides)


def delete_present_entry(entry_id: str) -> None:
    manual = _manual_present()
    if any(e.get("id") == entry_id for e in manual):
        _save_manual_present([e for e in manual if e.get("id") != entry_id])
        return
    if not any(e.get("id") == entry_id for e in present_entries()):
        raise ValueError(f"unknown present entry {entry_id!r}")
    overrides = _load_present_overrides()
    overrides[entry_id] = {"deleted": True}
    _save_present_overrides(overrides)


def materialize_present(exclude_run: str | None = None) -> str:
    grouped: "OrderedDict[str, list[dict]]" = OrderedDict()
    for e in present_entries(exclude_run):
        grouped.setdefault(e.get("entity") or "General", []).append(e)
    if not grouped:
        return "(nothing has changed yet)"
    lines = []
    for entity, entries in grouped.items():
        lines.append(f"### {entity}")
        for e in entries:
            # The fact's id, so an agent told to change canon can name the entry it replaces.
            tag = f"{e.get('id') or e['run_id'] or 'manual'} · {e.get('source', 'ai')}"
            change = f"{e['change']}: " if e.get("change") else ""
            lines.append(f"- [{tag}] {change}{e.get('detail', '')}")
        lines.append("")
    return "\n".join(lines).strip()


def add_manual_entry(entry: dict, run_id: str | None = None) -> dict:
    clean = {
        "kind": entry.get("kind", "lore"),
        "entity": entry.get("entity", ""),
        "change": entry.get("change", ""),
        "detail": entry.get("detail", ""),
        "ref_id": entry.get("ref_id", ""),
        "source": "user",
        "created_at": runs.now_iso(),
    }
    if run_id:
        ledger = runs.read_ledger(run_id)
        clean["id"] = f"{run_id}-u{len(ledger) + 1}"
        ledger.append(clean)
        runs.write_ledger(run_id, ledger)
    else:
        manual = _manual_present()
        clean["id"] = _new_id("m")
        manual.append(clean)
        _save_manual_present(manual)
    return clean


# ---------- revert / restore ----------

def _later_conflicts(run_id: str) -> list[str]:
    target = runs.read_meta(run_id)
    ledger = runs.read_ledger(run_id)
    names = {e.get("entity") for e in ledger if e.get("entity")}
    # Entities this run created: later runs that build on them lose their footing when it is reverted.
    created = {e.get("ref_id") for e in ledger if e.get("kind") == "entity" and e.get("change") == "create"}
    # Facts this run wrote: a later run that revised or retired one changed this run's work.
    own_facts = {e.get("id") for e in ledger if e.get("kind") in ("lore", "revise") and e.get("id")}
    warnings = []
    order = lambda m: (m.get("committed_at") or "", m["id"])  # noqa: E731  same key as committed_runs()
    for meta in runs.committed_runs():
        if meta["id"] == run_id or order(meta) <= order(target):
            continue
        for e in runs.read_ledger(meta["id"]):
            data = e.get("data") if isinstance(e.get("data"), dict) else {}
            uses = {*(data.get("parents") or []), *(data.get("marks") or []), data.get("of") or ""} & created
            if e.get("kind") in ("revise", "retire") and e.get("ref_id") in own_facts:
                did = "revised" if e["kind"] == "revise" else "retired"
                warnings.append(f"{meta['id']} {did} {e['ref_id']}, a fact this run wrote; "
                                + ("its new version stays in canon on its own" if did == "revised"
                                   else "it stays out of canon either way"))
            elif e.get("kind") in ("entity", "visual_spec") and (e.get("ref_id") in created or uses):
                via = f" (uses {', '.join(sorted(uses))})" if uses else ""
                warnings.append(f"{meta['id']} builds on {e.get('ref_id')} {e.get('kind').replace('_', ' ')}{via}, "
                                "which this run created; it drops out of canon until this run is restored")
            elif e.get("entity") in names:
                warnings.append(f"{meta['id']} also changed {e['entity']}: {e.get('change', '')} {e.get('detail', '')}".strip())
    return warnings


def revert_run(run_id: str) -> list[str]:
    meta = runs.read_meta(run_id)
    if meta["status"] != "committed":
        raise ValueError(f"run {run_id} is {meta['status']}, only committed runs can be reverted")
    warnings = _later_conflicts(run_id)
    warnings += _undo_prehistory(run_id)
    runs.update_meta(run_id, status="reverted")
    runs.compile_manuscript()
    return warnings


def restore_run(run_id: str) -> list[str]:
    meta = runs.read_meta(run_id)
    if meta["status"] != "reverted":
        raise ValueError(f"run {run_id} is {meta['status']}, not reverted")
    warnings = _redo_prehistory(run_id)
    runs.update_meta(run_id, status="committed")
    runs.compile_manuscript()
    return warnings


# ---------- canon bundle handed to every node ----------

def build_canon(run_id: str) -> dict:
    chapters = [m for m in runs.committed_chapters() if m["id"] != run_id]
    questions, evs = _effective(exclude_run=run_id)
    return {
        "prehistory": all_prehistory(),
        "present_lore": materialize_present(exclude_run=run_id),
        "open_questions": questions,
        "events": evs,
        "timelines": timelines_view(run_id, evs),
        "visuals": [{k: e[k] for k in ("id", "type", "name", "aliases", "parents", "marks", "of", "spec", "resolved",
                                        "spec_hash", "style")}
                    for e in entities(exclude_run=run_id)],
        "previous_summaries": [
            {"run_id": m["id"], "order": m.get("order"), "title": m.get("title"), "pov": m.get("pov"),
             "summary": runs.read_artifact(m["id"], "summary")}
            for m in chapters
        ],
    }
