"""Prompt assembly shared by every LLM node."""

from __future__ import annotations

import asyncio
import json
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path

from .. import config, metrics, runs, visual
from ..runner import AgentResult, run_agent
from ..state import RunState


def prompt_versions() -> dict[str, str]:
    """prompts/versions.json: prompt name -> the version in use. A prompt listed there lives in its own
    folder, one file per version (prompts/historian/v1.md, v2.md); the rest are prompts/<name>.md.
    Read on every call, so changing a version takes effect on the next agent call, with no restart."""
    path = config.PROMPTS_DIR / "versions.json"
    return json.loads(path.read_text()) if path.is_file() else {}


def prompt_path(name: str, version: str | None) -> Path:
    return config.PROMPTS_DIR / name / f"{version}.md" if version else config.PROMPTS_DIR / f"{name}.md"


# The versioned prompts a node has loaded since its last agent call, as (task, name, version). call()
# takes its own task's and records them on the run, so a run says which prompt versions produced it.
# A tuple, not a dict: parallel researchers each get a copy of the context and must not share a mutable
# value. The task id keeps out anything loaded elsewhere and inherited with the context.
_LOADED: ContextVar[tuple] = ContextVar("versioned_prompts_loaded", default=())


def _task_id() -> int | None:
    try:
        return id(asyncio.current_task())
    except RuntimeError:  # no running loop
        return None


@lru_cache(maxsize=None)
def _read_prompt(path: Path) -> str:
    return path.read_text().strip()


def load_prompt(name: str) -> str:
    version = prompt_versions().get(name)
    path = prompt_path(name, version)
    if not path.is_file():
        raise FileNotFoundError(f"prompt {name!r}: {path} does not exist (check prompts/versions.json)")
    if version:
        _LOADED.set((*_LOADED.get(), (_task_id(), name, version)))
    return _read_prompt(path)


def system_prompt(node_prompt: str, *, tone: bool = False, research: bool = False) -> str:
    parts = [load_prompt("canon_rules"), load_prompt(node_prompt)]
    if research:
        parts.append(load_prompt("research_format"))
    if tone:
        parts.append(load_prompt("tone"))
    return "\n\n---\n\n".join(parts)


def _render_events(events: list[dict]) -> list[str]:
    by_parent: dict = {}
    for e in events:
        by_parent.setdefault(e.get("parent_id"), []).append(e)
    lines: list[str] = []

    def walk(parent, depth):
        for e in sorted(by_parent.get(parent, []), key=lambda x: x.get("order") or 0):
            target = f"; targets {e['target_run']}" if e.get("target_run") else ""
            chars = f"; characters: {', '.join(e['characters'])}" if e.get("characters") else ""
            lines.append(f"{'  ' * depth}- [{e['id']}] ({e.get('scope', 'arc')}, {e.get('category', 'world')}, "
                         f"{e.get('status', 'planned')}) "
                         f"**{e.get('title', '')}**: {e.get('description', '')}{chars}{target}")
            walk(e["id"], depth + 1)

    walk(None, 0)
    known = {e["id"] for e in events}
    for e in events:  # orphans whose parent was deleted
        if e.get("parent_id") and e["parent_id"] not in known:
            lines.append(f"- [{e['id']}] ({e.get('status', 'planned')}) **{e.get('title', '')}**: {e.get('description', '')}")
    return lines


def _render_timelines(events: list[dict], timelines: dict) -> list[str]:
    by_id = {e["id"]: e for e in events}

    def label(i: str) -> str:
        e = by_id.get(i) or {}
        return f"[{i}] {e.get('title', '?')}"

    out = ["## Story order (derived from character timelines)"]
    order = timelines.get("story_order") or {}
    levels = order.get("levels") or []
    if levels:
        out.append("Events on the same line are unordered relative to each other.")
        for n, lvl in enumerate(levels, 1):
            out.append(f"{n}. " + " · ".join(label(i) for i in lvl))
    else:
        out.append("(none yet)")
    if order.get("cycle"):
        out.append("WARNING: the character timelines contradict each other; these could not be ordered: "
                   + " · ".join(label(i) for i in order["cycle"]))
    out += ["", "## Character timelines (the order each character lives through their events)"]
    unplaced = timelines.get("unplaced") or {}
    lanes = {k: v for k, v in (timelines.get("lanes") or {}).items() if v}
    if not lanes:
        out.append("(none yet)")
    for name, ids in lanes.items():
        line = f"- {name}: " + " → ".join(label(i) for i in ids)
        if unplaced.get(name):
            line += "; also involved in, not yet ordered: " + " · ".join(label(i) for i in unplaced[name])
        out.append(line)
    return out


def _render_visuals(visuals: list[dict]) -> list[str]:
    """One line per entity: what it looks like at a glance, and its marks. The full specs stay out of
    every prompt; the designer gets the ones it needs as their own sections."""
    out = ["## Visual canon (what things look like; describe them this way)"]
    visuals = [e for e in visuals if e.get("type") != "style"]  # how images are rendered, not what is in the story
    if not visuals:
        return [*out, "(none yet)"]
    names = {e["id"]: e["name"] for e in visuals}
    for e in visuals:
        resolved = e.get("resolved") or {}
        parents = [names.get(p, p) for p in e.get("parents") or []]
        head = f"- [{e['id']}] **{e['name']}** ({visual.TYPE_LABELS.get(e['type'], e['type'])}"
        head += f" of {', '.join(parents)})" if parents else ")"
        if e.get("aliases"):
            head += f", also called {', '.join(e['aliases'])}"
        summary = (e.get("spec") or {}).get("summary") or ""
        marks = resolved.get("marks") or []
        out.append(head + (f": {summary}" if summary else ": (no spec yet)")
                   + (f" Marks: {'; '.join(marks)}." if marks and e["type"] != "mark" else ""))
    return out


def render_canon(canon: dict) -> str:
    out = ["# Canon", "", "## Prehistory (author's seed canon)"]
    prehistory = canon.get("prehistory") or {}
    if not any(t.strip() for t in prehistory.values()):
        out.append("(empty)")
    for name, text in prehistory.items():
        out += [f"### {name}", text.strip() or "(empty)", ""]

    out += ["## Present (changes since the story began; overrides prehistory)", canon.get("present_lore") or "(none)", ""]

    questions = canon.get("open_questions") or []
    out.append("## Open questions")
    if not questions:
        out.append("(none)")
    for q in questions:
        about = f" (about {q['about']})" if q.get("about") else ""
        if q.get("status") == "answered":
            out.append(f"- [{q['id']}] answered{about}: {q['question']} -> {q.get('answer', '')}")
        else:
            out.append(f"- [{q['id']}] OPEN{about}: {q['question']}")
    out.append("")

    out.append("## Planned events (author's steering)")
    out += _render_events(canon.get("events") or []) or ["(none)"]
    out.append("")
    out += _render_timelines(canon.get("events") or [], canon.get("timelines") or {})
    out.append("")

    out += _render_visuals(canon.get("visuals") or [])
    out.append("")

    summaries = canon.get("previous_summaries") or []
    out.append("## Story so far")
    if not summaries:
        out.append("(this is the first chapter)")
    for s in summaries:
        out += [f"### Chapter {s.get('order')}: {s.get('title')} (POV: {s.get('pov') or '?'})", s.get("summary") or "(no summary)", ""]
    return "\n".join(out).strip()


def render_run(state: RunState) -> str:
    lines = ["# This run", f"- type: {state.get('run_type')}", f"- title: {state.get('title') or state.get('run_id')}"]
    if state.get("pov"):
        lines.append(f"- POV character: {state['pov']}")
    if state.get("target_event_id"):
        lines.append(f"- target event: {state['target_event_id']}")
    if state.get("run_type") == "design" and state.get("entity_draft"):
        e = state["entity_draft"]
        lines.append(f"- designs: {e.get('name')} ({visual.TYPE_LABELS.get(e.get('type'), e.get('type'))}, {e.get('id')})")
    # Tagged, so the brief can't blur into the canon's own headings, and labelled with its authority
    # (canon_rules: notes > brief > canon > history).
    lines += ["", "## Author's brief (the author's instructions for this run: what it states is settled, even where it changes canon)",
              "<brief>", (state.get("brief") or "").strip() or "(no brief)", "</brief>"]
    return "\n".join(lines)


def build_prompt(state: RunState, *sections: tuple[str, str], task: str) -> str:
    parts = [f"<canon>\n{render_canon(state.get('canon') or {})}\n</canon>", render_run(state)]
    for title, body in sections:
        if body and body.strip():
            parts.append(f"# {title}\n\n{body.strip()}")
    if (state.get("author_research_notes") or "").strip():
        parts.append("# Author's notes on the research (highest priority; these drive every later step)\n\n"
                     + state["author_research_notes"].strip())
    if state.get("author_notes"):
        parts.append(f"# Author's notes for this pass (highest priority)\n\n{state['author_notes'].strip()}")
    parts.append(f"## Your task\n\n{task.strip()}")
    return "\n\n---\n\n".join(parts)


async def call(node: str, state: RunState, prompt: str, *, sys_prompt: str,
               output_schema: dict | None = None, research: bool = False) -> AgentResult:
    kwargs = {}
    if research:
        config.SOURCES_DIR.mkdir(parents=True, exist_ok=True)
        kwargs["cwd"] = config.SOURCES_DIR
    # The node built its system prompt and task just before this call: those are the prompts it used.
    me = _task_id()
    prompts = {name: version for task, name, version in _LOADED.get() if task == me}
    _LOADED.set(())
    result = await run_agent(prompt, node=node, system_prompt=sys_prompt, run_id=state.get("run_id"),
                             output_schema=output_schema, model=(state.get("models") or {}).get(node), **kwargs)
    metrics.record_call(state.get("run_id"), node, result.model, result, prompts=prompts)
    if prompts and state.get("run_id"):
        runs.record_prompt_versions(state["run_id"], node, prompts)
    return result


def usage(node: str, result: AgentResult) -> list[dict]:
    return [result.usage_record(node, result.model or config.NODE_SETTINGS[node]["model"])]
