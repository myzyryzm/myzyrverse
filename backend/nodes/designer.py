"""Designer: writes an entity's visual spec for a design run.

The spec is structured text (visual.SPEC_SCHEMA): silhouette, size, palette, materials, motifs,
separable components, marks and what to avoid. It never says how to render (medium, lighting,
camera): that belongs to a style. The author edits it at the outline gate; the registrar then
turns it into ledger rows.
"""

from __future__ import annotations

from .. import logbus, visual
from ..state import PENDING_OUTLINE_REVIEW, RunState
from .common import build_prompt, call, system_prompt, usage


def _known(state: RunState) -> dict[str, dict]:
    return {e["id"]: e for e in (state.get("canon") or {}).get("visuals") or []}


def design_sections(state: RunState) -> list[tuple[str, str]]:
    """The entity block, what it inherits, and (when revising) its current spec."""
    known = _known(state)
    entity = visual.clean_entity(state.get("entity_draft"))
    sections = [("Entity to design", visual.render_entity(entity, known))]
    parents = [p for p in entity["parents"] if p in known]
    if parents or entity["marks"]:
        # What the parents and marks already establish, resolved as the child would see it before its own spec.
        inherited = visual.resolve(entity["id"], {**known, entity["id"]: {**entity, "parents": parents}},
                                   {k: v["spec"] for k, v in known.items() if v.get("spec") and k != entity["id"]})
        sections.append(("Inherited from its parents and marks (already canon: do not repeat, override only what differs)",
                         visual.render_spec(inherited) or "(nothing yet: the parents have no spec)"))
    if entity["of"] in known:
        base = known[entity["of"]]
        sections.append((f"The figure this item belongs to: {base['name']}", visual.render_spec(base.get("resolved"))))
    current = (known.get(entity["id"]) or {}).get("spec")
    if current:
        sections.append(("Current spec (canon; revise it as the brief asks, keep what it doesn't touch)",
                         visual.render_spec(current)))
    sections.append(("Approved research", state.get("research_notes", "")))
    return sections


async def style_designer(state: RunState) -> dict:
    """A style run's guide: treatment (every image) and direction (finished scenes)."""
    entity = visual.clean_entity(state.get("entity_draft"))
    current = (_known(state).get(entity["id"]) or {}).get("style")
    sections = [("Style to define", visual.render_entity(entity, _known(state)))]
    if current:
        sections.append(("Current guide (canon; revise it as the brief asks, keep what it doesn't touch)",
                         visual.render_style(current)))
    sections.append(("Approved research", state.get("research_notes", "")))
    prompt = build_prompt(state, *sections,
                          task=f"{'Revise' if current else 'Write'} the style guide for {entity['name']} ({entity['id']}).")
    result = await call("designer", state, prompt, sys_prompt=system_prompt("designer_style"),
                        output_schema=visual.STYLE_SCHEMA)
    if isinstance(result.structured_output, dict):
        guide = visual.clean_style(result.structured_output)
    else:
        logbus.log(state.get("run_id"), "designer: no structured output; kept the text as the summary", kind="warn")
        guide = visual.clean_style({"summary": result.text})
    if not guide["summary"] and not guide["treatment"]:
        guide["summary"] = "(the designer returned an empty guide; write it here)"
    return {"style_guide": guide, "review_status": PENDING_OUTLINE_REVIEW, "author_notes": "",
            "usage": usage("designer", result)}


async def designer(state: RunState) -> dict:
    if state.get("run_type") == "style":
        return await style_designer(state)
    entity = visual.clean_entity(state.get("entity_draft"))
    revising = entity["id"] in _known(state)
    prompt = build_prompt(
        state, *design_sections(state),
        task=(f"{'Revise' if revising else 'Write'} the visual spec for {entity['name']} "
              f"({visual.TYPE_LABELS.get(entity['type'], entity['type'])}, {entity['id']})."),
    )
    result = await call("designer", state, prompt, sys_prompt=system_prompt("designer"),
                        output_schema=visual.SPEC_SCHEMA)
    if isinstance(result.structured_output, dict):
        spec = visual.clean_spec(result.structured_output)
    else:
        logbus.log(state.get("run_id"), "designer: no structured output; kept the text as the summary", kind="warn")
        spec = visual.clean_spec({"summary": result.text})
    if not any(spec[f] for f in visual.VISUAL_FIELDS if f != "height_cm") and not spec["summary"]:
        spec["summary"] = "(the designer returned an empty spec; write it here)"
    return {"visual_spec": spec, "review_status": PENDING_OUTLINE_REVIEW, "author_notes": "",
            "usage": usage("designer", result)}
