"""FastAPI backend for the control deck.

One compiled graph, one SQLite checkpointer, thread_id = run id. Graph runs
happen in background asyncio tasks (nodes can take many minutes), and the UI
polls /api/runs/{id}/state for progress.

    uvicorn backend.app:app --reload        # dev, with `npm run dev` in frontend/
    FAKE_LLM=1 uvicorn backend.app:app      # no subscription usage
"""

from __future__ import annotations

import asyncio
import shutil
import time
import traceback
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from pydantic import BaseModel, Field

from . import assets, commands, config, imagegen, logbus, lore, metrics, runs, visual
from .graph import build_graph, prune_stale_channels
from .nodes.maestro import llm_nodes_after
from .state import (
    FINAL_APPROVED, IMAGE_WORKING, OUTLINE_APPROVED, PENDING_IMAGE_REVIEW, PENDING_OUTLINE_REVIEW, RESEARCH_APPROVED,
    RESEARCHING,
)

STATE = {"graph": None, "checkpointer": None}
TASKS: dict[str, asyncio.Task] = {}
ERRORS: dict[str, str] = {}

# Fields the UI may edit at a gate. Anything else in an edit payload is rejected.
EDITABLE = {"research_notes", "chapter_outline", "arc_plan", "lore_doc", "draft_prose", "critique_notes",
            "proposed_ledger", "summary", "characters_present", "pov", "brief", "title",
            "author_research_notes", "research_proposals", "visual_spec", "entity_draft", "style_guide",
            "image_selection"}


@asynccontextmanager
async def lifespan(app: FastAPI):
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    commands.recover()  # roll back a command the last shutdown interrupted
    async with AsyncSqliteSaver.from_conn_string(str(config.CHECKPOINT_DB)) as saver:
        STATE["checkpointer"] = saver
        STATE["graph"] = build_graph(saver)
        yield
    for t in TASKS.values():
        t.cancel()
    commands.shutdown()


app = FastAPI(title="myzyrverse", lifespan=lifespan)


@app.middleware("http")
async def command_lock(request: Request, call_next):
    """While a command edits lore/ and runs/, refuse every other write: nothing else locks those
    files, and a write landing mid-command would be lost to its rollback or show up in its diff."""
    path = request.url.path
    if (request.method not in ("GET", "HEAD", "OPTIONS") and path.startswith("/api/")
            and not path.startswith("/api/commands") and commands.is_running()):
        return JSONResponse({"detail": "a command is editing lore and runs; wait for it to finish or cancel it"},
                            status_code=409)
    return await call_next(request)


def _cfg(run_id: str) -> dict:
    return {"configurable": {"thread_id": run_id}, "recursion_limit": 100}


def _graph():
    return STATE["graph"]


def _require_run(run_id: str) -> dict:
    try:
        if not runs.exists(run_id):
            raise HTTPException(404, f"run {run_id} not found")
        return runs.read_meta(run_id)
    except ValueError as e:
        raise HTTPException(400, str(e))


def _running(run_id: str) -> bool:
    t = TASKS.get(run_id)
    return bool(t and not t.done())


def _launch(run_id: str, payload: Any) -> None:
    if _running(run_id):
        raise HTTPException(409, f"run {run_id} is already running")
    if commands.is_running():
        raise HTTPException(409, "a command is editing lore and runs; wait for it to finish or cancel it")
    ERRORS.pop(run_id, None)

    async def go():
        started, t0, outcome = runs.now_iso(), time.monotonic(), "error"
        try:
            if payload is None:  # continuing a saved run, possibly one from an older state schema
                stale = await prune_stale_channels(_graph(), _cfg(run_id))
                if stale:
                    logbus.log(run_id, f"dropped fields from an older state schema: {', '.join(stale)}", kind="warn")
                await _backfill_metrics(run_id)  # before new events, so older usage isn't lost
            await _graph().ainvoke(payload, _cfg(run_id))
            st = await _graph().aget_state(_cfg(run_id))
            outcome = f"paused:{st.next[0]}" if st.next else "finished"
            logbus.log(run_id, f"paused before {st.next[0]}" if st.next else "run finished", kind="pause")
        except asyncio.CancelledError:
            outcome = "cancelled"
            logbus.log(run_id, "run cancelled", kind="warn")
            raise
        except Exception as e:  # surface to UI; checkpoint keeps completed nodes, so Retry resumes
            ERRORS[run_id] = f"{type(e).__name__}: {e}"
            logbus.log(run_id, f"ERROR {type(e).__name__}: {e}", kind="error")
            traceback.print_exc()
        finally:
            metrics.record(run_id, "segment", started=started, ended=runs.now_iso(), outcome=outcome,
                           duration_ms=int((time.monotonic() - t0) * 1000))

    TASKS[run_id] = asyncio.create_task(go())


async def _backfill_metrics(run_id: str) -> None:
    if not metrics.needs_backfill(run_id):
        return
    st = await _graph().aget_state(_cfg(run_id))
    metrics.backfill(run_id, runs.read_meta(run_id), dict(st.values or {}))


# ---------------- runs ----------------

class NewRun(BaseModel):
    id: str
    type: Literal["chapter", "research", "plan_arc", "lore", "design", "style"]
    title: str = ""
    brief: str = ""
    pov: str = ""
    researchers: list[str] = Field(default_factory=list)
    target_event_id: str = ""
    models: dict[str, str] = Field(default_factory=dict)  # node -> model id
    # design runs: either entity_id (revise an existing entity) or entity (a new one: type, name, parents...)
    entity_id: str = ""
    entity: dict | None = None
    image_stages: list[str] = Field(default_factory=list)


# Visual run types: the entity types each may create, and the image stages each runs.
VISUAL_TYPES = {"design": visual.DESIGNABLE_TYPES, "style": ("style",)}
STYLE_STAGES = ["sample"]
DOC_KINDS = ("visual_spec", "style_guide")


def _visual_fields(body: NewRun) -> dict:
    """The meta fields of a design or style run, or a 400 explaining what is wrong with its entity."""
    types = VISUAL_TYPES[body.type]
    bad = [s for s in body.image_stages if s not in imagegen.DESIGN_STAGES]
    if body.type == "design" and bad:
        raise HTTPException(400, f"unknown image stages {bad}: a design run has {', '.join(imagegen.DESIGN_STAGES)}")
    known = lore.entity_index()
    if body.entity_id:
        if body.entity_id not in known:
            raise HTTPException(400, f"unknown entity {body.entity_id}")
        draft, new = visual.clean_entity(known[body.entity_id]), False
    elif body.entity:
        draft, new = visual.clean_entity({**body.entity, **({"type": "style"} if body.type == "style" else {})}), True
    else:
        noun = "a style" if body.type == "style" else "an entity"
        raise HTTPException(400, f"a {body.type} run needs {noun}: pick an existing one or name a new one")
    reason = visual.check_entity(draft, known, new=new, types=types)
    if reason:
        raise HTTPException(400, reason)
    pending = [m["id"] for m in runs.list_runs()
               if m["type"] in VISUAL_TYPES and m["status"] == "draft" and m.get("entity_id") == draft["id"]]
    if pending:
        raise HTTPException(400, f"{pending[0]} is already designing {draft['id']}; finish or delete it first")
    out = {"entity_id": draft["id"], "entity_draft": draft, "image_stages": []}
    if body.type == "design" and body.image_stages:
        if draft["type"] not in imagegen.DESIGN_IMAGE_TYPES:
            raise HTTPException(400, f"a {visual.TYPE_LABELS[draft['type']]} is text canon only: images are made for "
                                     f"{', '.join(visual.TYPE_LABELS[t] + 's' for t in imagegen.DESIGN_IMAGE_TYPES)}")
        out["image_stages"] = [s for s in imagegen.DESIGN_STAGES if s in body.image_stages]  # always in pipeline order
    if body.type == "style":
        out.update(style_id=draft["id"], image_stages=list(STYLE_STAGES))
    return out


def _check_entity_edit(run_id: str, run_type: str, before: dict, edited) -> dict:
    """A visual run's entity as edited at a gate: name, aliases, parents, marks and `of` may change, id and type may not."""
    draft = visual.clean_entity(edited)
    if draft["id"] != before.get("id") or draft["type"] != before.get("type"):
        raise HTTPException(400, "an entity's id and type can't change; start a new run instead")
    known = lore.entity_index(exclude_run=run_id)
    reason = visual.check_entity(draft, known, new=draft["id"] not in known, types=VISUAL_TYPES.get(run_type, ()))
    if reason:
        raise HTTPException(400, reason)
    return draft


def _check_visual_ledger(ledger: list[dict]) -> None:
    """Rows that only make sense together: a new entity's spec or guide needs the entity, and a kept image
    needs the spec or guide it was made for (when the ledger proposes one)."""
    kept = lambda e: e.get("accepted", True)  # noqa: E731
    dropped_new = {e.get("ref_id") for e in ledger if e.get("kind") == "entity" and e.get("change") == "create"
                   and not kept(e)}
    needs_entity = {e.get("ref_id") for e in ledger if e.get("kind") in (*DOC_KINDS, "asset") and kept(e)}
    orphans = sorted(needs_entity & dropped_new)
    if orphans:
        raise HTTPException(400, f"keep the entity row for {', '.join(orphans)} with its rows, or drop them all")
    docs = {e.get("ref_id"): kept(e) for e in ledger if e.get("kind") in DOC_KINDS}
    bare = sorted({e.get("ref_id") for e in ledger if e.get("kind") == "asset" and kept(e) and docs.get(e.get("ref_id")) is False})
    if bare:
        raise HTTPException(400, f"keep the spec or style guide row for {', '.join(bare)} with its images, or drop the images")


def _check_selection(values: dict, selection) -> list[str]:
    """The picks sent to approve an image stage: at least one usable image of the current stage."""
    if not isinstance(selection, list) or not selection:
        raise HTTPException(400, "pick at least one image to approve this stage, or regenerate it")
    stage = values.get("image_stage")
    ok = {c["id"] for c in values.get("image_candidates") or [] if c.get("stage") == stage and c.get("status") == "ok"}
    bad = [a for a in selection if a not in ok]
    if bad:
        raise HTTPException(400, f"not usable images of the {stage} stage: {', '.join(map(str, bad))}")
    return list(dict.fromkeys(selection))


class Start(BaseModel):
    models: dict[str, str] = Field(default_factory=dict)


class Resume(BaseModel):
    edits: dict = Field(default_factory=dict)
    models: dict[str, str] = Field(default_factory=dict)  # for the nodes that run next


class Regenerate(BaseModel):
    notes: str = ""
    # at an image gate of a design or style run: step back to the spec or guide instead of writing a new prompt
    back: bool = False


def _check_models(models: dict[str, str]) -> None:
    bad_nodes = sorted(set(models) - set(config.NODE_SETTINGS))
    if bad_nodes:
        raise HTTPException(400, f"unknown nodes {bad_nodes}")
    allowed = config.allowed_models()
    bad = sorted({m for m in models.values() if m not in allowed})
    if bad:
        raise HTTPException(400, f"unknown models {bad}")


@app.get("/api/config")
def get_config():
    return {"fake_llm": config.FAKE_LLM, "researchers": list(config.RESEARCHERS),
            "models": {k: v["model"] for k, v in config.NODE_SETTINGS.items()},
            "available_models": config.MODELS,
            "max_revisions": config.MAX_REVISIONS,
            "images": {"fake": config.FAKE_LLM or config.FAKE_IMAGES, "tiers": config.IMAGE_TIERS, **imagegen.caps()}}


@app.get("/api/runs")
def list_runs():
    return [{**m, "running": _running(m["id"])} for m in runs.list_runs()]


@app.post("/api/runs")
def create_run(body: NewRun):
    bad = [r for r in body.researchers if r not in config.RESEARCHERS]
    if bad:
        raise HTTPException(400, f"unknown researchers {bad}")
    if body.type == "plan_arc" and not body.target_event_id:
        raise HTTPException(400, "plan_arc runs need a target_event_id")
    _check_models(body.models)
    extra = _visual_fields(body) if body.type in VISUAL_TYPES else {}
    title = body.title or (extra["entity_draft"]["name"] if extra else "")
    try:
        meta = runs.create_run(run_id=body.id, run_type=body.type, title=title, brief=body.brief,
                               pov=body.pov, researchers=body.researchers, target_event_id=body.target_event_id,
                               models=body.models, extra=extra)
    except (ValueError, FileExistsError) as e:
        raise HTTPException(400, str(e))
    metrics.init(body.id)
    return meta


@app.get("/api/runs/{run_id}")
def get_run(run_id: str):
    meta = _require_run(run_id)
    return {**meta, "brief": runs.read_artifact(run_id, "brief"), "ledger": runs.read_ledger(run_id),
            "running": _running(run_id)}


@app.delete("/api/runs/{run_id}")
async def delete_run(run_id: str):
    meta = _require_run(run_id)
    if meta["status"] == "committed":
        raise HTTPException(400, "revert a committed run before deleting it")
    if _running(run_id):
        TASKS[run_id].cancel()
    await STATE["checkpointer"].adelete_thread(run_id)
    shutil.rmtree(runs.run_dir(run_id))
    logbus.clear(run_id)
    if meta["type"] == "chapter":
        runs.compile_manuscript()
    return {"ok": True}


@app.get("/api/runs/{run_id}/state")
async def run_state(run_id: str):
    meta = _require_run(run_id)
    st = await _graph().aget_state(_cfg(run_id))
    values = dict(st.values or {})
    values.pop("canon", None)
    usage = values.pop("usage", []) or []
    next_nodes: list[str] = []
    if not _running(run_id):
        if st.next:
            next_nodes = llm_nodes_after(st.next[0], meta["type"], values)
        elif not st.values and not meta.get("researchers"):
            next_nodes = llm_nodes_after("start", meta["type"])
    images = None
    if meta["type"] in VISUAL_TYPES:
        images = {**imagegen.caps(), "spent_today_usd": metrics.image_spend_today(), "fake": config.FAKE_LLM or config.FAKE_IMAGES,
                  "stages": {k: {f: s[f] for f in ("label", "tier", "n", "size", "aspect")} for k, s in imagegen.STAGES.items()},
                  "estimate_usd": {t: imagegen.estimate_cost(t) for t in imagegen.TIERS}}
    return {
        "images": images,
        "meta": meta,
        "started": bool(st.values),
        "values": values,
        "next": list(st.next or []),
        # Changes whenever the run's state does: the UI ties unsent gate edits to it, so edits made
        # against an older state (before a Resume, Regenerate or command) are never sent.
        "checkpoint": ((st.config or {}).get("configurable") or {}).get("checkpoint_id"),
        "next_nodes": next_nodes,
        "running": _running(run_id),
        "error": ERRORS.get(run_id),
        "log": logbus.tail(run_id),
        "usage": usage,
        "cost_usd": round(sum(u.get("cost_usd") or 0 for u in usage), 4),
    }


@app.get("/api/metrics")
async def get_metrics():
    """Cost, time, tokens and review stats per run and across all runs."""
    summaries = []
    metas = runs.list_runs()
    for meta in metas:
        if not _running(meta["id"]):  # a running run backfills itself on launch
            await _backfill_metrics(meta["id"])
        summaries.append({**metrics.summarize(meta["id"], meta), "running": _running(meta["id"])})
    summaries.sort(key=lambda s: s.get("created_at") or "", reverse=True)
    totals = metrics.summarize_all(summaries)
    used = [m["model"] for m in totals["models"] if m["model"] != "?"]
    return {"totals": totals, "by_model": metrics.by_model(metas, used), "runs": summaries}


@app.post("/api/runs/{run_id}/start")
async def start_run(run_id: str, body: Start | None = None):
    meta = _require_run(run_id)
    st = await _graph().aget_state(_cfg(run_id))
    if st.values:
        raise HTTPException(400, "run already started; use resume or retry")
    chosen = body.models if body else {}
    _check_models(chosen)
    models = {**(meta.get("models") or {}), **chosen}
    if chosen:
        runs.update_meta(run_id, models=models)
    initial = {
        "run_id": run_id,
        "run_type": meta["type"],
        "title": meta.get("title", ""),
        "brief": runs.read_artifact(run_id, "brief"),
        "pov": meta.get("pov", ""),
        "researchers": meta.get("researchers", []),
        "target_event_id": meta.get("target_event_id", ""),
        "models": models,
        "canon": lore.build_canon(run_id),
        "author_research_notes": "",
        "revision_count": 0,
        "review_status": RESEARCHING,
    }
    if meta["type"] in VISUAL_TYPES:
        initial.update(entity_id=meta["entity_id"], entity_draft=meta["entity_draft"],
                       image_stages=meta.get("image_stages") or [], style_id=meta.get("style_id", ""),
                       image_stage="", image_prompt="", image_jobs=[], image_candidates=[], image_fresh=[],
                       image_selection=[], image_picks={}, image_count=0, image_spend_usd=0.0, image_notice="")
        initial["visual_spec" if meta["type"] == "design" else "style_guide"] = {}
    logbus.log(run_id, f"start ({meta['type']})")
    _launch(run_id, initial)
    return {"ok": True}


@app.post("/api/runs/{run_id}/resume")
async def resume_run(run_id: str, body: Resume):
    """Apply gate edits, refresh canon (you may have edited lore while paused), continue."""
    _require_run(run_id)
    st = await _graph().aget_state(_cfg(run_id))
    if not st.next:
        raise HTTPException(400, "run is not paused at a gate")
    bad = set(body.edits) - EDITABLE
    if bad:
        raise HTTPException(400, f"fields not editable: {sorted(bad)}")
    _check_models(body.models)
    if st.next[0] == "human_gate_research":
        proposals = body.edits.get("research_proposals", st.values.get("research_proposals")) or []
        undecided = sum(p.get("decision", "pending") == "pending" for p in proposals)
        if undecided:
            raise HTTPException(400, f"{undecided} proposal(s) still need a decision: accept, maybe or reject")
    edits = dict(body.edits)
    run_type = st.values.get("run_type", "")
    for field, clean in (("visual_spec", visual.clean_spec), ("style_guide", visual.clean_style)):
        if field in edits:
            if not isinstance(edits[field], dict):
                raise HTTPException(400, f"{field} must be an object")
            edits[field] = clean(edits[field])
    if "entity_draft" in edits:
        edits["entity_draft"] = _check_entity_edit(run_id, run_type, st.values.get("entity_draft") or {},
                                                   edits["entity_draft"])
        runs.update_meta(run_id, entity_draft=edits["entity_draft"])
    if st.next[0] == "human_gate_image":
        edits["image_selection"] = _check_selection(dict(st.values), edits.get("image_selection",
                                                                              st.values.get("image_selection")))
    elif "image_selection" in edits:
        raise HTTPException(400, "image_selection is only sent at the image gate")
    if st.next[0] == "human_gate_ledger" and run_type in VISUAL_TYPES:
        _check_visual_ledger(edits.get("proposed_ledger", st.values.get("proposed_ledger")) or [])
    if st.next[0] == "human_gate_ledger":
        # Commit writes kept prehistory edits into the files: every passage must still be found, once.
        kept = [e for e in edits.get("proposed_ledger", st.values.get("proposed_ledger")) or []
                if e.get("kind") == "prehistory_edit" and e.get("accepted", True)]
        problems = lore.check_prehistory_edits(kept)
        if problems:
            raise HTTPException(400, "fix or drop these prehistory edits: " + "; ".join(problems))
    metrics.record_gate_review(run_id, st.next[0], st.values.get("run_type", ""), dict(st.values), edits)
    patch = {**edits, "canon": lore.build_canon(run_id)}
    if body.models:
        models = {**(st.values.get("models") or {}), **body.models}
        patch["models"] = models
        runs.update_meta(run_id, models=models)
    if "brief" in body.edits:
        runs.write_artifact(run_id, "brief", body.edits["brief"])
    meta_fields = {k: body.edits[k] for k in ("pov", "title", "characters_present") if k in body.edits}
    if meta_fields:
        runs.update_meta(run_id, **meta_fields)
    await _graph().aupdate_state(_cfg(run_id), patch)
    logbus.log(run_id, f"resume from {st.next[0]}" + (f" with edits to {', '.join(sorted(body.edits))}" if body.edits else "")
               + (f"; models {', '.join(f'{n}={m}' for n, m in sorted(body.models.items()))}" if body.models else ""))
    _launch(run_id, None)
    return {"ok": True}


@app.post("/api/runs/{run_id}/retry")
async def retry_run(run_id: str):
    """Re-run after an error: the checkpoint resumes at the node that failed."""
    _require_run(run_id)
    logbus.log(run_id, "retry")
    _launch(run_id, None)
    return {"ok": True}


@app.post("/api/runs/{run_id}/cancel")
async def cancel_run(run_id: str):
    if _running(run_id):
        TASKS[run_id].cancel()
    return {"ok": True}


@app.post("/api/runs/{run_id}/regenerate")
async def regenerate(run_id: str, body: Regenerate):
    """Redo the phase the run is paused at, optionally steered by author notes.

    The patch is written as if the gate had run (as_node=gate), so the next
    node is the Maestro, which sees the cleared fields and re-dispatches.
    At the final gate this is the "force rewrite": the current draft is kept as
    the previous draft and the writer revises it against your notes.
    """
    meta = _require_run(run_id)
    st = await _graph().aget_state(_cfg(run_id))
    if not st.next:
        raise HTTPException(400, "run is not paused at a gate")
    gate = st.next[0]
    v = st.values
    notes = body.notes.strip()
    if gate == "human_gate_research":
        patch = {"research_complete": False, "research_notes": "", "review_status": RESEARCHING,
                 "research_background": [], "research_proposals": [], "research_proposals_cut": [],
                 "research_sources": [],
                 **{f"{r}_research": {} for r in config.RESEARCHERS}}
    elif gate == "human_gate_outline":
        field = {"plan_arc": "arc_plan", "lore": "lore_doc", "design": "visual_spec",
                 "style": "style_guide"}.get(meta["type"], "chapter_outline")
        patch = {field: {} if field in ("arc_plan", "visual_spec", "style_guide") else "",
                 "review_status": RESEARCH_APPROVED}
    elif gate == "human_gate_image" and body.back:
        # Back to the spec (or style guide): the images showed it needs changing. Approving it again starts
        # the image stages over from the new text; the images made so far stay listed and pickable.
        patch = {"image_stage": "", "image_prompt": "", "image_jobs": [], "image_fresh": [], "image_notice": "",
                 "image_selection": [], "review_status": PENDING_OUTLINE_REVIEW}
    elif gate == "human_gate_image":
        # A new prompt for the stage: the art director runs again with the notes, then image_gen.
        # Earlier candidates stay listed (and pickable).
        patch = {"image_prompt": "", "image_jobs": [], "image_fresh": [], "image_notice": "",
                 "image_selection": [], "review_status": IMAGE_WORKING}
    elif gate == "human_gate_final":
        patch = {"draft_history": [v.get("draft_prose", "")], "draft_prose": "", "critique_verdict": "",
                 "critique_notes": "", "revision_count": 0, "review_status": OUTLINE_APPROVED}
    elif gate == "human_gate_ledger" and meta["type"] in VISUAL_TYPES:
        # The rows are built in code, so rebuilding them changes nothing: step back instead, to the last
        # image stage's picks, or (no image stages) to the spec.
        back = PENDING_IMAGE_REVIEW if v.get("image_stages") else PENDING_OUTLINE_REVIEW
        patch = {"proposed_ledger": [], "summary": "", "review_status": back}
    elif gate == "human_gate_ledger":
        status = {"chapter": FINAL_APPROVED, "plan_arc": OUTLINE_APPROVED, "lore": OUTLINE_APPROVED}.get(
            meta["type"], RESEARCH_APPROVED)
        patch = {"proposed_ledger": [], "summary": "", "review_status": status}
    else:
        raise HTTPException(400, f"cannot regenerate at {gate}")
    pass_notes = notes
    if gate == "human_gate_research" and notes:
        # Corrections to the research hold for the rest of the run, not one pass: append them to the
        # author's research notes (never cleared; every later node reads them, the editor included).
        kept = (v.get("author_research_notes") or "").strip()
        if f"\n\n{notes}\n\n" not in f"\n\n{kept}\n\n":  # skip only a whole repeated note
            patch["author_research_notes"] = f"{kept}\n\n{notes}".strip()
        pass_notes = ""
    patch.update(author_notes=pass_notes, canon=lore.build_canon(run_id))
    metrics.record(run_id, "regenerate", gate=gate, has_notes=bool(notes), notes=notes, back=body.back)
    await _graph().aupdate_state(_cfg(run_id), patch, as_node=gate)
    logbus.log(run_id, f"regenerate at {gate}" + (f" with notes: {notes[:80]}" if notes else ""))
    _launch(run_id, None)
    return {"ok": True}


class ImageAction(BaseModel):
    op: Literal["edit", "mix", "more", "discard", "restore"]
    assets: list[str] = Field(default_factory=list)
    instruction: str = ""
    n: int = 1
    tier: Literal["mid", "premium"] | None = None
    # the author's unsent picks, kept across the action (the sandbox drops local edits while a run works)
    selection: list[str] | None = None


MAX_MORE = 8


@app.post("/api/runs/{run_id}/image-action")
async def image_action(run_id: str, body: ImageAction):
    """At the image gate: edit one image, mix several, make more, or discard/restore candidates.

    Edit, mix and more queue a job as if the image gate had run (the Regenerate pattern), so the run
    generates the images and pauses at the same gate again. Discard and restore only mark candidates.
    """
    _require_run(run_id)
    if _running(run_id):
        raise HTTPException(409, f"run {run_id} is already running")
    st = await _graph().aget_state(_cfg(run_id))
    if list(st.next or []) != ["human_gate_image"]:
        raise HTTPException(400, "run is not paused at an image gate")
    v = dict(st.values)
    stage = v.get("image_stage") or ""
    cands = {c["id"]: c for c in v.get("image_candidates") or []}
    unknown = [a for a in body.assets if a not in cands]
    if unknown:
        raise HTTPException(400, f"unknown images: {', '.join(unknown)}")
    selection = [a for a in (body.selection if body.selection is not None else v.get("image_selection") or [])
                 if a in cands]

    if body.op in ("discard", "restore"):
        if not body.assets:
            raise HTTPException(400, "name the images to discard or restore")
        flag = body.op == "discard"
        updated = [{**c, "discarded": flag} if c["id"] in body.assets else c for c in cands.values()]
        if flag:
            selection = [a for a in selection if a not in body.assets]
        # Written as the maestro: the run stays paused before the same gate (see command_drafts).
        await _graph().aupdate_state(_cfg(run_id), {"image_candidates": updated, "image_selection": selection},
                                     as_node="maestro")
        return {"ok": True}

    instruction = body.instruction.strip()
    usable = [a for a in body.assets if cands[a].get("status") == "ok"]
    if len(usable) != len(body.assets):
        raise HTTPException(400, "blocked or failed images can't be edited, mixed or varied")
    if body.op == "edit" and (len(usable) != 1 or not instruction):
        raise HTTPException(400, "an edit takes one image and an instruction")
    if body.op == "mix" and (len(usable) < 2 or not instruction):
        raise HTTPException(400, "a mix takes two or more images and an instruction")
    if body.op == "more" and len(usable) > 1:
        raise HTTPException(400, "more images take at most one image to vary")
    if len(usable) > 6:
        raise HTTPException(400, "at most 6 reference images per call")
    n = 1 if body.op in ("edit", "mix") else max(1, min(body.n, MAX_MORE))
    spec = imagegen.STAGES[stage]
    tier = body.tier or (cands[usable[0]].get("tier") if usable else None) or spec["tier"]
    est = imagegen.estimate_cost(tier, spec["size"], len(usable))
    reason = imagegen.cap_reason(int(v.get("image_count") or 0), float(v.get("image_spend_usd") or 0),
                                 metrics.image_spend_today(), est, n)
    if reason:
        raise HTTPException(400, f"over the image cap: {reason}")
    job = {"job_id": assets.next_job_id(run_id, v), "op": body.op, "n": n, "tier": tier, "parents": usable,
           "instruction": instruction, "by": "author"}
    metrics.record(run_id, "image_action", op=body.op, n=n, tier=tier, assets=usable, has_instruction=bool(instruction))
    patch = {"image_jobs": [job], "image_fresh": [], "image_notice": "", "image_selection": selection,
             "review_status": IMAGE_WORKING, "canon": lore.build_canon(run_id)}
    await _graph().aupdate_state(_cfg(run_id), patch, as_node="human_gate_image")
    logbus.log(run_id, f"image action: {body.op} ×{n} ({tier})" + (f" on {', '.join(usable)}" if usable else "")
               + (f": {instruction[:80]}" if instruction else ""))
    _launch(run_id, None)
    return {"ok": True, "job_id": job["job_id"], "estimate_usd": round(est * n, 4)}


# ---------------- assets ----------------

@app.get("/api/assets/{asset_id}")
def asset_file(asset_id: str, size: Literal["thumb", "preview", "full"] = "thumb"):
    """An image: a cached preview (thumb 384px, preview 1568px) or the original file."""
    try:
        assets.parse_id(asset_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    path = assets.image_path(asset_id) if size == "full" else assets.preview(asset_id, size)
    if path is None:
        raise HTTPException(404, f"no image file for {asset_id}")
    rec = assets.record(asset_id) or {}
    return FileResponse(path, media_type="image/jpeg" if size != "full" else rec.get("mime") or "image/jpeg",
                        headers={"Cache-Control": "private, max-age=3600"})


@app.get("/api/assets/{asset_id}/record")
def asset_record(asset_id: str):
    """How an image was made: prompt, model, tier, parameters, references, cost."""
    try:
        assets.parse_id(asset_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    rec = assets.record(asset_id)
    if rec is None:
        raise HTTPException(404, f"no record for {asset_id}")
    return {**rec, "file_missing": bool(rec.get("file")) and assets.image_path(asset_id) is None}


class Adopt(BaseModel):
    file: str


@app.post("/api/runs/{run_id}/adopt")
async def adopt_lore(run_id: str, body: Adopt):
    """Append a lore run's approved document to a prehistory file (created if missing).

    Runs write prehistory only through prehistory edits the author kept at the ledger gate (and the command
    bar); appending a whole document is the author's explicit choice. It uses the document saved by the
    outline gate, so it includes any edits made there.
    """
    meta = _require_run(run_id)
    if meta["type"] != "lore":
        raise HTTPException(400, "only lore runs can be adopted into prehistory")
    st = await _graph().aget_state(_cfg(run_id))
    at_ledger = not _running(run_id) and list(st.next or []) == ["human_gate_ledger"]
    if not (at_ledger or meta["status"] == "committed"):
        raise HTTPException(400, "adopt from the ledger gate or after commit")
    doc = runs.read_artifact(run_id, "lore").strip()
    if not doc:
        raise HTTPException(400, "this run has no approved lore document")
    try:
        existing = lore.read_prehistory(body.file).rstrip()
        lore.write_prehistory(body.file, (existing + "\n\n" if existing else "") + doc + "\n")
    except ValueError as e:
        raise HTTPException(400, str(e))
    name = body.file.removesuffix(".md")
    updated = runs.update_meta(run_id, adopted_to=name, adopted_at=runs.now_iso())
    logbus.log(run_id, f"adopted lore document into prehistory/{name}.md")
    return updated


@app.post("/api/runs/{run_id}/revert")
def revert(run_id: str):
    _require_run(run_id)
    try:
        return {"warnings": lore.revert_run(run_id)}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/runs/{run_id}/restore")
def restore(run_id: str):
    _require_run(run_id)
    try:
        warnings = lore.restore_run(run_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "warnings": warnings}


# ---------------- commands (the command bar) ----------------

class NewCommand(BaseModel):
    text: str
    model: str = ""


def _command(cid: str) -> dict:
    try:
        return commands.load(cid)
    except KeyError:
        raise HTTPException(404, f"command {cid} not found")


def _runs_busy() -> list[str]:
    return sorted(rid for rid in TASKS if _running(rid))


@app.post("/api/commands")
async def command_create(body: NewCommand):
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "type an instruction first")
    model = body.model or config.NODE_SETTINGS["commander"]["model"]
    if model not in config.allowed_models():
        raise HTTPException(400, f"unknown model {model}")
    if commands.is_running():
        raise HTTPException(409, "another command is still running")
    busy = _runs_busy()
    if busy:
        raise HTTPException(409, f"wait for {', '.join(busy)} to pause or finish; commands edit the files runs write")
    return commands.start(text, model, graph=_graph())


@app.get("/api/commands")
def command_list():
    return {"running": commands.running_id(), "commands": commands.list_records()}


@app.get("/api/commands/{cid}")
def command_get(cid: str):
    return {**commands.public(_command(cid)), "log": logbus.tail(commands.log_key(cid))}


@app.post("/api/commands/{cid}/cancel")
async def command_cancel(cid: str):  # async: Task.cancel() must run on the event loop's thread
    _command(cid)
    commands.cancel(cid)
    return {"ok": True}


@app.post("/api/commands/{cid}/undo")
async def command_undo(cid: str):
    _command(cid)
    if commands.is_running():
        raise HTTPException(409, "wait for the running command to finish")
    busy = _runs_busy()
    if busy:
        raise HTTPException(409, f"wait for {', '.join(busy)} to pause or finish")
    try:
        return await commands.undo(cid, graph=_graph())
    except ValueError as e:
        raise HTTPException(400, str(e))
    except commands.UndoConflict as e:
        raise HTTPException(409, "edited again since the command ran, so undo would overwrite that: "
                                 + ", ".join(e.paths))


# ---------------- lore ----------------

class TextBody(BaseModel):
    text: str


class ManualEntry(BaseModel):
    run_id: str | None = None
    kind: str = "lore"
    entity: str = ""
    change: str = ""
    detail: str
    ref_id: str = ""


class NewQuestion(BaseModel):
    question: str
    about: str = ""


class NewHook(BaseModel):
    text: str
    about: str = ""


class NewEvent(BaseModel):
    title: str
    description: str = ""
    scope: Literal["arc", "chapter"] = "arc"
    category: Literal["world", "personal"] = "world"
    parent_id: str | None = None
    characters: list[str] = Field(default_factory=list)
    target_run: str = ""


@app.get("/api/lore/prehistory")
def prehistory_list():
    return {name: lore.read_prehistory(name) for name in lore.list_prehistory()}


@app.put("/api/lore/prehistory/{name}")
def prehistory_write(name: str, body: TextBody):
    try:
        lore.write_prehistory(name, body.text)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.delete("/api/lore/prehistory/{name}")
def prehistory_delete(name: str):
    try:
        lore.delete_prehistory(name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.get("/api/lore/present")
def present():
    return {"entries": lore.present_entries(), "markdown": lore.materialize_present()}


@app.post("/api/lore/present/entries")
def present_add(body: ManualEntry):
    if body.run_id:
        _require_run(body.run_id)
    return lore.add_manual_entry(body.model_dump(exclude={"run_id"}), run_id=body.run_id)


@app.patch("/api/lore/present/entries/{entry_id}")
def present_update(entry_id: str, patch: dict):
    try:
        lore.update_present_entry(entry_id, patch)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.delete("/api/lore/present/entries/{entry_id}")
def present_delete(entry_id: str):
    try:
        lore.delete_present_entry(entry_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.get("/api/lore/open-questions")
def questions_list():
    return lore.open_questions()


@app.post("/api/lore/open-questions")
def questions_create(body: NewQuestion):
    return lore.create_question(body.question, body.about)


@app.patch("/api/lore/open-questions/{item_id}")
def questions_update(item_id: str, patch: dict):
    lore.update_question(item_id, patch)
    return {"ok": True}


@app.delete("/api/lore/open-questions/{item_id}")
def questions_delete(item_id: str):
    lore.delete_question(item_id)
    return {"ok": True}


@app.get("/api/lore/hooks")
def hooks_list():
    return lore.hooks()


@app.post("/api/lore/hooks")
def hooks_create(body: NewHook):
    if not body.text.strip():
        raise HTTPException(400, "a hook needs text")
    return lore.create_hook(body.text.strip(), body.about.strip())


@app.delete("/api/lore/hooks/{item_id}")
def hooks_delete(item_id: str):
    lore.delete_hook(item_id)
    return {"ok": True}


@app.get("/api/lore/events")
def events_list():
    return lore.events()


@app.post("/api/lore/events")
def events_create(body: NewEvent):
    return lore.create_event(**body.model_dump())


@app.patch("/api/lore/events/{item_id}")
def events_update(item_id: str, patch: dict):
    lore.update_event(item_id, patch)
    return {"ok": True}


@app.delete("/api/lore/events/{item_id}")
def events_delete(item_id: str):
    lore.delete_event(item_id)
    return {"ok": True}


class LaneBody(BaseModel):
    ids: list[str] = Field(default_factory=list)


@app.get("/api/lore/timelines")
def timelines_get():
    return lore.timelines_view()


@app.put("/api/lore/timelines/{lane}")
def timelines_put(lane: str, body: LaneBody):
    try:
        return lore.set_lane(lane, body.ids)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/lore/entities")
def entities_list():
    """The visual canon: every entity with its own spec, its resolved (inherited) spec and that spec's hash."""
    return lore.entities()


@app.get("/api/lore/styles")
def styles_list():
    """Styles with a committed guide and the sample images still in canon."""
    return lore.styles()


@app.get("/api/timeline")
def timeline():
    return runs.timeline()


@app.get("/api/manuscript")
def manuscript():
    p = config.MANUSCRIPT_FILE
    return {"text": p.read_text() if p.exists() else ""}


# ---------------- frontend (production build) ----------------

if config.FRONTEND_DIST.exists():
    app.mount("/assets", StaticFiles(directory=config.FRONTEND_DIST / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str):
        # Revalidate every load so a rebuilt frontend shows up on reload; the hashed assets can stay cached.
        return FileResponse(config.FRONTEND_DIST / "index.html", headers={"Cache-Control": "no-cache"})
