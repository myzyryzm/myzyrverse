"""Archivist: proposes ledger entries (lore changes, answers, new questions, event progress) for the ledger gate."""

from __future__ import annotations

import copy

from .. import logbus, lore
from ..arcplan import milestone_entries, render_plan
from ..state import PENDING_LEDGER_REVIEW, RunState
from .common import build_prompt, call, system_prompt, usage
from .loremaster import doc_list

ENTRY_KINDS = ["lore", "answer", "new_question", "event_update", "sub_event"]
# Lore runs the author told to change canon may also replace or remove what is already there.
CHANGE_KINDS = ["revise", "retire"]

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
                    "kind": {"type": "string", "enum": ENTRY_KINDS},  # + CHANGE_KINDS for lore runs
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


PREHISTORY_EDITS = {
    "type": "array",
    "items": {
        "type": "object",
        "additionalProperties": False,
        "required": ["file", "old", "new", "reason"],
        "properties": {
            "file": {"type": "string"},
            "old": {"type": "string"},
            "new": {"type": "string"},
            "reason": {"type": "string"},
        },
    },
}


def archivist_schema(run_type: str | None) -> dict:
    """Lore runs may also revise or retire existing facts and edit prehistory passages."""
    if run_type != "lore":
        return ARCHIVIST_SCHEMA
    schema = copy.deepcopy(ARCHIVIST_SCHEMA)
    schema["properties"]["entries"]["items"]["properties"]["kind"]["enum"] = ENTRY_KINDS + CHANGE_KINDS
    schema["properties"]["prehistory_edits"] = PREHISTORY_EDITS
    schema["required"] = [*schema["required"], "prehistory_edits"]
    return schema


def _fact_snapshot(e: dict) -> dict:
    return {"id": e.get("id"), "entity": e.get("entity", ""), "change": e.get("change", ""),
            "detail": e.get("detail", ""), "run_id": e.get("run_id")}


def change_entries(entries: list[dict], facts: list[dict], questions: list[dict], run_id: str | None) -> list[dict]:
    """Check revise and retire rows against canon and attach what they replace (data.was).

    A revise of an unknown fact is kept as a plain lore row; a retire of an unknown id is dropped. Only
    one row may change a given entry. Revising an open question becomes retire + new_question.
    """
    by_fact = {e["id"]: e for e in facts if e.get("id")}
    by_q = {q["id"]: q for q in questions if q.get("id")}
    out, touched = [], set()
    for e in entries:
        kind = e.get("kind")
        if kind not in CHANGE_KINDS:
            out.append(e)
            continue
        ref = (e.get("ref_id") or "").strip().strip("[]`").split(" ")[0]  # "[lore-a-1 · ai]" -> lore-a-1
        if ref in touched:
            logbus.log(run_id, f"archivist: dropped a second {kind} of {ref}", kind="warn")
            continue
        if ref in by_fact:
            touched.add(ref)
            out.append({**e, "ref_id": ref, "data": {"was": _fact_snapshot(by_fact[ref])}})
        elif ref in by_q:
            touched.add(ref)
            q = by_q[ref]
            was = {"id": ref, "question": q.get("question", ""), "answer": q.get("answer", ""), "status": q.get("status")}
            if kind == "retire":
                out.append({**e, "ref_id": ref, "data": {"was": was}})
            else:
                out.append({**e, "kind": "retire", "ref_id": ref, "detail": "reworded by this run", "data": {"was": was}})
                out.append({**e, "kind": "new_question", "ref_id": "", "entity": e.get("entity") or q.get("about", "")})
        elif kind == "revise":
            logbus.log(run_id, f"archivist: revise of unknown {ref or '(no id)'} kept as a new lore entry", kind="warn")
            out.append({**e, "kind": "lore", "ref_id": ""})
        else:
            logbus.log(run_id, f"archivist: dropped a retire of unknown {ref or '(no id)'}", kind="warn")
    return out


def _prehistory_name(file: str) -> str:
    return (file or "").strip().removeprefix("lore/").removeprefix("prehistory/").removesuffix(".md")


def prehistory_rows(edits: list[dict]) -> list[dict]:
    """The archivist's prehistory edits as ledger rows. Each passage is located now, in order, so the
    card shows the text actually in the file; one that can't be found is shown unticked with the reason."""
    texts: dict[str, str] = {}
    rows = []
    for ed in edits:
        name = _prehistory_name(ed.get("file") or "")
        old, new = ed.get("old") or "", ed.get("new") or ""
        data = {"old": old, "new": new}
        try:
            if name not in texts:
                if name not in lore.list_prehistory():
                    raise ValueError(f"prehistory/{name}.md does not exist")
                texts[name] = lore.read_prehistory(name)
            span = lore.find_passage(texts[name], old)
            data["old"] = texts[name][span[0]:span[1]]
            texts[name] = texts[name][:span[0]] + new + texts[name][span[1]:]
        except ValueError as e:
            data["problem"] = str(e)
        rows.append({"kind": "prehistory_edit", "entity": f"prehistory/{name}.md",
                     "change": "remove" if not new.strip() else "rewrite", "detail": ed.get("reason") or "",
                     "ref_id": name, "characters": [], "confidence": "high", "data": data,
                     "source": "ai", "accepted": "problem" not in data})
    return rows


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
                "characters the document is about. "
                "Change existing canon (revise, retire, prehistory_edits) only where the author's brief or notes order "
                "it, or an ACCEPTED proposal lists it under its changes to existing canon; the document's Canon "
                "conflicts section lists what they touch. Otherwise return no revise or retire entries and an empty "
                "prehistory_edits.")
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
                        output_schema=archivist_schema(run_type))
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
        entries = change_entries(entries, lore.present_entries(exclude_run=state.get("run_id")),
                                 (state.get("canon") or {}).get("open_questions") or [], state.get("run_id"))
        entries += prehistory_rows(out.get("prehistory_edits") or [])
    else:
        entries = [e for e in entries if e.get("kind") not in CHANGE_KINDS]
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
