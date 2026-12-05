"""The four parallel researchers and the join node.

Maestro returns the list of researchers ticked for this run; LangGraph runs
them in one superstep, and each has a static edge to join_research, which
therefore runs once after all of them finish.

Each researcher returns structured output (RESEARCH_SCHEMA): background
(context only), proposals (each one idea of one kind for this story, reviewed
one by one at the research gate) and sources. join_research merges them, numbers
the sources across the whole run, and renders `research_notes`, the markdown
every later node reads. The research editor then cuts the proposals down, and
the research gate re-renders the notes with the author's decisions.
"""

from __future__ import annotations

import re

from .. import config, logbus, lore
from ..state import PENDING_RESEARCH_EDIT, PENDING_RESEARCH_REVIEW, RunState
from .common import build_prompt, call, load_prompt, system_prompt, usage

TASKS = {
    "antiquarian": ("Research the Bronze Age grounding the author needs for this brief, in the period and places it is "
                    "about. Check the local source folder first, then the web."),
    # The historian's and the mythographer's tasks are versioned with their prompts: prompts/task_<name>/.
    "psychologist": "Map the inner lives and frictions of the characters, or the groups, this brief names.",
}

LABELS = {
    "antiquarian": "Antiquarian: Bronze Age grounding",
    "historian": "Historian: historical analogues",
    "mythographer": "Mythographer: fictional analogues",
    "psychologist": "Psychologist: character friction",
}

# A proposal is one short idea of one kind, plus a few rival `options` for how it would play out, of
# which the author picks at most one (`chosen`). Its `basis` (the analogue or finding it draws on) is
# shown to the author only and never reaches later nodes. Stored proposals also carry `parts` (the
# idea itself, then how it fits canon) and `questions` (empty for new proposals) so the review card
# and render_research read old runs too.
KINDS = ["characterization", "plot", "world"]
MAX_OPTIONS = 3
# join_research sends the proposals to the research editor only when there are more than this.
EDIT_ABOVE = 3

_REFS = {"type": "array", "items": {"type": "integer"}}

RESEARCH_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["background", "proposals", "sources"],
    "properties": {
        "background": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["heading", "body", "refs"],
                "properties": {"heading": {"type": "string"}, "body": {"type": "string"}, "refs": _REFS},
            },
        },
        "proposals": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                # canon_fit (research_format v1-v3) and changes (v4 on) are both optional, so either version works.
                "required": ["title", "kind", "text", "options", "affects", "basis", "refs"],
                "properties": {
                    "title": {"type": "string"},
                    "kind": {"type": "string", "enum": KINDS},
                    "text": {"type": "string"},
                    "options": {"type": "array", "items": {"type": "string"}},
                    "canon_fit": {"type": "string"},
                    "changes": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["ref", "becomes"],
                            "properties": {"ref": {"type": "string"}, "becomes": {"type": "string"}},
                        },
                    },
                    "affects": {"type": "array", "items": {"type": "string"}},
                    "basis": {"type": "string"},
                    "refs": _REFS,
                },
            },
        },
        "sources": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["n", "title", "url"],
                "properties": {"n": {"type": "integer"}, "title": {"type": "string"}, "url": {"type": "string"}},
            },
        },
    },
}


# Design runs settle what something looks like, so research is steered to the visual record.
DESIGN_FOCUS = {
    "antiquarian": ("This is a design run: the author needs the visual record of {name}. Focus on material evidence: "
                    "dress, hair, headgear, weapons and armour, colours and dyes, materials and construction, insignia, "
                    "and what reliefs, tomb paintings and finds show. Name the anachronisms an artist is likely to slip in."),
}
DESIGN_FOCUS_DEFAULT = "This is a design run for {name}: keep to what bears on how it looks."


def task_for(name: str, state: RunState) -> str:
    task = TASKS[name] if name in TASKS else load_prompt(f"task_{name}")
    if state.get("run_type") == "design":
        entity = (state.get("entity_draft") or {}).get("name") or state.get("title") or "the entity"
        task += " " + DESIGN_FOCUS.get(name, DESIGN_FOCUS_DEFAULT).format(name=entity)
    return task


def make_researcher(name: str):
    async def researcher(state: RunState) -> dict:
        prompt = build_prompt(state, task=task_for(name, state))
        result = await call(name, state, prompt, sys_prompt=system_prompt(name, research=True), research=True,
                            output_schema=RESEARCH_SCHEMA)
        out = result.structured_output if isinstance(result.structured_output, dict) else None
        if not out:
            logbus.log(state.get("run_id"), f"{name}: no structured output; kept the text as background", kind="warn")
            out = {"background": [{"heading": "Notes", "body": result.text, "refs": []}], "proposals": [], "sources": []}
        return {f"{name}_research": out, "usage": usage(name, result)}

    researcher.__name__ = name
    return researcher


_REF_RE = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")


def _renumber(text: str, mapping: dict[int, int]) -> str:
    """Rewrite a researcher's local [n] markers to the run-wide source numbers."""
    def sub(m: re.Match) -> str:
        nums = [mapping.get(int(x)) for x in m.group(1).split(",")]
        nums = [n for n in nums if n]
        return f"[{', '.join(map(str, nums))}]" if nums else ""
    return _REF_RE.sub(sub, text or "")


def strip_refs(text: str) -> str:
    text = _REF_RE.sub("", text or "")
    text = re.sub(r"[ \t]+([.,;:])", r"\1", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return re.sub(r"[ \t]+\n", "\n", text).strip()


def canon_lookup(exclude_run: str | None, questions: list[dict]) -> dict[str, str]:
    """Id -> current text of every Present fact and open question, to show what a proposal would change."""
    out = {}
    for e in lore.present_entries(exclude_run=exclude_run):
        if e.get("id"):
            out[e["id"]] = " — ".join(x for x in (e.get("entity"), f"{e['change']}: {e.get('detail', '')}"
                                                   if e.get("change") else e.get("detail", "")) if x)
    for q in questions:
        if q.get("id"):
            out[q["id"]] = q.get("question", "") + (f" (answered: {q['answer']})" if q.get("answer") else "")
    return out


def proposal_changes(raw: list | None, lookup: dict[str, str] | None) -> list[dict]:
    """A proposal's changes to existing canon, each with what the entry says now (`was`) when it is a known id."""
    out = []
    for c in raw or []:
        ref = (c.get("ref") or "").strip()
        if not ref:
            continue
        key = ref.strip("[]` ").split(" ")[0]
        out.append({"ref": ref, "was": (lookup or {}).get(key, ""), "becomes": (c.get("becomes") or "").strip()})
    return out


def merge_research(researchers: list[str], outputs: dict[str, dict],
                   lookup: dict[str, str] | None = None) -> tuple[list, list, list]:
    """Merge per-researcher output into (background, proposals, sources) with run-wide source numbers.
    `lookup` (canon_lookup) fills in what each changed canon entry says now."""
    background, proposals, sources = [], [], []
    by_key: dict[str, dict] = {}
    for name in researchers:
        out = outputs.get(name) or {}
        mapping: dict[int, int] = {}
        for s in out.get("sources") or []:
            key = (s.get("url") or "").strip().rstrip("/").lower() or (s.get("title") or "").strip().lower()
            if not key:
                continue
            if key not in by_key:
                by_key[key] = {"n": len(sources) + 1, "title": s.get("title") or s.get("url") or "",
                               "url": s.get("url") or "", "researchers": []}
                sources.append(by_key[key])
            src = by_key[key]
            if name not in src["researchers"]:
                src["researchers"].append(name)
            mapping[int(s.get("n") or 0)] = src["n"]

        def refs(xs):
            return sorted({mapping[x] for x in xs or [] if x in mapping})

        for b in out.get("background") or []:
            background.append({"researcher": name, "heading": b.get("heading") or "",
                               "body": _renumber(b.get("body"), mapping), "refs": refs(b.get("refs"))})
        for i, p in enumerate((out.get("proposals") or [])[:config.MAX_PROPOSALS_PER_RESEARCHER], 1):
            kind = p.get("kind") if p.get("kind") in KINDS else "plot"
            parts = [{"label": kind, "text": _renumber(p.get("text"), mapping), "refs": refs(p.get("refs")), "note": ""}]
            if (p.get("canon_fit") or "").strip():
                parts.append({"label": "integration", "text": _renumber(p.get("canon_fit"), mapping), "refs": [], "note": ""})
            options = [o.strip() for o in p.get("options") or [] if (o or "").strip()][:MAX_OPTIONS]
            proposals.append({
                "id": f"{name}-{i}", "researcher": name, "kind": kind, "title": p.get("title") or f"Proposal {i}",
                "pitch": "", "affects": p.get("affects") or [], "parts": parts,
                "options": options, "chosen": None, "basis": _renumber(p.get("basis"), mapping).strip(),
                "questions": [], "decision": "pending", "note": "",
                "changes": proposal_changes(p.get("changes"), lookup),
            })
    return background, proposals, sources


ACCEPTED = "ACCEPTED by the author (treat as settled)"
ACCEPTED_WITH_CHANGES = "ACCEPTED WITH CHANGES by the author (settled once the author's changes below are applied)"
MAYBE = ("MAYBE: an idea the author is keeping open. Not settled. Use it only where it serves the brief; "
         "never record it as canon.")


def has_notes(p: dict) -> bool:
    return bool((p.get("note") or "").strip()) or any((pt.get("note") or "").strip() for pt in p.get("parts") or [])


def status_line(p: dict) -> str:
    """Accepted with a note means accepted with changes. `modified` is the old name for that."""
    if p.get("decision") in ("accepted", "modified"):
        return ACCEPTED_WITH_CHANGES if has_notes(p) or p.get("decision") == "modified" else ACCEPTED
    return MAYBE


def chosen_option(p: dict) -> str:
    """The option the author picked, or "" when none was (or the index is stale)."""
    options, chosen = p.get("options") or [], p.get("chosen")
    return options[chosen] if isinstance(chosen, int) and not isinstance(chosen, bool) and 0 <= chosen < len(options) else ""


def render_research(background: list[dict], proposals: list[dict]) -> str:
    """The markdown later nodes read. No sources, ref markers or `basis`; rejected proposals and
    options the author did not choose are left out."""
    out = []
    if background:
        out.append("## Background (context)")
        current = None
        for b in background:
            if b["researcher"] != current:
                current = b["researcher"]
                out += ["", f"### {LABELS.get(current, current)}"]
            out += ["", f"#### {b['heading']}" if b.get("heading") else "", strip_refs(b.get("body", ""))]
    kept = [p for p in proposals if p.get("decision") != "rejected"]
    if kept:
        out += ["", "## Proposals"]
        for p in kept:
            out += ["", f"### {p['title']} ({LABELS.get(p['researcher'], p['researcher']).split(':')[0]})",
                    f"Status: {status_line(p)}"]
            if p.get("pitch"):
                out.append(strip_refs(p["pitch"]))
            if p.get("affects"):
                out.append(f"Affects: {', '.join(p['affects'])}")
            for pt in p.get("parts") or []:
                out += ["", f"**{pt['label'].capitalize()}**: {strip_refs(pt.get('text', ''))}"]
                if (pt.get("note") or "").strip():
                    out.append(f"Author's note: {pt['note'].strip()}")
            option = chosen_option(p)
            if option:
                out += ["", f"**How it plays out (chosen by the author)**: {strip_refs(option)}"]
            out += render_changes(p.get("changes"))
            qs = p.get("questions") or []
            if qs:
                out += ["", "Questions this raises:"]
                for q in qs:
                    ans = (q.get("answer") or "").strip()
                    out.append(f"- {q['q']}" + (f" -> Author's answer: {ans}" if ans else " (unanswered)"))
            if (p.get("note") or "").strip():
                out += ["", f"Author's note on this proposal: {p['note'].strip()}"]
    rejected = len(proposals) - len(kept)
    if rejected:
        out += ["", f"({rejected} proposal(s) were rejected by the author and removed. Do not use them.)"]
    return "\n".join(out).strip()


def render_changes(changes: list[dict] | None) -> list[str]:
    """A proposal's changes to existing canon, as markdown lines (none: [])."""
    if not changes:
        return []
    lines = ["", "**Changes to existing canon**:"]
    for c in changes:
        was = f" (now: {c['was']})" if c.get("was") else ""
        lines.append(f"- {c['ref']}{was} -> {c.get('becomes') or 'removed'}")
    return lines


def render_sources(sources: list[dict]) -> str:
    return "\n".join(f"{s['n']}. [{s['title']}]({s['url']})" if s.get("url") else f"{s['n']}. {s['title']}"
                     for s in sources)


async def join_research(state: RunState) -> dict:
    chosen = state.get("researchers") or []
    outputs = {name: state.get(f"{name}_research") or {} for name in chosen}
    lookup = canon_lookup(state.get("run_id"), (state.get("canon") or {}).get("open_questions") or [])
    background, proposals, sources = merge_research(chosen, outputs, lookup)
    logbus.log(state.get("run_id"), "join_research: merged " + ", ".join(chosen)
               + f" ({len(proposals)} proposals, {len(sources)} sources)")
    return {
        "research_background": background,
        "research_proposals": proposals,
        "research_proposals_cut": [],
        "research_sources": sources,
        "research_notes": render_research(background, proposals),
        "research_complete": True,
        "review_status": PENDING_RESEARCH_EDIT if len(proposals) > EDIT_ABOVE else PENDING_RESEARCH_REVIEW,
        "author_notes": "",
    }
