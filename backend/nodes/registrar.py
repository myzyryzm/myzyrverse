"""Registrar: turns a design or style run's approved result into ledger rows. Code only, no LLM.

Design runs: the entity, its visual spec and one `asset` row per image picked at the last image
stage (the locked concept). Style runs: the style entity, its guide and one
`asset` row per picked sample. The archivist is not used for these runs: restating a structured
spec as free-text lore would give canon two records of the same look. The author can still add
lore, questions or hooks at the ledger gate by hand.
"""

from __future__ import annotations

from .. import assets, logbus, visual
from ..state import PENDING_LEDGER_REVIEW, RunState


def _picked(state: RunState, stage: str) -> list[dict]:
    recs = [assets.record(a) for a in (state.get("image_picks") or {}).get(stage) or []]
    return [r for r in recs if r and r.get("file")]


async def registrar(state: RunState) -> dict:
    entity = visual.clean_entity(state.get("entity_draft"))
    known = {e["id"]: e for e in (state.get("canon") or {}).get("visuals") or []}
    if state.get("run_type") == "style":
        guide = visual.clean_style(state.get("style_guide"))
        rows = visual.style_rows(entity, guide, _picked(state, "sample"), known.get(entity["id"]))
        summary = guide["summary"] or f"Style guide for {entity['name']}."
    else:
        spec = visual.clean_spec(state.get("visual_spec"))
        # The picks of the last image stage go to canon with the spec: the locked concept, or the chosen
        # sketches when the run stopped at sketches.
        stages = state.get("image_stages") or []
        images = _picked(state, stages[-1]) if stages else []
        resolved = visual.resolve_draft(entity, spec, list(known.values()))
        rows = visual.ledger_rows(entity, spec, known.get(entity["id"]), images, visual.spec_hash(resolved))
        summary = spec["summary"] or f"Visual spec for {entity['name']}."
    logbus.log(state.get("run_id"), f"registrar: {len(rows)} ledger row(s) for {entity['id']}")
    return {
        "proposed_ledger": rows,
        "summary": summary,
        # Only a named character belongs on the timelines; kits, archetypes, items and styles don't.
        "characters_present": [entity["name"]] if entity["type"] == "character" else [],
        "review_status": PENDING_LEDGER_REVIEW,
        "author_notes": "",
    }
