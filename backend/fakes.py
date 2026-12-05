"""Canned node outputs for FAKE_LLM=1 (UI and graph testing without usage).

Each fake echoes the start of the prompt it received, so you can confirm in the
UI that edits made at a gate are what the next node actually saw.
"""

from __future__ import annotations

import os
import re
import uuid

from .runner import AgentResult

# Set FAKE_CRITIC_FAIL=N to make the fake critic fail the first N drafts.
_critic_calls: dict[str, int] = {}


def _echo(prompt: str) -> str:
    """Show the first line of each input section the node received."""
    lines = []
    for section in prompt.split("\n\n---\n\n")[1:]:  # skip the canon block
        head, _, body = section.strip().partition("\n")
        first = body.strip().replace("\n", " ")[:160]
        lines.append(f"- **{head.lstrip('# ')}**: {first}")
    return "\n\n<details><summary>inputs this node saw (fake mode)</summary>\n\n" + "\n".join(lines) + "\n</details>"


# Fixed usage on every fake call, so metrics have something to add up.
FAKE_COST_USD = 0.01
FAKE_TOKENS = {"input": 100, "output": 50, "cache_read": 1000, "cache_write": 200, "web_searches": 0}
FAKE_RESEARCH_WEB_SEARCHES = 2


def _fake_commander(prompt: str, write_guard) -> AgentResult:
    """Simulates only "rename A to B": a whole-word replace in every file the guard allows."""
    from . import config
    from .commands import COMMAND_HEADING

    text = prompt.rpartition(COMMAND_HEADING)[2]
    m = re.search(r"rename\s+(?:character\s+)?(\S+)\s+to\s+(\S+?)[.!]?(?:\s|$)", text, flags=re.I)
    if not m:
        return AgentResult(text="Fake mode only simulates `rename A to B`; nothing was changed.")
    old, new = m.group(1), m.group(2)
    pattern = re.compile(rf"\b{re.escape(old)}\b")
    changed = []
    for root in (config.LORE_DIR, config.RUNS_DIR):
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.suffix not in (".md", ".json"):
                continue
            body = path.read_text()
            if not pattern.search(body):
                continue
            if write_guard and write_guard(str(path)):
                continue  # the guard refused it; a real agent would see the refusal
            path.write_text(pattern.sub(new, body))
            changed.append(path.relative_to(root.parent).as_posix())
    return AgentResult(text=f"Renamed {old} to {new} (fake mode) in {len(changed)} file(s), "
                            "including any in-progress run state exported for the command.")


def _overwrite(prompt: str) -> bool:
    """A brief containing the word "overwrite" makes the fakes propose changes to existing canon."""
    brief = re.search(r"<brief>(.*?)</brief>", prompt, flags=re.S)
    return bool(brief and re.search(r"\boverwrite\b", brief.group(1), flags=re.I))


def _fake_canon_changes(prompt: str) -> tuple[list[dict], list[dict]]:
    """A revise of the first Present fact, a retire of the second, and a rewrite of the first prehistory line."""
    ids = re.findall(r"^- \[([^\]\s]+) · (?:ai|user)\]", prompt, flags=re.M)
    entries = []
    if ids:
        entries.append({"kind": "revise", "entity": "Tiye", "change": "status", "detail": "Placeholder overwritten fact",
                        "ref_id": ids[0], "characters": ["Tiye"], "confidence": "high"})
    if len(ids) > 1:
        entries.append({"kind": "retire", "entity": "", "change": "", "detail": "Placeholder: the brief removes it",
                        "ref_id": ids[1], "characters": [], "confidence": "high"})
    edits = []
    pre = re.search(r"^## Prehistory \(author's seed canon\)\n### (\S+)\n(.+)$", prompt, flags=re.M)
    if pre:
        edits.append({"file": pre.group(1), "old": pre.group(2), "new": pre.group(2) + " (overwritten)",
                      "reason": "Placeholder: the brief changes this"})
    return entries, edits


def fake_result(node: str, prompt: str, schema: dict | None, write_guard=None) -> AgentResult:
    if node == "commander":
        r = _fake_commander(prompt, write_guard)
    else:
        r = _fake(node, prompt, schema)
    r.cost_usd, r.duration_ms, r.duration_api_ms, r.num_turns = FAKE_COST_USD, 300, 250, 1
    r.tokens = dict(FAKE_TOKENS)
    r.session_id = f"fake-{uuid.uuid4().hex[:12]}"
    if node in ("antiquarian", "historian", "mythographer"):
        r.tokens["web_searches"] = FAKE_RESEARCH_WEB_SEARCHES
    return r


def _fake(node: str, prompt: str, schema: dict | None) -> AgentResult:
    if node in ("antiquarian", "historian", "mythographer", "psychologist"):
        return AgentResult(text="", structured_output={
            "background": [{"heading": f"{node} context", "refs": [1],
                            "body": f"- ({node}) placeholder finding one [1]\n- ({node}) placeholder finding two" + _echo(prompt)}],
            "proposals": [
                {"title": f"{node} proposal A", "kind": "characterization", "affects": ["Tiye"],
                 "text": f"({node}) placeholder characterization",
                 "options": [f"({node}) placeholder option one", f"({node}) placeholder option two"],
                 "canon_fit": "Placeholder integration", "basis": f"({node}) placeholder analogue [1]", "refs": [1],
                 "changes": [{"ref": (re.findall(r"^- \[([^\]\s]+) · (?:ai|user)\]", prompt, flags=re.M) or ["world"])[0],
                              "becomes": "Placeholder overwritten fact"}] if _overwrite(prompt) else []},
                {"title": f"{node} proposal B", "kind": "plot", "affects": [], "text": "Placeholder plot turn",
                 "options": ["Placeholder turn one", "Placeholder turn two", "Placeholder turn three"],
                 "canon_fit": "", "basis": "", "refs": []},
            ],
            "sources": [{"n": 1, "title": "Placeholder source", "url": "https://example.org/source"}],
        })
    if node == "research_editor":
        # Keep everything, so fake runs show every fake proposal at the gate.
        ids = re.findall(r"^### \[id: ([\w-]+)\]", prompt, flags=re.M)
        return AgentResult(text="", structured_output={
            "selected": [{"id": i, "duplicates": [], "reason": "placeholder reason"} for i in ids]})
    if node == "weaver":
        return AgentResult(text="### Scene 1\n- Beat: placeholder\n\n### Scene 2\n- Beat: placeholder" + _echo(prompt))
    if node == "arcmaster":
        return AgentResult(text="", structured_output={
            "overview": "Placeholder causal overview." + _echo(prompt),
            "milestones": [
                {"title": "Grain convoys fail", "description": "Placeholder milestone", "characters": ["Tiye"],
                 "follows_from": "Placeholder: the present shortage"},
                {"title": "Sherden demand pay", "description": "Placeholder milestone", "characters": [],
                 "follows_from": "Placeholder: no grain, no pay"},
            ],
            "risks": ["Placeholder risk"],
        })
    if node == "loremaster":
        return AgentResult(text="# Placeholder lore document\n\n## Origins\nPlaceholder background.\n\n"
                                "## Proposed open questions\n- Placeholder question one?\n- Placeholder **question** two?\n\n"
                                "## Hooks\n- Placeholder hook one.\n- Placeholder hook two,\n  wrapped." + _echo(prompt))
    if node == "writer":
        return AgentResult(text="The lamps guttered in the harem corridor. (fake prose)" + _echo(prompt))
    if node == "grand_critic":
        fails = int(os.environ.get("FAKE_CRITIC_FAIL", "0"))
        key = str(hash(prompt[:200]))
        n = _critic_calls.get(key, 0)
        _critic_calls[key] = n + 1
        verdict = "FAILED" if n < fails else "PASSED"
        return AgentResult(text="", structured_output={
            "verdict": verdict, "score": 5 if verdict == "FAILED" else 8, "tone_drift": "none",
            "summary": f"fake critic: {verdict}",
            "notes": [{"issue": "placeholder issue", "quote": "lamps guttered", "fix": "placeholder fix"}],
        })
    if node == "designer" and "treatment" in ((schema or {}).get("properties") or {}):
        m = re.search(r"^- name: (.+)$", prompt, flags=re.M)
        name = m.group(1).strip() if m else "the style"
        return AgentResult(text="", structured_output={
            "summary": f"Placeholder style {name}." + _echo(prompt),
            "treatment": "Placeholder treatment: realistic oil paint, thin glazes, thick highlights.",
            "direction": {"lighting": "one raking light", "composition": "figures in the lower two thirds",
                          "palette": "warm earth key", "mood": "grave"},
            "avoid": ["painted frame or canvas edge", "signature"],
        })
    if node == "art_director":
        stage = re.search(r"prompt for (?:a|the) ([a-z ]+?):", prompt)
        # The whole style guide or spec section, so a test can see that gate edits reached the prompt.
        doc = re.search(r"^#+ (?:Style guide|Visual spec)[^\n]*\n(.*?)(?=\n\n---\n\n|\Z)", prompt, flags=re.M | re.S)
        notes = re.search(r"^# Author's notes[^\n]*\n(.*?)(?=\n\n---\n\n|\Z)", prompt, flags=re.M | re.S)
        return AgentResult(text="", structured_output={
            "prompt": f"Placeholder prompt for {stage.group(1) if stage else 'an image'}.\n\n"
                      + (doc.group(1).strip() if doc else "")
                      + (f"\n\nNotes: {notes.group(1).strip()}" if notes else ""),
            "subject": "placeholder subject",
        })
    if node == "designer":
        m = re.search(r"^- name: (.+)$", prompt, flags=re.M)
        name = m.group(1).strip() if m else "the entity"
        return AgentResult(text="", structured_output={
            "summary": f"Placeholder look for {name}." + _echo(prompt),
            "silhouette": "Placeholder silhouette", "height_cm": 170, "build": "lean",
            "palette": [{"name": "undyed linen", "hex": "#e8dfc8", "where": "kilt"},
                        {"name": "bronze", "hex": "#b08d57", "where": "helmet"}],
            "materials": [{"name": "bronze", "where": "helmet and blade"}],
            "motifs": ["placeholder motif"],
            "components": [{"name": "Placeholder helmet", "description": "horned, with a disc", "item_id": ""}],
            "marks": [], "avoid": ["Roman segmented armour"],
        })
    if node == "archivist" and "This was an arc plan" in prompt:
        # Milestones become sub_events in code; the fake still returns a stray one to show it is ignored.
        return AgentResult(text="", structured_output={
            "summary": "Placeholder arc plan summary.",
            "characters_present": ["Tiye"],
            "entries": [
                {"kind": "new_question", "entity": "Sherden", "change": "question", "detail": "Who pays the Sherden once the grain fails?", "ref_id": "", "characters": [], "confidence": "medium"},
                {"kind": "sub_event", "entity": "Stray milestone", "change": "9", "detail": "Should be dropped", "ref_id": "", "characters": [], "confidence": "low"},
            ],
        })
    if node == "archivist" and "This was a lore run" in prompt and _overwrite(prompt):
        entries, edits = _fake_canon_changes(prompt)
        return AgentResult(text="", structured_output={
            "summary": "Placeholder summary of a run that changes canon.",
            "characters_present": ["Tiye"],
            "entries": [{"kind": "lore", "entity": "Tiye", "change": "status", "detail": "Placeholder lore change",
                         "ref_id": "", "characters": ["Tiye"], "confidence": "medium"}, *entries],
            "prehistory_edits": edits,
        })
    if node == "archivist":
        return AgentResult(text="", structured_output={
            "summary": "Placeholder summary of the run.",
            "characters_present": ["Tiye", "Pentawere"],
            "entries": [
                {"kind": "lore", "entity": "Tiye", "change": "status", "detail": "Placeholder lore change", "ref_id": "", "characters": ["Tiye"], "confidence": "medium"},
                {"kind": "new_question", "entity": "Sherden", "change": "question", "detail": "Who pays the Sherden after the coup?", "ref_id": "", "characters": [], "confidence": "medium"},
            ],
        })
    raise ValueError(f"no fake for node {node}")
