"""Run state the command bar can edit: exported as files, read back into the checkpoint.

A run's working text (the proposals at the research gate, the lore document at the
outline gate, a finished run's summary...) lives in its LangGraph checkpoint, and the
Sandbox shows that copy. Gates and commit also write it back to the run's folder, so an
edit made only on disk would look like it failed and be overwritten on the next resume.

Before a command, each run that is paused at a gate or has finished gets its fields
written to runs/<id>/_draft/<field>.md|json, where the agent edits them like any other
file. Afterwards the changed fields are applied with aupdate_state, as if the last node
had produced them, which is what resume does with gate edits: before a gate that node is
always the maestro, so the run stays paused at the same gate; after the end it is commit,
so the run stays finished.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from typing import Any

from . import config, runs

DRAFT_DIR = "_draft"
TEXT_FIELDS = ("research_notes", "chapter_outline", "lore_doc", "draft_prose", "critique_notes", "summary",
               "author_research_notes")
# research_notes is re-rendered from background + proposals at the research gate, so those go too.
JSON_FIELDS = ("research_background", "research_proposals", "research_proposals_cut", "arc_plan", "proposed_ledger",
               "visual_spec", "style_guide")
# Kept in meta.json / brief.md as well as in state. The agent edits the files; changes are copied into state.
# Never exported: draft_history and usage are append-only reducers, so writing them would add, not replace.
META_FIELDS = ("title", "pov", "characters_present")


@dataclass
class Draft:
    run_id: str
    as_node: str  # the node the update is written as: "maestro" before a gate, "commit" once finished
    where: str  # for the prompt: "paused at human_gate_outline" or "finished"
    fields: dict[str, Any] = field(default_factory=dict)  # exported field -> value before the command
    mirrors: dict[str, Any] = field(default_factory=dict)  # META_FIELDS / brief present in state -> value


def _cfg(run_id: str) -> dict:
    return {"configurable": {"thread_id": run_id}}


def _suffix(name: str) -> str:
    return ".json" if name in JSON_FIELDS else ".md"


def draft_rel(run_id: str, name: str) -> str:
    return f"{config.RUNS_DIR.name}/{run_id}/{DRAFT_DIR}/{name}{_suffix(name)}"


def is_draft(rel: str) -> bool:
    return f"/{DRAFT_DIR}/" in rel


def as_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, indent=2, ensure_ascii=False) + "\n"


def _parse(name: str, text: str) -> Any:
    return json.loads(text) if name in JSON_FIELDS else text


def cleanup() -> None:
    if config.RUNS_DIR.exists():
        for d in config.RUNS_DIR.glob(f"*/{DRAFT_DIR}"):
            shutil.rmtree(d, ignore_errors=True)


async def export(graph, warnings: list[str]) -> list[Draft]:
    """Write the editable state of every run paused at a gate or finished to its _draft folder."""
    from .graph import GATES

    cleanup()
    drafts = []
    for meta in runs.list_runs():
        rid = meta["id"]
        st = await graph.aget_state(_cfg(rid))
        values = dict(st.values or {})
        if not values:
            continue  # not started: everything it has is on disk (brief.md, meta.json)
        nxt = list(st.next or [])
        if not nxt:
            d = Draft(rid, "commit", "finished")  # commit is the only node that leads to END
        elif len(nxt) == 1 and nxt[0] in GATES:
            d = Draft(rid, "maestro", f"paused at {nxt[0]}")
        else:
            warnings.append(f"{rid} stopped mid-step ({', '.join(nxt)}); its in-progress state was not edited. "
                            "Retry or cancel it, then run the command again if it needs the change.")
            continue
        folder = runs.run_dir(rid) / DRAFT_DIR
        for name in (*TEXT_FIELDS, *JSON_FIELDS):
            v = values.get(name)
            if (name in TEXT_FIELDS and isinstance(v, str) and v.strip()) or \
               (name in JSON_FIELDS and isinstance(v, (list, dict)) and v):
                folder.mkdir(parents=True, exist_ok=True)
                (folder / f"{name}{_suffix(name)}").write_text(as_text(v))
                d.fields[name] = v
        d.mirrors = {k: values[k] for k in (*META_FIELDS, "brief") if k in values}
        if d.fields or d.mirrors:
            drafts.append(d)
    return drafts


def check(drafts: list[Draft], before: dict[str, str], after: dict[str, str]) -> str | None:
    """A reason the edited drafts can't go back into state (JSON validity is checked by the caller)."""
    for d in drafts:
        for name, old in d.fields.items():
            rel = draft_rel(d.run_id, name)
            if before.get(rel) == after.get(rel):
                continue
            if rel not in after:
                return f"{rel} was removed"
            new = _parse(name, after[rel])
            if type(new) is not type(old):
                return f"{rel} must stay a JSON {type(old).__name__}"
    return None


def _changes(d: Draft, before: dict[str, str], after: dict[str, str]) -> list[dict]:
    out = []
    for name, old in d.fields.items():
        rel = draft_rel(d.run_id, name)
        if before.get(rel) != after.get(rel):
            out.append({"field": name, "before": old, "after": _parse(name, after[rel])})
    run = f"{config.RUNS_DIR.name}/{d.run_id}"
    meta_rel, brief_rel = f"{run}/meta.json", f"{run}/brief.md"
    if before.get(meta_rel) != after.get(meta_rel):
        old_meta, new_meta = json.loads(before[meta_rel]), json.loads(after[meta_rel])
        for k in META_FIELDS:
            if k in d.mirrors and old_meta.get(k) != new_meta.get(k):
                out.append({"field": k, "before": d.mirrors[k], "after": new_meta.get(k)})
    if "brief" in d.mirrors and before.get(brief_rel) != after.get(brief_rel) and brief_rel in after:
        out.append({"field": "brief", "before": d.mirrors["brief"], "after": after[brief_rel]})
    return [{**c, "run_id": d.run_id, "as_node": d.as_node} for c in out if c["before"] != c["after"]]


async def apply(graph, drafts: list[Draft], before: dict[str, str], after: dict[str, str]) -> list[dict]:
    """Write the changed fields into each run's checkpoint. Returns them, for the record and Undo."""
    plans = [(d, _changes(d, before, after)) for d in drafts]  # all parsed before any checkpoint is touched
    applied = []
    for d, changes in plans:
        if changes:
            await graph.aupdate_state(_cfg(d.run_id), {c["field"]: c["after"] for c in changes}, as_node=d.as_node)
            applied += changes
    return applied


def _by_run(changes: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for c in changes:
        out.setdefault(c["run_id"], []).append(c)
    return out


async def conflicts(graph, changes: list[dict]) -> list[str]:
    """State fields that no longer hold what the command left there (edited or regenerated since)."""
    out = []
    for rid, cs in _by_run(changes).items():
        values = dict((await graph.aget_state(_cfg(rid))).values or {})
        out += [f"{config.RUNS_DIR.name}/{rid}/{c['field']} (run state)" for c in cs if values.get(c["field"]) != c["after"]]
    return out


async def restore(graph, changes: list[dict]) -> None:
    for rid, cs in _by_run(changes).items():
        await graph.aupdate_state(_cfg(rid), {c["field"]: c["before"] for c in cs}, as_node=cs[0]["as_node"])
