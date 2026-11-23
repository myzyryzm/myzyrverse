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

from . import commands, config, logbus, lore, metrics, runs
from .graph import build_graph, prune_stale_channels
from .nodes.maestro import llm_nodes_after
from .state import (
    FINAL_APPROVED, OUTLINE_APPROVED, RESEARCH_APPROVED, RESEARCHING,
)

STATE = {"graph": None, "checkpointer": None}
TASKS: dict[str, asyncio.Task] = {}
ERRORS: dict[str, str] = {}

# Fields the UI may edit at a gate. Anything else in an edit payload is rejected.
EDITABLE = {"research_notes", "chapter_outline", "arc_plan", "lore_doc", "draft_prose", "critique_notes",
            "proposed_ledger", "summary", "characters_present", "pov", "brief", "title",
            "author_research_notes", "research_proposals"}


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
    type: Literal["chapter", "research", "plan_arc", "lore"]
    title: str = ""
    brief: str = ""
    pov: str = ""
    researchers: list[str] = Field(default_factory=list)
    target_event_id: str = ""
    models: dict[str, str] = Field(default_factory=dict)  # node -> model id


class Start(BaseModel):
    models: dict[str, str] = Field(default_factory=dict)


class Resume(BaseModel):
    edits: dict = Field(default_factory=dict)
    models: dict[str, str] = Field(default_factory=dict)  # for the nodes that run next


class Regenerate(BaseModel):
    notes: str = ""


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
            "max_revisions": config.MAX_REVISIONS}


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
    try:
        meta = runs.create_run(run_id=body.id, run_type=body.type, title=body.title, brief=body.brief,
                               pov=body.pov, researchers=body.researchers, target_event_id=body.target_event_id,
                               models=body.models)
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
            next_nodes = llm_nodes_after(st.next[0], meta["type"])
        elif not st.values and not meta.get("researchers"):
            next_nodes = llm_nodes_after("start", meta["type"])
    return {
        "meta": meta,
        "started": bool(st.values),
        "values": values,
        "next": list(st.next or []),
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
    metrics.record_gate_review(run_id, st.next[0], st.values.get("run_type", ""), dict(st.values), body.edits)
    patch = {**body.edits, "canon": lore.build_canon(run_id)}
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
        field = {"plan_arc": "arc_plan", "lore": "lore_doc"}.get(meta["type"], "chapter_outline")
        patch = {field: {} if field == "arc_plan" else "", "review_status": RESEARCH_APPROVED}
    elif gate == "human_gate_final":
        patch = {"draft_history": [v.get("draft_prose", "")], "draft_prose": "", "critique_verdict": "",
                 "critique_notes": "", "revision_count": 0, "review_status": OUTLINE_APPROVED}
    elif gate == "human_gate_ledger":
        status = {"chapter": FINAL_APPROVED, "plan_arc": OUTLINE_APPROVED, "lore": OUTLINE_APPROVED}.get(meta["type"], RESEARCH_APPROVED)
        patch = {"proposed_ledger": [], "summary": "", "review_status": status}
    else:
        raise HTTPException(400, f"cannot regenerate at {gate}")
    patch.update(author_notes=notes, canon=lore.build_canon(run_id))
    metrics.record(run_id, "regenerate", gate=gate, has_notes=bool(notes))
    await _graph().aupdate_state(_cfg(run_id), patch, as_node=gate)
    logbus.log(run_id, f"regenerate at {gate}" + (f" with notes: {notes[:80]}" if notes else ""))
    _launch(run_id, None)
    return {"ok": True}


class Adopt(BaseModel):
    file: str


@app.post("/api/runs/{run_id}/adopt")
async def adopt_lore(run_id: str, body: Adopt):
    """Append a lore run's approved document to a prehistory file (created if missing).

    Runs never write prehistory (only a command typed in the command bar can); this is the author's explicit choice. It uses the
    document saved by the outline gate, so it includes any edits made there.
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
        lore.restore_run(run_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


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
        return FileResponse(config.FRONTEND_DIST / "index.html")
