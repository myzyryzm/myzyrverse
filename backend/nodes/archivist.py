"""Archivist: proposes ledger entries (lore changes, answers, new questions, event progress) for the ledger gate."""

from __future__ import annotations

from .. import logbus
from ..arcplan import milestone_entries, render_plan
from ..state import PENDING_LEDGER_REVIEW, RunState
from .common import build_prompt, call, system_prompt, usage
from .loremaster import doc_list

ENTRY_KINDS = ["lore", "answer", "new_question", "event_update", "sub_event"]

ARCHIVIST_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["summary", "characters_present", "entries"],
    "properties": {
        "summary": {"type": "string"},
        "characters_present": {"type": "array", "items": {"type": "string"}},
        "entries": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["kind", "entity", "change", "detail", "ref_id", "characters", "confidence"],
                "properties": {
                    "kind": {"type": "string", "enum": ENTRY_KINDS},
                    "entity": {"type": "string"},
                    "change": {"type": "string"},
                    "detail": {"type": "string"},
                    "ref_id": {"type": "string"},
                    "characters": {"type": "array", "items": {"type": "string"}},
                    "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
                },
            },
        },
    },
}


def doc_entries(doc: str, about: str, known_questions: set[str]) -> list[dict]:
    """Every proposed open question and hook in a lore document, as ledger rows ticked by default.

    Read straight from the document rather than by the model, so none is dropped or reworded.
    The author unticks the ones they don't want at the ledger gate.
    """
    def row(kind: str, text: str) -> dict:
        return {"kind": kind, "entity": about, "change": "", "detail": text, "ref_id": "", "characters": [],
                "confidence": "medium", "source": "ai", "accepted": True}
    rows = [row("new_question", q) for q in doc_list(doc, "Proposed open questions")
            if q.strip().lower() not in known_questions]
    return rows + [row("hook", h) for h in doc_list(doc, "Hooks")]


async def archivist(state: RunState) -> dict:
    run_type = state.get("run_type")
    if run_type == "chapter":
        sections = [("Final chapter prose", state.get("draft_prose", ""))]
        task = "Propose ledger entries for what this chapter establishes, plus the summary and characters present."
    elif run_type == "plan_arc":
        sections = [("Approved research", state.get("research_notes", "")),
                    ("Approved arc plan", render_plan(state.get("arc_plan")))]
        task = ("This was an arc plan. Its milestones are added as sub_event entries automatically: do not propose "
                "sub_event, lore or event_update entries. Propose new_question entries for anything the plan depends "
                "on that canon leaves open, and answer entries if the plan settles an open question. "
                "characters_present = the characters the milestones involve.")
    elif run_type == "lore":
        sections = [("Approved research", state.get("research_notes", "")),
                    ("Approved lore document", state.get("lore_doc", ""))]
        task = ("This was a lore run: the author approved the lore document above and may adopt it into prehistory "
                "themselves, so do not restate its background as lore entries. Propose lore entries only for things it "
                "makes true in the present of the story that canon does not already say, answer entries for open "
                "questions it settles. What the author's brief states is settled, as the document's body is. "
                "Do not propose entries for the document's Proposed open questions or its Hooks: those "
                "are added automatically. Do not propose event_update or sub_event entries. characters_present = the "
                "characters the document is about.")
    else:
        sections = [("Approved research", state.get("research_notes", ""))]
        task = ("This was a research run, not a chapter. Propose lore entries only for things the author's brief and the "
                "approved research settle about this universe, answers to open questions the research resolves, and new "
                "questions it raises. Do not propose event_update or sub_event entries.")
    if run_type != "plan_arc" and "## Proposals" in (state.get("research_notes") or ""):
        task += (" The approved research lists proposals with the author's decisions. Proposals marked ACCEPTED are "
                 "settled: propose lore entries for what they establish. Proposals ACCEPTED WITH CHANGES are settled "
                 "only as amended by the author's notes and answers. Proposals marked MAYBE are ideas the author is "
                 "keeping open, not canon: propose no lore or answer entries from them. "
                 "Questions a settled proposal raises that the author left unanswered become new_question entries; "
                 "answered ones are settled facts.")
    if (state.get("author_research_notes") or "").strip():
        task += (" The author left notes on the research: treat them as settled. Propose answer entries for open "
                 "questions they resolve and lore entries for facts they establish.")
    prompt = build_prompt(state, *sections, task=task)
    result = await call("archivist", state, prompt, sys_prompt=system_prompt("archivist"),
                        output_schema=ARCHIVIST_SCHEMA)
    out = result.structured_output if isinstance(result.structured_output, dict) else {}
    known = {(q.get("question") or "").strip().lower() for q in (state.get("canon") or {}).get("open_questions", [])}
    entries = []
    for e in out.get("entries") or []:
        if e.get("kind") == "new_question" and (e.get("detail") or "").strip().lower() in known:
            continue  # already an open question
        if run_type == "plan_arc" and e.get("kind") == "sub_event":
            continue  # milestones come straight from the plan below
        entries.append({**e, "source": "ai", "accepted": True})
    if run_type == "plan_arc":
        entries = milestone_entries(state.get("arc_plan"), state.get("target_event_id") or "") + entries
    if run_type == "lore":
        entries += doc_entries(state.get("lore_doc") or "", state.get("title") or "",
                               known | {(e.get("detail") or "").strip().lower() for e in entries
                                        if e.get("kind") == "new_question"})
    if not out:
        logbus.log(state.get("run_id"), "archivist: no structured output; ledger left empty for manual entry", kind="warn")
    chars = out.get("characters_present") or []
    if state.get("pov") and state["pov"] not in chars:
        chars = [state["pov"], *chars]
    return {
        "proposed_ledger": entries,
        "summary": out.get("summary") or result.text,
        "characters_present": chars,
        "review_status": PENDING_LEDGER_REVIEW,
        "author_notes": "",
        "usage": usage("archivist", result),
    }
