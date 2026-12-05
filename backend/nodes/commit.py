"""Commit: writes the approved ledger entries and the run's artifacts to disk and marks the run committed."""

from __future__ import annotations

import json

from .. import assets, logbus, lore, runs, visual
from ..arcplan import render_plan
from ..state import COMMITTED, RunState


async def commit(state: RunState) -> dict:
    run_id = state["run_id"]
    accepted = [e for e in state.get("proposed_ledger") or [] if e.get("accepted", True)]
    # Accepted images go to runs/<id>/assets/ (Git LFS) first: if a file is missing this raises before
    # the ledger is written, so the run stays uncommitted and Retry can try again.
    kept_assets = [(e.get("data") or {}).get("asset_id") for e in accepted if e.get("kind") == "asset"]
    if kept_assets:
        assets.promote(run_id, [a for a in kept_assets if a])
    # Prehistory edits the author kept rewrite passages of lore/prehistory/*.md, all or none, also before
    # the ledger: a passage edited away since the gate raises here and the run stays uncommitted.
    lore.apply_prehistory_edits(run_id, [e for e in accepted if e.get("kind") == "prehistory_edit"])
    ledger = []
    for i, e in enumerate(accepted, 1):
        entry = {k: v for k, v in e.items() if k != "accepted"}
        entry["id"] = f"{run_id}-{i}"
        entry.setdefault("source", "ai")
        entry["created_at"] = runs.now_iso()
        ledger.append(entry)
    runs.write_ledger(run_id, ledger)
    runs.write_artifact(run_id, "summary", state.get("summary", ""))
    runs.write_artifact(run_id, "research", state.get("research_notes", ""))
    runs.write_artifact(run_id, "notes", state.get("author_research_notes", ""))
    if state.get("run_type") == "chapter":
        runs.write_artifact(run_id, "prose", state.get("draft_prose", ""))
    if state.get("run_type") == "plan_arc":
        runs.write_artifact(run_id, "plan", render_plan(state.get("arc_plan")))
    if state.get("run_type") == "lore":
        runs.write_artifact(run_id, "lore", state.get("lore_doc", ""))
    if state.get("run_type") == "design":
        spec = visual.clean_spec(state.get("visual_spec"))
        runs.write_artifact(run_id, "spec", json.dumps(spec, indent=2, ensure_ascii=False) + "\n")
    if state.get("run_type") == "style":
        guide = visual.clean_style(state.get("style_guide"))
        runs.write_artifact(run_id, "style", json.dumps(guide, indent=2, ensure_ascii=False) + "\n")
    runs.update_meta(run_id, status="committed", committed_at=runs.commit_stamp(),
                     characters_present=state.get("characters_present") or [])
    if state.get("run_type") == "chapter":
        runs.compile_manuscript()
    logbus.log(run_id, f"commit: {len(ledger)} ledger entries written")
    return {"review_status": COMMITTED}
