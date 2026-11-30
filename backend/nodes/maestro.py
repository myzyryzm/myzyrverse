"""The Maestro: a deterministic router (no LLM).

It reads the state and decides what runs next. Gates are real nodes; the graph
is compiled with interrupt_before on them, so routing to a gate pauses the run
until the UI resumes it. Each gate flips review_status to an *_APPROVED value,
which is what lets the Maestro move past it on the next pass.
"""

from __future__ import annotations

from .. import config, logbus
from ..state import (
    COMMITTED, FINAL_APPROVED, IMAGE_APPROVED, IMAGE_WORKING, LEDGER_APPROVED, OUTLINE_APPROVED, PENDING_FINAL_REVIEW,
    PENDING_IMAGE_REVIEW, PENDING_LEDGER_REVIEW, PENDING_OUTLINE_REVIEW, PENDING_RESEARCH_EDIT, PENDING_RESEARCH_REVIEW,
    RESEARCH_APPROVED, RESEARCHING, RunState,
)

END = "__end__"
# Visual run types and the document their designer writes (reviewed at the outline gate).
VISUAL_DOC = {"design": "visual_spec", "style": "style_guide"}


def decide(state: RunState) -> dict:
    """Pure routing decision: returns the partial state update including next_steps."""
    run_type = state.get("run_type", "chapter")
    status = state.get("review_status", "")

    if not state.get("research_complete"):
        chosen = [r for r in state.get("researchers") or [] if r in config.RESEARCHERS]
        if chosen:
            return {"next_steps": chosen, "review_status": RESEARCHING}
        # No researchers ticked: skip research and its gate entirely.
        skipped = {"research_complete": True, "research_notes": state.get("research_notes", ""),
                   "review_status": RESEARCH_APPROVED}
        return {**skipped, **decide({**state, **skipped})}

    if status == PENDING_RESEARCH_EDIT:
        return {"next_steps": "research_editor"}
    if status == PENDING_RESEARCH_REVIEW:
        return {"next_steps": "human_gate_research"}
    if status == PENDING_LEDGER_REVIEW:
        return {"next_steps": "human_gate_ledger"}
    if status == LEDGER_APPROVED:
        return {"next_steps": "commit"}
    if status == COMMITTED:
        return {"next_steps": END}

    if run_type == "research":
        return {"next_steps": "archivist"}

    if run_type == "plan_arc":
        if not state.get("arc_plan"):
            return {"next_steps": "arcmaster"}
        if status == PENDING_OUTLINE_REVIEW:
            return {"next_steps": "human_gate_outline"}
        return {"next_steps": "archivist"}

    if run_type == "lore":
        if not state.get("lore_doc"):
            return {"next_steps": "loremaster"}
        if status == PENDING_OUTLINE_REVIEW:
            return {"next_steps": "human_gate_outline"}
        return {"next_steps": "archivist"}

    if run_type in VISUAL_DOC:
        # The designer writes the spec (design) or style guide (style), reviewed at the outline gate; then each
        # image stage in turn; then the registrar (code, no LLM) turns the approved result into ledger rows.
        if not state.get(VISUAL_DOC[run_type]) or status == RESEARCH_APPROVED:
            return {"next_steps": "designer"}
        if status == PENDING_OUTLINE_REVIEW:
            return {"next_steps": "human_gate_outline"}
        return _image_route(state)

    if run_type != "chapter":  # never fall through to the chapter pipeline by accident
        raise ValueError(f"no route for run type {run_type!r}")

    # chapter
    if not state.get("chapter_outline"):
        return {"next_steps": "weaver"}
    if status == PENDING_OUTLINE_REVIEW:
        return {"next_steps": "human_gate_outline"}
    if status == PENDING_FINAL_REVIEW:
        return {"next_steps": "human_gate_final"}
    if status == FINAL_APPROVED:
        return {"next_steps": "archivist"}
    if status != OUTLINE_APPROVED:
        return {"next_steps": "weaver"}

    if not state.get("draft_prose"):
        return {"next_steps": "writer"}
    if not state.get("critique_verdict"):
        return {"next_steps": "grand_critic"}

    revisions = state.get("revision_count", 0)
    if state["critique_verdict"] == "FAILED" and revisions < config.MAX_REVISIONS:
        # Keep critique_notes so the writer knows what to fix; keep the old draft in history.
        return {
            "next_steps": "writer",
            "draft_history": [state["draft_prose"]],
            "draft_prose": "",
            "critique_verdict": "",
            "revision_count": revisions + 1,
        }
    return {"next_steps": "human_gate_final", "review_status": PENDING_FINAL_REVIEW}


def next_stage(stages: list[str], current: str | None) -> str | None:
    """The stage after `current` (the first when `current` is None), or None when all are done."""
    if not current:
        return stages[0] if stages else None
    i = stages.index(current) + 1 if current in stages else len(stages)
    return stages[i] if i < len(stages) else None


def _image_route(state: RunState) -> dict:
    """Image stages, one after another: art director (prompt and first job) -> image_gen -> image gate.

    Image actions at the gate (edit, mix, more) queue jobs and set IMAGE_WORKING, so the run comes
    back here, generates them and returns to the same gate. Approving the gate moves to the next stage.
    """
    status = state.get("review_status", "")
    stages = state.get("image_stages") or []
    if status == PENDING_IMAGE_REVIEW:
        return {"next_steps": "human_gate_image"}
    if status in (OUTLINE_APPROVED, IMAGE_APPROVED):
        nxt = next_stage(stages, state.get("image_stage") if status == IMAGE_APPROVED else None)
        if nxt is None:
            return {"next_steps": "registrar"}
        return {"next_steps": "art_director", "image_stage": nxt, "image_prompt": "", "image_jobs": [],
                "image_fresh": [], "image_notice": "", "review_status": IMAGE_WORKING}
    if status == IMAGE_WORKING:
        if not state.get("image_prompt"):
            return {"next_steps": "art_director"}
        if state.get("image_jobs"):
            return {"next_steps": "image_gen"}
        return {"next_steps": "human_gate_image", "review_status": PENDING_IMAGE_REVIEW}
    raise ValueError(f"no image route for status {status!r}")


# The LLM nodes that run after resuming past a gate, until the next pause. Mirrors decide();
# "start" is an unstarted run with no researchers ticked (research is skipped).
_AFTER: dict[str, dict[str, list[str]]] = {
    "human_gate_research": {"chapter": ["weaver"], "research": ["archivist"],
                            "plan_arc": ["arcmaster"], "lore": ["loremaster"], "design": ["designer"],
                            "style": ["designer"]},
    "human_gate_outline": {"chapter": ["writer", "grand_critic"], "plan_arc": ["archivist"], "lore": ["archivist"]},
    "human_gate_final": {"chapter": ["archivist"]},
}
_AFTER["start"] = _AFTER["human_gate_research"]


def llm_nodes_after(gate: str, run_type: str, values: dict | None = None) -> list[str]:
    if run_type in VISUAL_DOC and gate in ("human_gate_outline", "human_gate_image"):
        # Past the outline gate the first image stage starts; past an image gate, the next. Each stage opens
        # with the art director; when none is left the registrar (code) runs.
        v = values or {}
        current = v.get("image_stage") if gate == "human_gate_image" else None
        return ["art_director"] if next_stage(v.get("image_stages") or [], current) else []
    return list(_AFTER.get(gate, {}).get(run_type, []))


async def maestro(state: RunState) -> dict:
    update = decide(state)
    nxt = update["next_steps"]
    msg = {
        "writer": f"maestro: -> writer (revision {update.get('revision_count', state.get('revision_count', 0))})"
        if update.get("revision_count") else "maestro: -> writer",
    }.get(nxt if isinstance(nxt, str) else "", f"maestro: -> {nxt if isinstance(nxt, str) else ', '.join(nxt)}")
    logbus.log(state.get("run_id"), msg)
    return update


def route(state: RunState):
    return state["next_steps"]
