"""Registrar: turns a design run's approved entity and spec into ledger rows. Code only, no LLM.

The archivist is not used for design runs: restating a structured spec as free-text lore would
give canon two records of the same look. The author can still add lore, questions or hooks at
the ledger gate by hand.
"""

from __future__ import annotations

from .. import logbus, visual
from ..state import PENDING_LEDGER_REVIEW, RunState


async def registrar(state: RunState) -> dict:
    entity = visual.clean_entity(state.get("entity_draft"))
    spec = visual.clean_spec(state.get("visual_spec"))
    known = {e["id"]: e for e in (state.get("canon") or {}).get("visuals") or []}
    rows = visual.ledger_rows(entity, spec, known.get(entity["id"]))
    logbus.log(state.get("run_id"), f"registrar: {len(rows)} ledger row(s) for {entity['id']}")
    return {
        "proposed_ledger": rows,
        "summary": spec["summary"] or f"Visual spec for {entity['name']}.",
        # Only a named character belongs on the timelines; kits, archetypes and items don't.
        "characters_present": [entity["name"]] if entity["type"] == "character" else [],
        "review_status": PENDING_LEDGER_REVIEW,
        "author_notes": "",
    }
