"""The command bar: free-text instructions the commander agent carries out on lore/ and runs/.

A command applies in full or not at all. Every file it may touch is snapshotted
first; an agent error, a cancel, a server restart mid-command, or edits that
would stop the app from loading its files all restore the snapshot. A finished
command keeps the before/after text of each file it changed (and of each run
state field, see command_drafts), so Undo can put them back.

Records live in data/commands/<id>.json; only the running task is held in memory.
While a command runs, app.py refuses every other write (runs, lore edits), so the
snapshot and the rollback only ever see the agent's edits.
"""

from __future__ import annotations

import asyncio
import difflib
import json
import os
import re
import traceback
import uuid
from datetime import datetime
from pathlib import Path

from . import command_drafts, config, logbus, lore, runs
from .nodes.common import load_prompt
from .runner import run_agent

COMMAND_HEADING = "## Command\n\n"  # the author's text follows this, last in the prompt (fakes.py reads it)
TEXT_SUFFIXES = (".md", ".json")
PROTECTED_META = ("id", "type", "status", "order", "created_at", "committed_at", "entity_id")
ID_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{4}$")
KEEP = 30  # finished command records kept on disk
MAX_DIFF_LINES = 400  # per file, in the rendered diff
CONTEXT = 2  # unchanged lines shown around each change
MAX_TURNS = 300  # a rename across every run can take many edits; running out rolls everything back

# The one command that may be running. phase: "export" | "agent" | "finishing".
_CURRENT: dict = {"id": None, "task": None, "record": None, "cancel_requested": False, "phase": None}


class CommandError(Exception):
    pass


class UndoConflict(Exception):
    def __init__(self, paths: list[str]):
        super().__init__(", ".join(paths))
        self.paths = paths


# ---------------- paths and the write guard ----------------

def workspace() -> Path:
    """The folder holding lore/ and runs/ (config.WORKSPACE, derived so tests can move it)."""
    return config.LORE_DIR.parent


def _abs(rel: str) -> Path:
    return workspace() / rel


def _rel(path: Path) -> str:
    return path.relative_to(workspace()).as_posix()


def _read(rel: str) -> str | None:
    p = _abs(rel)
    return p.read_text() if p.exists() else None


def _write(rel: str, text: str) -> None:
    p = _abs(rel)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def write_denied(file_path: str) -> str | None:
    """Why the commander may not write this file, or None if it may.

    Allowed: existing or new .md/.json files under lore/ (except lore/sources/), and existing
    .md/.json files inside a run's folder (except metrics.json, which the app writes).
    """
    if not file_path:
        return "no file path given"
    raw = Path(file_path)
    if not raw.is_absolute():
        return "use an absolute path"
    p = raw.resolve()  # follows symlinks and "..", so neither can lead outside
    if p.suffix not in TEXT_SUFFIXES:
        return "only .md and .json files can be edited"
    lore_dir, runs_dir = config.LORE_DIR.resolve(), config.RUNS_DIR.resolve()
    root = next((r for r in (lore_dir, runs_dir) if r in p.parents), None)
    if root is None:
        return "outside lore/ and runs/"
    rel = p.relative_to(root)
    if any(part.startswith(".") for part in rel.parts):
        return "hidden files can't be edited"
    if root == lore_dir:
        return "lore/sources/ is research material and can't be edited" if rel.parts[0] == "sources" else None
    if len(rel.parts) < 2:
        return "only files inside a run's folder can be edited"
    if rel.name == "metrics.json":
        return "metrics.json is written by the app"
    if len(rel.parts) > 2 and rel.parts[1] in ("candidates", "assets"):
        return "image records are written by the app"
    if not p.exists():
        return "new files can't be created under runs/"
    return None


# ---------------- snapshot, validation, rollback ----------------

def snapshot() -> dict[str, str]:
    """Every file the commander may edit, keyed by path relative to the workspace."""
    out: dict[str, str] = {}
    for root in (config.LORE_DIR, config.RUNS_DIR):
        if not root.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(root):  # does not follow symlinked folders
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            for name in sorted(filenames):
                path = Path(dirpath) / name
                if path.is_symlink() or write_denied(str(path)):
                    continue
                try:
                    out[_rel(path)] = path.read_text()
                except UnicodeDecodeError:
                    continue
    return out


def rollback(before: dict[str, str]) -> None:
    """Put every editable file back as it was in `before`, and remove files added since."""
    now = snapshot()
    for rel, text in before.items():
        if now.get(rel) != text:
            _write(rel, text)
    for rel in now.keys() - before.keys():
        _abs(rel).unlink(missing_ok=True)


def _is_run_meta(rel: str) -> bool:
    parts = rel.split("/")
    return len(parts) == 3 and parts[0] == config.RUNS_DIR.name and parts[2] == "meta.json"


def _entity_ids(data) -> set[str]:
    """Entity ids in a ledger (entity, spec, style and asset rows) or in lore/entities.json."""
    if isinstance(data, dict):  # lore/entities.json: {items, overrides}
        return {str(i.get("id")) for i in data.get("items") or [] if isinstance(i, dict)} | set(data.get("overrides") or {})
    return {str(e.get("ref_id")) for e in data or []
            if isinstance(e, dict) and e.get("kind") in ("entity", "visual_spec", "style_guide", "asset")}


def _asset_keys(data) -> set[tuple]:
    """(asset id, file hash) of every asset row: what ties a ledger row to an image file."""
    if not isinstance(data, list):
        return set()
    return {(str((e.get("data") or {}).get("asset_id")), str((e.get("data") or {}).get("sha256")))
            for e in data if isinstance(e, dict) and e.get("kind") == "asset" and isinstance(e.get("data"), dict)}


def validate(before: dict[str, str], after: dict[str, str]) -> str | None:
    """A reason the edited files would break the app, or None if they still load."""
    for rel, text in after.items():
        if before.get(rel) == text or not rel.endswith(".json"):
            continue
        try:
            data = json.loads(text)
        except ValueError as e:
            return f"{rel} is no longer valid JSON ({e})"
        if _is_run_meta(rel):
            if not isinstance(data, dict):
                return f"{rel} must stay a JSON object"
            try:
                old = json.loads(before.get(rel) or "{}")
            except ValueError:
                old = {}
            changed = [k for k in PROTECTED_META if old.get(k) != data.get(k)]
            if changed:
                return f"{rel}: a command can't change {', '.join(changed)}"
        if rel.endswith("/ledger.json") or rel == f"{config.LORE_DIR.name}/entities.json":
            # Entity ids are what images and later runs point at: a rename changes the name, never the id.
            try:
                old_ids, new_ids = _entity_ids(json.loads(before.get(rel) or "[]")), _entity_ids(data)
            except ValueError:
                old_ids, new_ids = set(), _entity_ids(data)
            if old_ids != new_ids:
                return (f"{rel}: a command can't change entity ids "
                        f"({', '.join(sorted(old_ids ^ new_ids))}); rename the entity's name instead")
            try:
                old_assets = _asset_keys(json.loads(before.get(rel) or "[]"))
            except ValueError:
                old_assets = set()
            if old_assets != _asset_keys(data):
                return f"{rel}: a command can't change which image files the ledger points at"
    try:  # the loaders every panel and every run's canon go through
        runs.list_runs()
        runs.timeline()
        lore.build_canon("")
        lore.hooks()
        lore.present_entries()
    except Exception as e:
        return f"the edited files no longer load ({type(e).__name__}: {e})"
    return None


# ---------------- diffs ----------------

def _tokens(line: str) -> list[str]:
    return re.findall(r"\s+|\w+|[^\w\s]", line)


def _push(segs: list, text: str, hl: int) -> None:
    if not text:
        return
    if segs and segs[-1][1] == hl:
        segs[-1][0] += text
    else:
        segs.append([text, hl])


def _word_segs(a: str, b: str) -> tuple[list, list]:
    """Segments [text, highlighted] for an old and a new line, highlighting the words that differ."""
    ta, tb = _tokens(a), _tokens(b)
    sa: list = []
    sb: list = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ta, tb, autojunk=False).get_opcodes():
        hl = 0 if tag == "equal" else 1
        _push(sa, "".join(ta[i1:i2]), hl)
        _push(sb, "".join(tb[j1:j2]), hl)
    return sa or [["", 0]], sb or [["", 0]]


def render_change(path: str, before: str | None, after: str | None, *, in_progress: bool = False) -> dict:
    """A file's diff for the UI: hunks of context, removed and added lines, with changed words marked.

    Lore paragraphs are often one long line, so a replaced line is paired with its new version
    and diffed word by word; otherwise a one-word rename would show as a whole paragraph swapped.
    """
    a = before.splitlines() if before is not None else []
    b = after.splitlines() if after is not None else []
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    added = removed = 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != "equal":
            removed += i2 - i1
            added += j2 - j1
    hunks, shown, truncated = [], 0, False
    for group in sm.get_grouped_opcodes(CONTEXT):
        lines: list[dict] = []
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                lines += [{"op": " ", "segs": [[line, 0]]} for line in a[i1:i2]]
                continue
            old, new = a[i1:i2], b[j1:j2]
            pairs = [_word_segs(old[k], new[k]) for k in range(min(len(old), len(new)))] if tag == "replace" else []
            lines += [{"op": "-", "segs": pairs[k][0] if k < len(pairs) else [[line, 0]]} for k, line in enumerate(old)]
            lines += [{"op": "+", "segs": pairs[k][1] if k < len(pairs) else [[line, 0]]} for k, line in enumerate(new)]
        hunks.append({"header": f"line {group[0][3] + 1}", "lines": lines})
        shown += len(lines)
        if shown >= MAX_DIFF_LINES:
            truncated = True
            break
    kind = "added" if before is None else "deleted" if after is None else "modified"
    return {"path": path, "kind": kind, "in_progress": in_progress, "added": added, "removed": removed,
            "truncated": truncated, "hunks": hunks}


# ---------------- records ----------------

def _dir() -> Path:
    return config.DATA_DIR / "commands"


def _record_path(cid: str) -> Path:
    return _dir() / f"{cid}.json"


def _pending_path(cid: str) -> Path:
    return _dir() / f"{cid}.pending.json"


def _save(rec: dict) -> None:
    _dir().mkdir(parents=True, exist_ok=True)
    tmp = _record_path(rec["id"]).with_suffix(".tmp")
    tmp.write_text(json.dumps(rec, indent=1, ensure_ascii=False))
    tmp.replace(_record_path(rec["id"]))


def log_key(cid: str) -> str:
    return f"cmd:{cid}"  # a colon can't appear in a run id, so command logs never mix with a run's


def load(cid: str) -> dict:
    if not ID_RE.match(cid):
        raise KeyError(cid)
    cur = _CURRENT["record"]
    if cur is not None and cur["id"] == cid:
        return cur
    p = _record_path(cid)
    if not p.exists():
        raise KeyError(cid)
    return json.loads(p.read_text())


def public(rec: dict, *, hunks: bool = True) -> dict:
    """The record as the UI sees it: without the stored file contents."""
    out = {k: v for k, v in rec.items() if k not in ("files", "state_changes")}
    out["can_undo"] = rec["status"] == "done" and bool(rec.get("files") or rec.get("state_changes"))
    out["cancelling"] = rec["id"] == running_id() and _CURRENT["cancel_requested"]
    if not hunks:
        out["changes"] = [{k: v for k, v in c.items() if k != "hunks"} for c in rec.get("changes", [])]
    return out


def _record_files() -> list[Path]:
    if not _dir().exists():
        return []
    return sorted((p for p in _dir().glob("*.json") if ID_RE.match(p.stem)), reverse=True)


def list_records() -> list[dict]:
    out = []
    for p in _record_files()[:KEEP]:
        try:
            out.append(public(load(p.stem), hunks=False))
        except (KeyError, ValueError):
            continue
    return out


def _prune() -> None:
    for p in _record_files()[KEEP:]:
        p.unlink(missing_ok=True)


# ---------------- running a command ----------------

def is_running() -> bool:
    t = _CURRENT["task"]
    return bool(t and not t.done())


def running_id() -> str | None:
    return _CURRENT["id"] if is_running() else None


def _guard(rec: dict, key: str):
    def guard(path: str) -> str | None:
        reason = write_denied(path)
        if reason:
            if len(rec["denied"]) < 50:
                rec["denied"].append({"path": path, "reason": reason})
            logbus.log(key, f"refused write to {path}: {reason}", kind="warn")
        return reason
    return guard


def _prompt(text: str, drafts: list[command_drafts.Draft]) -> str:
    parts = [f"Workspace (your working directory): {workspace().resolve()}"]
    if drafts:
        parts.append("Runs whose in-progress state is exported to `runs/<id>/_draft/` for this command:\n"
                     + "\n".join(f"- {d.run_id} ({d.where}): {', '.join(d.fields)}" for d in drafts))
    return "\n\n".join(parts) + "\n\n" + COMMAND_HEADING + text.strip()


def start(text: str, model: str, graph=None) -> dict:
    """Launch a command in the background. `graph` (the app's compiled graph) lets it reach run state."""
    if is_running():
        raise RuntimeError("a command is already running")
    cid = f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}"
    rec = {"id": cid, "text": text, "model": model, "status": "running", "started_at": runs.now_iso(),
           "ended_at": None, "summary": "", "error": None, "cost_usd": None, "num_turns": None,
           "warnings": [], "denied": [], "changes": [], "files": {}, "state_changes": []}
    _save(rec)
    _CURRENT.update(id=cid, record=rec, cancel_requested=False, phase="export")
    _CURRENT["task"] = asyncio.create_task(_execute(rec, graph))
    return public(rec)


async def _execute(rec: dict, graph) -> None:
    key = log_key(rec["id"])
    logbus.log(key, f"command ({rec['model']}): {rec['text'][:200]}")
    before: dict[str, str] | None = None
    try:
        drafts = await command_drafts.export(graph, rec["warnings"]) if graph is not None else []
        before = snapshot()
        _pending_path(rec["id"]).write_text(json.dumps({"before": before}, ensure_ascii=False))
        _CURRENT["phase"] = "agent"
        result = await run_agent(_prompt(rec["text"], drafts), node="commander", system_prompt=load_prompt("commander"),
                                 run_id=key, cwd=workspace(), max_turns=MAX_TURNS, model=rec["model"],
                                 write_guard=_guard(rec, key))
        _CURRENT["phase"] = "finishing"  # quick from here on, and cancel no longer interrupts it
        rec.update(summary=result.text, cost_usd=result.cost_usd, num_turns=result.num_turns)
        after = snapshot()
        problem = validate(before, after) or command_drafts.check(drafts, before, after)
        if problem:
            raise CommandError(f"{problem}. Every edit was rolled back.")
        state_changes = await command_drafts.apply(graph, drafts, before, after) if drafts else []
        changed = sorted(p for p in before.keys() | after.keys()
                         if before.get(p) != after.get(p) and not command_drafts.is_draft(p))
        files = {p: {"before": before.get(p), "after": after.get(p)} for p in changed}
        changes = [render_change(p, f["before"], f["after"]) for p, f in files.items()]
        changes += [render_change(f"{config.RUNS_DIR.name}/{c['run_id']}/{c['field']}", command_drafts.as_text(c["before"]),
                                  command_drafts.as_text(c["after"]), in_progress=True) for c in state_changes]
        if any(p.startswith(config.RUNS_DIR.name + "/") for p in changed):
            runs.compile_manuscript()
        rec.update(status="done", files=files, state_changes=state_changes, changes=changes)
        logbus.log(key, f"command finished: {len(changes)} change(s)", kind="pause")
    except asyncio.CancelledError:
        if before is not None:
            rollback(before)
        rec.update(status="cancelled", error="Cancelled. Every edit was rolled back.")
        logbus.log(key, "command cancelled; edits rolled back", kind="warn")
        raise
    except Exception as e:
        if before is not None:
            rollback(before)
        if isinstance(e, CommandError):
            rec["error"] = str(e)
        else:
            rec["error"] = f"{type(e).__name__}: {e}" + (". Every edit was rolled back." if before is not None else "")
            traceback.print_exc()
        rec["status"] = "error"
        logbus.log(key, f"ERROR {rec['error']}", kind="error")
    finally:
        command_drafts.cleanup()
        rec["ended_at"] = runs.now_iso()
        _save(rec)
        _pending_path(rec["id"]).unlink(missing_ok=True)
        _prune()


def cancel(cid: str) -> None:
    """Cancel the running command. Only the first request cancels the task: a second asyncio
    cancel would land inside the SDK's shutdown and skip killing the CLI, which could keep writing."""
    if cid != running_id() or _CURRENT["cancel_requested"] or _CURRENT["phase"] == "finishing":
        return
    _CURRENT["cancel_requested"] = True
    logbus.log(log_key(cid), "cancelling…", kind="warn")
    _CURRENT["task"].cancel()


def shutdown() -> None:
    if is_running():
        _CURRENT["task"].cancel()


def recover() -> None:
    """At startup: roll back any command a restart interrupted, and forget the previous process's task."""
    _CURRENT.update(id=None, task=None, record=None, cancel_requested=False, phase=None)
    if not _dir().exists():
        command_drafts.cleanup()
        return
    for p in _dir().glob("*.pending.json"):
        try:
            rollback(json.loads(p.read_text())["before"])
        except (ValueError, KeyError):
            pass
        p.unlink(missing_ok=True)
    command_drafts.cleanup()
    for p in _record_files():
        try:
            rec = json.loads(p.read_text())
        except ValueError:
            continue
        if rec.get("status") == "running":
            rec.update(status="error", ended_at=runs.now_iso(),
                       error="Interrupted by a server restart. Every edit was rolled back.")
            _save(rec)


async def undo(cid: str, graph=None) -> dict:
    """Restore what a finished command changed. Refuses if anything was edited again since."""
    rec = load(cid)
    if rec["status"] != "done":
        raise ValueError(f"only a finished command can be undone (this one is {rec['status']})")
    conflicts = [p for p, f in rec["files"].items() if _read(p) != f["after"]]
    if rec.get("state_changes"):
        conflicts += await command_drafts.conflicts(graph, rec["state_changes"])
    if conflicts:
        raise UndoConflict(conflicts)
    for p, f in rec["files"].items():
        if f["before"] is None:
            _abs(p).unlink(missing_ok=True)
        else:
            _write(p, f["before"])
    if rec.get("state_changes"):
        await command_drafts.restore(graph, rec["state_changes"])
    if any(p.startswith(config.RUNS_DIR.name + "/") for p in rec["files"]):
        runs.compile_manuscript()
    rec.update(status="undone", undone_at=runs.now_iso())
    _save(rec)
    logbus.log(log_key(cid), "command undone")
    return public(rec)
