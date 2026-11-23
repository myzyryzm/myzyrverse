"""The command bar: guard, snapshot/rollback, diffs, undo, locking, and run-state sync (FAKE_LLM)."""

import asyncio
import json
import time

import pytest
from fastapi.testclient import TestClient

from backend import app as app_module
from backend import commands, config
from backend.runner import AgentResult


@pytest.fixture
def client():
    with TestClient(app_module.app) as c:
        yield c


def _wait_run(client, run_id, timeout=15):
    deadline = time.time() + timeout
    while time.time() < deadline:
        s = client.get(f"/api/runs/{run_id}/state").json()
        if not s["running"]:
            assert not s["error"], s["error"]
            return s
        time.sleep(0.05)
    raise AssertionError("run did not pause in time")


def _wait_cmd(client, cid, timeout=15):
    deadline = time.time() + timeout
    while time.time() < deadline:
        c = client.get(f"/api/commands/{cid}").json()
        if c["status"] != "running":
            return c
        time.sleep(0.05)
    raise AssertionError("command did not finish in time")


def _run_cmd(client, text):
    r = client.post("/api/commands", json={"text": text})
    assert r.status_code == 200, r.text
    return _wait_cmd(client, r.json()["id"])


def _commit_lore_run(client, run_id, brief="Write Tiye's backstory"):
    """A lore run with no researchers goes straight to the loremaster, then outline and ledger gates."""
    assert client.post("/api/runs", json={"id": run_id, "type": "lore", "title": "Tiye", "brief": brief}).status_code == 200
    client.post(f"/api/runs/{run_id}/start")
    assert _wait_run(client, run_id)["next"] == ["human_gate_outline"]
    client.post(f"/api/runs/{run_id}/resume", json={"edits": {}})
    assert _wait_run(client, run_id)["next"] == ["human_gate_ledger"]
    client.post(f"/api/runs/{run_id}/resume", json={"edits": {}})
    assert _wait_run(client, run_id)["next"] == []


def _agent(edit=None, *, raise_after=None, hold=0.0):
    """A stand-in for run_agent: makes `edit()`, optionally waits, then returns or raises."""
    async def fake(prompt, **kw):
        if edit:
            edit()
        if hold:
            await asyncio.sleep(hold)
        if raise_after:
            raise raise_after
        return AgentResult(text="did it", cost_usd=0.01, num_turns=1)
    return fake


def _world():
    return config.PREHISTORY_DIR / "world.md"


# ---------------- guard and snapshot ----------------

def test_write_guard(tmp_project):
    lore, runs_dir = config.LORE_DIR, config.RUNS_DIR
    (runs_dir / "r1").mkdir(parents=True)
    (runs_dir / "r1" / "meta.json").write_text("{}")
    (runs_dir / "r1" / "metrics.json").write_text("[]")
    (tmp_project / "outside.md").write_text("x")
    (lore / "prehistory" / "link.md").symlink_to(tmp_project / "outside.md")
    (lore / "sources").mkdir()
    (lore / "sources" / "ref.md").write_text("Tiye")
    denied = commands.write_denied

    assert denied(str(_world())) is None
    assert denied(str(lore / "prehistory" / "new.md")) is None  # new lore files are fine
    assert denied(str(runs_dir / "r1" / "meta.json")) is None
    assert denied(str(runs_dir / "r1" / "new.md"))  # but not new run files
    assert denied(str(runs_dir / "r1" / "metrics.json"))
    assert denied(str(runs_dir / "top.md"))
    assert denied(str(lore / "sources" / "ref.md"))
    assert denied(str(lore / "prehistory" / "notes.txt"))
    assert denied(str(lore / ".hidden.md"))
    assert denied(str(tmp_project / "backend" / "app.md"))
    assert denied(str(lore / ".." / "data" / "x.json"))  # traversal
    assert denied(str(lore / "prehistory" / "link.md"))  # symlink out of the workspace
    assert denied("lore/prehistory/world.md")  # relative

    snap = commands.snapshot()
    assert "lore/prehistory/world.md" in snap and "runs/r1/meta.json" in snap
    assert not any(k.endswith(("metrics.json", "link.md", "ref.md")) for k in snap)


def test_word_level_diff():
    c = commands.render_change("x.md", "intro\nTiye plots against the king.\nend\n", "intro\nTiyi plots against the king.\nend\n")
    assert (c["kind"], c["added"], c["removed"]) == ("modified", 1, 1)
    lines = c["hunks"][0]["lines"]
    removed = next(line for line in lines if line["op"] == "-")
    added = next(line for line in lines if line["op"] == "+")
    assert removed["segs"][0] == ["Tiye", 1] and added["segs"][0] == ["Tiyi", 1]
    assert added["segs"][1] == [" plots against the king.", 0]


# ---------------- end to end ----------------

def test_rename_across_lore_and_a_committed_run_then_undo(client):
    _commit_lore_run(client, "lore-a")
    before = commands.snapshot()

    cmd = _run_cmd(client, "rename Tiye to Tiyi")
    assert cmd["status"] == "done", cmd
    assert cmd["can_undo"] and "Tiyi" in cmd["summary"]
    paths = {c["path"]: c for c in cmd["changes"]}
    assert {"lore/prehistory/world.md", "runs/lore-a/ledger.json", "runs/lore-a/meta.json"} <= set(paths)
    assert paths["runs/lore-a/proposed_ledger"]["in_progress"]  # the finished run's state, not just its files
    assert "Tiyi plots" in _world().read_text()
    present = client.get("/api/lore/present").json()["markdown"]
    assert "Tiyi" in present and "Tiye" not in present
    meta = client.get("/api/runs/lore-a").json()
    assert meta["status"] == "committed" and "Tiyi" in meta["characters_present"]
    s = client.get("/api/runs/lore-a/state").json()
    assert s["next"] == [] and "Tiyi" in s["values"]["characters_present"]
    assert all(e["entity"] != "Tiye" for e in s["values"]["proposed_ledger"])
    assert not list(config.RUNS_DIR.glob("*/_draft"))

    listed = client.get("/api/commands").json()
    assert listed["running"] is None and listed["commands"][0]["id"] == cmd["id"]
    assert "hunks" not in listed["commands"][0]["changes"][0]

    r = client.post(f"/api/commands/{cmd['id']}/undo")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "undone" and not r.json()["can_undo"]
    assert commands.snapshot() == before
    s = client.get("/api/runs/lore-a/state").json()
    assert "Tiye" in s["values"]["characters_present"] and s["next"] == []
    assert client.post(f"/api/commands/{cmd['id']}/undo").status_code == 400


def test_chapter_rename_recompiles_manuscript(client):
    client.post("/api/runs", json={"id": "ch01", "type": "chapter", "title": "Harem", "brief": "Tiye moves", "pov": "Tiye"})
    client.post("/api/runs/ch01/start")
    for gate in ("human_gate_outline", "human_gate_final", "human_gate_ledger"):
        assert _wait_run(client, "ch01")["next"] == [gate]
        client.post("/api/runs/ch01/resume", json={"edits": {}})
    _wait_run(client, "ch01")
    assert "Tiye" in client.get("/api/manuscript").json()["text"]

    assert _run_cmd(client, "rename Tiye to Tiyi")["status"] == "done"
    text = client.get("/api/manuscript").json()["text"]
    assert "Tiyi" in text and "Tiye" not in text
    assert client.get("/api/timeline").json()[0]["pov"] == "Tiyi"


def test_rename_leaves_longer_names_alone(client):
    _world().write_text("Pentawer and Pentawere argue.")
    assert _run_cmd(client, "rename Pentawer to Pentaweret")["status"] == "done"
    assert _world().read_text() == "Pentaweret and Pentawere argue."


def test_paused_run_state_is_renamed_and_resume_keeps_it(client):
    client.post("/api/runs", json={"id": "lore-p", "type": "lore", "title": "Tiye", "brief": "Tiye's youth",
                                   "researchers": ["psychologist"]})
    client.post("/api/runs/lore-p/start")
    assert _wait_run(client, "lore-p")["next"] == ["human_gate_research"]

    cmd = _run_cmd(client, "rename Tiye to Tiyi")
    assert cmd["status"] == "done", cmd
    s = client.get("/api/runs/lore-p/state").json()
    assert s["next"] == ["human_gate_research"]
    assert s["values"]["research_proposals"][0]["affects"] == ["Tiyi"]
    assert s["values"]["brief"] == "Tiyi's youth"
    assert not (config.RUNS_DIR / "lore-p" / "_draft").exists()

    assert client.post(f"/api/commands/{cmd['id']}/undo").status_code == 200
    s = client.get("/api/runs/lore-p/state").json()
    assert s["values"]["research_proposals"][0]["affects"] == ["Tiye"] and s["next"] == ["human_gate_research"]

    assert _run_cmd(client, "rename Tiye to Tiyi")["status"] == "done"
    proposals = client.get("/api/runs/lore-p/state").json()["values"]["research_proposals"]
    client.post("/api/runs/lore-p/resume", json={"edits": {"research_proposals": [{**p, "decision": "maybe"} for p in proposals]}})
    assert _wait_run(client, "lore-p")["next"] == ["human_gate_outline"]
    saved = (config.RUNS_DIR / "lore-p" / "proposals.json").read_text()
    assert "Tiyi" in saved and '"Tiye"' not in saved


# ---------------- rollback ----------------

def _break_meta():
    p = config.RUNS_DIR / "r1" / "meta.json"
    p.write_text(json.dumps({**json.loads(p.read_text()), "status": "committed"}))


@pytest.mark.parametrize("edit, message", [
    (lambda: (config.LORE_DIR / "events.json").write_text("{not json"), "no longer valid JSON"),
    (lambda: (config.LORE_DIR / "events.json").write_text('{"items": [{"title": "no id"}]}'), "no longer load"),
    (_break_meta, "can't change status"),
])
def test_bad_edits_roll_back(client, monkeypatch, edit, message):
    client.post("/api/runs", json={"id": "r1", "type": "lore"})
    before = commands.snapshot()

    def edit_both():
        _world().write_text("Tiyi plots.")
        edit()
    monkeypatch.setattr(commands, "run_agent", _agent(edit_both))
    cmd = _run_cmd(client, "anything")
    assert cmd["status"] == "error" and message in cmd["error"] and not cmd["can_undo"]
    assert commands.snapshot() == before


def test_agent_error_rolls_back(client, monkeypatch):
    before = commands.snapshot()
    monkeypatch.setattr(commands, "run_agent", _agent(lambda: _world().write_text("half done"),
                                                      raise_after=RuntimeError("max turns")))
    cmd = _run_cmd(client, "anything")
    assert cmd["status"] == "error" and "max turns" in cmd["error"]
    assert commands.snapshot() == before


def test_cancel_rolls_back_and_locks_writes_meanwhile(client, monkeypatch):
    client.post("/api/runs", json={"id": "r1", "type": "lore"})
    original = _world().read_text()
    monkeypatch.setattr(commands, "run_agent", _agent(lambda: _world().write_text("half done"), hold=30))
    cid = client.post("/api/commands", json={"text": "slow"}).json()["id"]
    deadline = time.time() + 5
    while _world().read_text() != "half done" and time.time() < deadline:
        time.sleep(0.02)

    assert client.get("/api/commands").json()["running"] == cid
    assert client.post("/api/commands", json={"text": "another"}).status_code == 409
    assert client.put("/api/lore/prehistory/world", json={"text": "mine"}).status_code == 409
    assert client.post("/api/runs/r1/start").status_code == 409
    assert client.get("/api/lore/prehistory").status_code == 200  # reads still work

    assert client.post(f"/api/commands/{cid}/cancel").status_code == 200
    cmd = _wait_cmd(client, cid)
    assert cmd["status"] == "cancelled"
    assert _world().read_text() == original
    assert client.put("/api/lore/prehistory/world", json={"text": "mine"}).status_code == 200


def test_undo_refuses_after_a_later_edit(client):
    cmd = _run_cmd(client, "rename Tiye to Tiyi")
    client.put("/api/lore/prehistory/world", json={"text": "Tiyi plots, and more."})
    r = client.post(f"/api/commands/{cmd['id']}/undo")
    assert r.status_code == 409 and "lore/prehistory/world.md" in r.json()["detail"]


def test_recover_rolls_back_an_interrupted_command(tmp_project):
    before = commands.snapshot()
    rec = {"id": "20261121-120000-abcd", "text": "x", "model": "m", "status": "running", "files": {},
           "state_changes": [], "changes": []}
    commands._save(rec)
    commands._pending_path(rec["id"]).write_text(json.dumps({"before": before}))
    _world().write_text("half done")
    (config.PREHISTORY_DIR / "added.md").write_text("new")

    commands.recover()
    assert commands.snapshot() == before
    assert commands.load(rec["id"])["status"] == "error"
    assert not commands._pending_path(rec["id"]).exists()


def test_rejects_empty_text_and_unknown_model(client):
    assert client.post("/api/commands", json={"text": "  "}).status_code == 400
    assert client.post("/api/commands", json={"text": "x", "model": "gpt"}).status_code == 400
    assert client.get("/api/commands/nope").status_code == 404
