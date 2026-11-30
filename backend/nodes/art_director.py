"""Art director: writes the image prompt for an image stage and queues the stage's first job.

The prompt is Claude's; the format clause and the avoid list are appended in code (compose), so
format rules never depend on the model. Edits, mixes and variations made at the image gate are
built from this prompt by image_gen; only a regenerate at the image gate brings the art director back.
"""

from __future__ import annotations

from .. import assets, imagegen, logbus, visual
from ..state import RunState
from .common import build_prompt, call, system_prompt, usage

ART_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["prompt", "subject"],
    "properties": {"prompt": {"type": "string"}, "subject": {"type": "string"}},
}

TASKS = {
    "sample": ("Write the prompt for a style sample: one finished scene from this world that shows the style at its "
               "best. Take the subject from the brief; if it names none, choose a scene the visual canon and research "
               "describe well (figures in period dress and gear, in a place, doing something). Render it exactly as the "
               "style guide's treatment and direction say."),
}


def avoid_list(state: RunState) -> list[str]:
    """What the image must not show: the style's avoid list, then (design runs) the entity's."""
    out = list(visual.clean_style(state.get("style_guide")).get("avoid") or [])
    if state.get("run_type") == "design":
        out += visual.clean_spec(state.get("visual_spec")).get("avoid") or []
    return list(dict.fromkeys(out))


def compose(prompt: str, stage: str, avoid: list[str]) -> str:
    """The prompt as sent: the art director's text, then the stage's fixed format clause, then what to avoid."""
    parts = [prompt.strip(), f"Format: {imagegen.STAGES[stage]['format']}"]
    if avoid:
        parts.append("Avoid: " + "; ".join(avoid) + ".")
    return "\n\n".join(p for p in parts if p)


def stage_sections(state: RunState) -> list[tuple[str, str]]:
    sections = []
    if state.get("run_type") == "style":
        sections.append(("Style guide (render the image this way)", visual.render_style(state.get("style_guide"))))
    elif state.get("visual_spec"):
        entity = state.get("entity_draft") or {}
        sections.append((f"Visual spec of {entity.get('name', 'the entity')} (depict exactly this)",
                         visual.render_spec(state.get("visual_spec"))))
    sections.append(("Approved research", state.get("research_notes", "")))
    return sections


async def art_director(state: RunState) -> dict:
    stage = state.get("image_stage") or ""
    spec = imagegen.STAGES[stage]
    prompt = build_prompt(state, *stage_sections(state), task=TASKS[stage])
    result = await call("art_director", state, prompt, sys_prompt=system_prompt("art_director"), output_schema=ART_SCHEMA)
    out = result.structured_output if isinstance(result.structured_output, dict) else {}
    text = (out.get("prompt") or result.text or "").strip()
    if not text:
        raise ValueError("the art director returned no prompt")
    job = {"job_id": assets.next_job_id(state["run_id"], state), "op": "generate", "n": spec["n"], "tier": spec["tier"],
           "parents": [], "instruction": "", "by": "art_director", "subject": (out.get("subject") or "").strip()}
    logbus.log(state.get("run_id"), f"art_director: {stage} prompt written; queued {spec['n']} {spec['tier']} image(s)")
    return {"image_prompt": compose(text, stage, avoid_list(state)), "image_jobs": [job], "image_fresh": [],
            "author_notes": "", "usage": usage("art_director", result)}
