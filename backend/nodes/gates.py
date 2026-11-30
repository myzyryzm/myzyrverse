"""Human gates. The graph pauses *before* each of these (interrupt_before).

While paused, the UI may edit state (graph.aupdate_state). When you resume,
the gate runs: it saves the possibly-edited artifact to the run dir and marks
the phase approved so the Maestro moves on.
"""

from __future__ import annotations

import json

from .. import logbus, runs, visual
from ..arcplan import clean_plan, render_plan
from ..state import FINAL_APPROVED, IMAGE_APPROVED, LEDGER_APPROVED, OUTLINE_APPROVED, RESEARCH_APPROVED, RunState
from .researchers import render_research, render_sources


def _save_notes(state: RunState) -> None:
    """The author's research notes are editable at every gate, so every gate saves them."""
    runs.write_artifact(state["run_id"], "notes", state.get("author_research_notes", ""))


async def human_gate_research(state: RunState) -> dict:
    _save_notes(state)
    update = {"review_status": RESEARCH_APPROVED, "author_notes": ""}
    proposals = state.get("research_proposals") or []
    background = state.get("research_background") or []
    if proposals or background:
        # Re-render with the author's decisions: rejected proposals drop out, notes and answers go in.
        update["research_notes"] = render_research(background, proposals)
        runs.write_artifact(state["run_id"], "sources", render_sources(state.get("research_sources") or []))
        runs.write_artifact(state["run_id"], "proposals", json.dumps(proposals, indent=2, ensure_ascii=False) + "\n")
        counts = {d: sum(p.get("decision") == d for p in proposals) for d in ("accepted", "maybe", "rejected", "pending", "modified")}
        logbus.log(state["run_id"], "gate: proposals " + ", ".join(f"{n} {d}" for d, n in counts.items() if n))
    runs.write_artifact(state["run_id"], "research", update.get("research_notes", state.get("research_notes", "")))
    logbus.log(state["run_id"], "gate: research approved")
    return update


async def human_gate_outline(state: RunState) -> dict:
    _save_notes(state)
    if state.get("run_type") == "plan_arc":
        plan = clean_plan(state.get("arc_plan"))  # the author may have blanked titles or characters
        runs.write_artifact(state["run_id"], "plan", render_plan(plan))
        logbus.log(state["run_id"], f"gate: arc plan approved with {len(plan['milestones'])} milestone(s)")
        return {"arc_plan": plan, "review_status": OUTLINE_APPROVED, "author_notes": ""}
    if state.get("run_type") == "design":
        spec = visual.clean_spec(state.get("visual_spec"))  # the author may have blanked rows
        runs.write_artifact(state["run_id"], "spec", json.dumps(spec, indent=2, ensure_ascii=False) + "\n")
        logbus.log(state["run_id"], f"gate: visual spec approved ({visual.spec_hash(spec)})")
        return {"visual_spec": spec, "entity_draft": visual.clean_entity(state.get("entity_draft")),
                "review_status": OUTLINE_APPROVED, "author_notes": ""}
    if state.get("run_type") == "style":
        guide = visual.clean_style(state.get("style_guide"))
        runs.write_artifact(state["run_id"], "style", json.dumps(guide, indent=2, ensure_ascii=False) + "\n")
        logbus.log(state["run_id"], f"gate: style guide approved ({visual.style_hash(guide)})")
        return {"style_guide": guide, "entity_draft": visual.clean_entity(state.get("entity_draft")),
                "review_status": OUTLINE_APPROVED, "author_notes": ""}
    if state.get("run_type") == "lore":
        runs.write_artifact(state["run_id"], "lore", state.get("lore_doc", ""))
    elif state.get("run_type") == "chapter":
        runs.write_artifact(state["run_id"], "outline", state.get("chapter_outline", ""))
    logbus.log(state["run_id"], "gate: outline approved")
    return {"review_status": OUTLINE_APPROVED, "author_notes": ""}


async def human_gate_final(state: RunState) -> dict:
    _save_notes(state)
    runs.write_artifact(state["run_id"], "prose", state.get("draft_prose", ""))
    runs.write_artifact(state["run_id"], "critique", state.get("critique_notes", ""))
    logbus.log(state["run_id"], "gate: final prose approved")
    return {"review_status": FINAL_APPROVED, "author_notes": ""}


async def human_gate_image(state: RunState) -> dict:
    """Records the author's picks for the current image stage (checked by /resume) and approves the stage.

    Edits, mixes and more images never pass through here: the image-action endpoint queues them as if
    this gate had run, so the run generates them and pauses here again.
    """
    _save_notes(state)
    stage = state.get("image_stage") or ""
    ok = {c["id"] for c in state.get("image_candidates") or [] if c.get("stage") == stage and c.get("status") == "ok"}
    picked = [a for a in state.get("image_selection") or [] if a in ok]
    logbus.log(state["run_id"], f"gate: {stage} approved with {', '.join(picked) or 'no images'}")
    return {"image_picks": {**(state.get("image_picks") or {}), stage: picked}, "image_selection": [],
            "review_status": IMAGE_APPROVED, "author_notes": ""}


async def human_gate_ledger(state: RunState) -> dict:
    _save_notes(state)
    logbus.log(state["run_id"], "gate: ledger approved")
    return {"review_status": LEDGER_APPROVED, "author_notes": ""}
