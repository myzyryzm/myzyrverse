"""End-to-end through the HTTP API with FAKE_LLM."""

import time

import pytest
from fastapi.testclient import TestClient

from backend import app as app_module


@pytest.fixture
def client():
    with TestClient(app_module.app) as c:
        yield c


def _wait(client, run_id, timeout=15):
    deadline = time.time() + timeout
    while time.time() < deadline:
        s = client.get(f"/api/runs/{run_id}/state").json()
        if not s["running"]:
            assert not s["error"], s["error"]
            return s
        time.sleep(0.1)
    raise AssertionError("run did not pause in time")


def _decide_all(state, decision="maybe"):
    """The research gate only resumes once every proposal has a decision."""
    return [{**p, "decision": decision if p["decision"] == "pending" else p["decision"]}
            for p in state["values"]["research_proposals"]]


def test_chapter_flow_with_regenerate_and_revert(client):
    r = client.post("/api/runs", json={"id": "ch01", "type": "chapter", "title": "The Harem", "brief": "Tiye moves",
                                       "pov": "Tiye", "researchers": ["historian"]})
    assert r.status_code == 200, r.text
    client.post("/api/runs/ch01/start")
    s = _wait(client, "ch01")
    assert s["next"] == ["human_gate_research"]

    proposals = s["values"]["research_proposals"]
    assert len(proposals) == 2 and s["values"]["research_sources"]
    proposals[0].update(decision="accepted", note="MAKE IT THE SHERDEN CAPTAIN")
    proposals[0]["chosen"] = 1
    proposals[1]["decision"] = "pending"
    r = client.post("/api/runs/ch01/resume", json={"edits": {"research_proposals": proposals}})
    assert r.status_code == 400 and "1 proposal(s) still need a decision" in r.text
    proposals[1]["decision"] = "rejected"
    client.post("/api/runs/ch01/resume", json={"edits": {"research_proposals": proposals}})
    s = _wait(client, "ch01")
    assert s["next"] == ["human_gate_outline"]
    notes = s["values"]["research_notes"]
    assert "MAKE IT THE SHERDEN CAPTAIN" in notes and "placeholder option two" in notes
    assert "placeholder option one" not in notes and "placeholder analogue" not in notes
    assert "historian proposal B" not in notes and "ACCEPTED WITH CHANGES" in notes

    client.post("/api/runs/ch01/regenerate", json={"notes": "make beat 3 a betrayal"})
    s = _wait(client, "ch01")
    assert s["next"] == ["human_gate_outline"]
    assert "make beat 3 a betrayal" in s["values"]["chapter_outline"]

    client.post("/api/runs/ch01/resume", json={"edits": {}})
    s = _wait(client, "ch01")
    assert s["next"] == ["human_gate_final"]

    client.post("/api/runs/ch01/regenerate", json={"notes": "more dread"})
    s = _wait(client, "ch01")
    assert s["next"] == ["human_gate_final"]
    assert "more dread" in s["values"]["draft_prose"] and len(s["values"]["draft_history"]) == 1

    client.post("/api/runs/ch01/resume", json={"edits": {}})
    s = _wait(client, "ch01")
    assert s["next"] == ["human_gate_ledger"]
    ledger = s["values"]["proposed_ledger"]
    ledger[0]["accepted"] = False
    ledger.append({"kind": "lore", "entity": "Tiye", "change": "secret", "detail": "poisoned the wine",
                   "ref_id": "", "confidence": "high", "source": "user", "accepted": True})
    client.post("/api/runs/ch01/resume", json={"edits": {"proposed_ledger": ledger}})
    s = _wait(client, "ch01")
    assert s["next"] == [] and s["values"]["review_status"] == "COMMITTED"

    present = client.get("/api/lore/present").json()["markdown"]
    assert "poisoned the wine" in present and "Placeholder lore change" not in present
    assert client.get("/api/timeline").json()[0]["pov"] == "Tiye"
    assert "harem corridor" in client.get("/api/manuscript").json()["text"]

    client.post("/api/runs/ch01/revert")
    assert "poisoned the wine" not in client.get("/api/lore/present").json()["markdown"]
    assert client.get("/api/manuscript").json()["text"].strip() == ""


def test_rejects_bad_edits_and_ids(client):
    assert client.post("/api/runs", json={"id": "Bad Id", "type": "chapter"}).status_code == 400
    client.post("/api/runs", json={"id": "r1", "type": "research", "researchers": ["antiquarian"]})
    client.post("/api/runs/r1/start")
    _wait(client, "r1")
    assert client.post("/api/runs/r1/resume", json={"edits": {"canon": {}}}).status_code == 400


def test_lore_flow_with_regenerate_and_adopt(client):
    r = client.post("/api/runs", json={"id": "lore-tiye", "type": "lore", "title": "Tiye backstory",
                                       "brief": "Write Tiye's backstory", "researchers": ["psychologist"]})
    assert r.status_code == 200, r.text
    client.post("/api/runs/lore-tiye/start")
    s = _wait(client, "lore-tiye")
    assert s["next"] == ["human_gate_research"]
    assert client.post("/api/runs/lore-tiye/adopt", json={"file": "characters"}).status_code == 400  # too early

    assert client.post("/api/runs/lore-tiye/resume", json={"edits": {}}).status_code == 400  # undecided
    client.post("/api/runs/lore-tiye/resume", json={"edits": {"research_proposals": _decide_all(s)}})
    s = _wait(client, "lore-tiye")
    assert s["next"] == ["human_gate_outline"]
    assert "MAYBE: an idea the author is keeping open" in s["values"]["research_notes"]
    assert s["values"]["lore_doc"].startswith("# Placeholder lore document")

    client.post("/api/runs/lore-tiye/regenerate", json={"notes": "more about her mother"})
    s = _wait(client, "lore-tiye")
    assert s["next"] == ["human_gate_outline"]
    assert "more about her mother" in s["values"]["lore_doc"]

    edited = ("# Tiye\n\nBorn in Thebes. EDITED.\n\n## Proposed open questions\n- Who was her mother?\n\n"
              "## Hooks\n- Placeholder hook one.\n- Placeholder hook two,\n  wrapped.\n")
    client.post("/api/runs/lore-tiye/resume", json={"edits": {"lore_doc": edited}})
    s = _wait(client, "lore-tiye")
    assert s["next"] == ["human_gate_ledger"]

    assert client.post("/api/runs/lore-tiye/adopt", json={"file": "../evil"}).status_code == 400
    r = client.post("/api/runs/lore-tiye/adopt", json={"file": "world"})
    assert r.status_code == 200, r.text
    assert r.json()["adopted_to"] == "world"
    world = client.get("/api/lore/prehistory").json()["world"]
    assert world.startswith("Egypt, 1160 BCE. Tiye plots.") and "Born in Thebes. EDITED." in world

    ledger = s["values"]["proposed_ledger"]
    hooks = [e for e in ledger if e["kind"] == "hook"]
    questions = [e for e in ledger if e["kind"] == "new_question"]
    assert [h["detail"] for h in hooks] == ["Placeholder hook one.", "Placeholder hook two, wrapped."]
    assert [q["detail"] for q in questions if q["entity"] == "Tiye backstory"] == ["Who was her mother?"]
    assert all(e["accepted"] for e in hooks + questions)
    hooks[1]["accepted"] = False  # the author drops one hook at the ledger gate
    next(q for q in questions if q["detail"] == "Who was her mother?")["answer"] = "A Nubian priestess."  # and answers one
    client.post("/api/runs/lore-tiye/resume", json={"edits": {"proposed_ledger": ledger}})
    s = _wait(client, "lore-tiye")
    assert s["values"]["review_status"] == "COMMITTED"
    assert [h["text"] for h in client.get("/api/lore/hooks").json()] == ["Placeholder hook one."]
    mother = [q for q in client.get("/api/lore/open-questions").json() if q["question"] == "Who was her mother?"]
    assert [(q["status"], q["answer"], q["answered_by_run"]) for q in mother] == [
        ("answered", "A Nubian priestess.", "lore-tiye")]
    assert client.post("/api/runs/lore-tiye/adopt", json={"file": "characters"}).status_code == 200
    assert "Born in Thebes" in client.get("/api/lore/prehistory").json()["characters"]


def test_hooks_api(client):
    h = client.post("/api/lore/hooks", json={"text": "Jon finds the tanks", "about": "Jon"}).json()
    assert h["created_by"] == "user"
    assert client.post("/api/lore/hooks", json={"text": "  "}).status_code == 400
    assert [x["text"] for x in client.get("/api/lore/hooks").json()] == ["Jon finds the tanks"]
    client.delete(f"/api/lore/hooks/{h['id']}")
    assert client.get("/api/lore/hooks").json() == []


def test_present_edit_delete_api(client):
    a = client.post("/api/lore/present/entries", json={"entity": "Griffin", "detail": "royal emblem"}).json()
    b = client.post("/api/lore/present/entries", json={"entity": "Griffin", "detail": "nests in cliffs"}).json()
    assert client.delete(f"/api/lore/present/entries/{a['id']}").json() == {"ok": True}
    assert client.patch(f"/api/lore/present/entries/{b['id']}", json={"detail": "nests high"}).status_code == 200
    p = client.get("/api/lore/present").json()
    assert [e["detail"] for e in p["entries"]] == ["nests high"]
    assert "royal emblem" not in p["markdown"]
    assert client.patch(f"/api/lore/present/entries/{b['id']}", json={"detail": " "}).status_code == 400
    assert client.delete("/api/lore/present/entries/nope").status_code == 400


def test_adopt_rejects_non_lore_runs(client):
    client.post("/api/runs", json={"id": "r2", "type": "research", "researchers": []})
    assert client.post("/api/runs/r2/adopt", json={"file": "world"}).status_code == 400


def test_timelines_api(client):
    w = client.post("/api/lore/events", json={"title": "Elam attacks Babylon"}).json()
    p = client.post("/api/lore/events", json={"title": "The embassy", "category": "personal", "scope": "chapter"}).json()
    assert w["category"] == "world" and p["category"] == "personal"

    r = client.put("/api/lore/timelines/Ramesses%20III", json={"ids": [p["id"], w["id"]]})
    assert r.status_code == 200, r.text
    view = client.get("/api/lore/timelines").json()
    assert view["lanes"]["Ramesses III"] == [p["id"], w["id"]]
    assert "Ramesses III" in view["characters"]
    evs = {e["id"]: e for e in client.get("/api/lore/events").json()}
    assert evs[p["id"]]["characters"] == ["Ramesses III"]

    assert client.put("/api/lore/timelines/Jon", json={"ids": ["ev-nope"]}).status_code == 400
    assert client.put("/api/lore/timelines/bad%2Aname", json={"ids": []}).status_code == 400


def test_author_research_notes_reach_every_later_node(client):
    client.post("/api/runs", json={"id": "ch01", "type": "chapter", "title": "T", "brief": "b",
                                   "pov": "Tiye", "researchers": ["historian"]})
    client.post("/api/runs/ch01/start")
    s = _wait(client, "ch01")
    client.post("/api/runs/ch01/resume", json={"edits": {"author_research_notes": "TIYE IS LEFT-HANDED",
                                                         "research_proposals": _decide_all(s)}})
    s = _wait(client, "ch01")
    assert s["next"] == ["human_gate_outline"]
    assert "Author's notes on the research" in s["values"]["chapter_outline"]
    assert "TIYE IS LEFT-HANDED" in s["values"]["chapter_outline"]
    notes = app_module.runs.run_dir("ch01") / "notes.md"
    assert notes.read_text() == "TIYE IS LEFT-HANDED"

    client.post("/api/runs/ch01/resume", json={"edits": {"author_research_notes": "TIYE SWITCHED HANDS"}})
    s = _wait(client, "ch01")
    assert s["next"] == ["human_gate_final"]
    assert "TIYE SWITCHED HANDS" in s["values"]["draft_prose"]
    assert notes.read_text() == "TIYE SWITCHED HANDS"

    client.post("/api/runs/ch01/resume", json={"edits": {}})
    s = _wait(client, "ch01")
    assert all("characters" in e for e in s["values"]["proposed_ledger"])
    client.post("/api/runs/ch01/resume", json={"edits": {}})
    s = _wait(client, "ch01")
    assert s["values"]["review_status"] == "COMMITTED"
    assert notes.read_text() == "TIYE SWITCHED HANDS"


def test_regenerate_research_clears_proposals(client):
    client.post("/api/runs", json={"id": "r9", "type": "research", "researchers": ["historian"]})
    client.post("/api/runs/r9/start")
    s = _wait(client, "r9")
    s["values"]["research_proposals"][0]["decision"] = "rejected"
    client.post("/api/runs/r9/regenerate", json={"notes": "dig deeper"})
    s = _wait(client, "r9")
    assert s["next"] == ["human_gate_research"]
    assert {p["decision"] for p in s["values"]["research_proposals"]} == {"pending"}
    assert s["values"]["research_proposals_cut"] == []


def test_research_regenerate_notes_accumulate_and_reach_every_later_node(client, monkeypatch):
    from backend import fakes, metrics

    prompts = []
    real = fakes.fake_result

    def spy(node, prompt, *args, **kwargs):
        prompts.append((node, prompt))
        return real(node, prompt, *args, **kwargs)

    monkeypatch.setattr(fakes, "fake_result", spy)
    client.post("/api/runs", json={"id": "lore-famine", "type": "lore", "brief": "THE WAR IS SHORT",
                                   "researchers": ["historian", "psychologist"]})
    client.post("/api/runs/lore-famine/start")
    _wait(client, "lore-famine")
    historian = next(p for n, p in prompts if n == "historian")
    assert "<brief>\nTHE WAR IS SHORT\n</brief>" in historian and historian.startswith("<canon>\n# Canon")

    for note in ("TALK ABOUT THE WAR", "NOT FOUNDED BY ARMS SELLERS", "TALK ABOUT THE WAR"):
        client.post("/api/runs/lore-famine/regenerate", json={"notes": note})
        s = _wait(client, "lore-famine")
    assert s["next"] == ["human_gate_research"]
    assert s["values"]["author_research_notes"] == "TALK ABOUT THE WAR\n\nNOT FOUNDED BY ARMS SELLERS"
    assert s["values"]["author_notes"] == ""
    editor = [p for n, p in prompts if n == "research_editor"][-1]
    assert "TALK ABOUT THE WAR" in editor and "NOT FOUNDED BY ARMS SELLERS" in editor
    regen = [e for e in metrics.load("lore-famine")["events"] if e["kind"] == "regenerate"]
    assert [e["notes"] for e in regen] == ["TALK ABOUT THE WAR", "NOT FOUNDED BY ARMS SELLERS", "TALK ABOUT THE WAR"]

    client.post("/api/runs/lore-famine/resume", json={"edits": {"research_proposals": _decide_all(s)}})
    s = _wait(client, "lore-famine")
    assert s["next"] == ["human_gate_outline"]
    assert "NOT FOUNDED BY ARMS SELLERS" in [p for n, p in prompts if n == "loremaster"][-1]
    assert (app_module.runs.run_dir("lore-famine") / "notes.md").read_text().startswith("TALK ABOUT THE WAR")


def test_state_checkpoint_changes_only_when_the_state_does(client):
    """The UI saves unsent gate edits against this id and drops them once it no longer matches."""
    client.post("/api/runs", json={"id": "cp1", "type": "research", "researchers": ["historian"]})
    assert client.get("/api/runs/cp1/state").json()["checkpoint"] is None
    client.post("/api/runs/cp1/start")
    first = _wait(client, "cp1")["checkpoint"]
    assert first and client.get("/api/runs/cp1/state").json()["checkpoint"] == first
    client.post("/api/runs/cp1/regenerate", json={"notes": ""})
    s = _wait(client, "cp1")
    assert s["next"] == ["human_gate_research"] and s["checkpoint"] not in (None, first)


def test_editor_runs_when_there_are_many_proposals(client):
    client.post("/api/runs", json={"id": "r10", "type": "research", "researchers": ["historian", "psychologist"]})
    client.post("/api/runs/r10/start")
    s = _wait(client, "r10")
    assert s["next"] == ["human_gate_research"]
    assert [u["node"] for u in s["usage"]].count("research_editor") == 1
    assert len(s["values"]["research_proposals"]) == 4  # the fake editor keeps everything


# ---------------- per-run models ----------------

SONNET, HAIKU = "claude-sonnet-5-5", "claude-haiku-5-5"


def _calls(run_id):
    from backend import metrics
    return [e for e in metrics.load(run_id)["events"] if e["kind"] == "llm_call"]


def test_models_are_validated_and_saved(client):
    ok = client.post("/api/runs", json={"id": "lore-v", "type": "lore", "models": {"loremaster": SONNET}})
    assert ok.status_code == 200 and ok.json()["models"] == {"loremaster": SONNET}
    r = client.post("/api/runs", json={"id": "lore-x", "type": "lore", "models": {"loremaster": "gpt-4"}})
    assert r.status_code == 400 and "unknown models" in r.text
    r = client.post("/api/runs", json={"id": "lore-y", "type": "lore", "models": {"poet": SONNET}})
    assert r.status_code == 400 and "unknown nodes" in r.text
    cfg = client.get("/api/config").json()
    assert {m["id"] for m in cfg["available_models"]} >= {SONNET, HAIKU}


def test_chosen_models_reach_the_agents(client):
    client.post("/api/runs", json={"id": "lore-mm", "type": "lore", "researchers": ["historian", "psychologist"],
                                   "models": {"historian": SONNET, "research_editor": HAIKU}})
    client.post("/api/runs/lore-mm/start")
    s = _wait(client, "lore-mm")
    assert s["next"] == ["human_gate_research"] and s["next_nodes"] == ["loremaster"]
    by_node = {e["node"]: e["model"] for e in _calls("lore-mm")}
    assert by_node["historian"] == SONNET and by_node["research_editor"] == HAIKU
    assert by_node["psychologist"] == app_module.config.NODE_SETTINGS["psychologist"]["model"]
    assert {u["node"]: u["model"] for u in s["usage"]}["historian"] == SONNET

    bad = client.post("/api/runs/lore-mm/resume", json={"edits": {"research_proposals": _decide_all(s)},
                                                        "models": {"loremaster": "nope"}})
    assert bad.status_code == 400
    client.post("/api/runs/lore-mm/resume", json={"edits": {"research_proposals": _decide_all(s)},
                                                  "models": {"loremaster": HAIKU}})
    s = _wait(client, "lore-mm")
    assert _calls("lore-mm")[-1] == {**_calls("lore-mm")[-1], "node": "loremaster", "model": HAIKU}
    assert s["values"]["models"] == {"historian": SONNET, "research_editor": HAIKU, "loremaster": HAIKU}
    assert client.get("/api/runs/lore-mm").json()["models"]["loremaster"] == HAIKU


def test_start_without_researchers_takes_models(client):
    client.post("/api/runs", json={"id": "lore-nr", "type": "lore", "researchers": []})
    assert client.get("/api/runs/lore-nr/state").json()["next_nodes"] == ["loremaster"]
    client.post("/api/runs/lore-nr/start", json={"models": {"loremaster": SONNET}})
    _wait(client, "lore-nr")
    assert _calls("lore-nr")[0]["node"] == "loremaster" and _calls("lore-nr")[0]["model"] == SONNET


@pytest.mark.parametrize("run_type", ["chapter", "research", "plan_arc", "lore", "design", "style"])
def test_next_nodes_match_what_runs(client, run_type):
    """At every gate, next_nodes names exactly the LLM nodes that run before the next pause."""
    body = {"id": f"nn-{run_type}".replace("_", "-"), "type": run_type, "researchers": ["psychologist"]}
    if run_type == "plan_arc":
        body["target_event_id"] = client.post("/api/lore/events", json={"title": "The coup"}).json()["id"]
    if run_type == "design":
        body["entity"] = {"type": "kit", "name": "Sherden"}
    if run_type == "style":
        body["entity"] = {"name": "Baroque"}
    rid = body["id"]
    client.post("/api/runs", json=body)
    assert client.get(f"/api/runs/{rid}/state").json()["next_nodes"] == []  # researchers chosen at create
    client.post(f"/api/runs/{rid}/start")
    s = _wait(client, rid)
    gates = 0
    while s["next"]:
        expected, before = s["next_nodes"], len(_calls(rid))
        edits = {"research_proposals": _decide_all(s, "accepted")} if s["next"] == ["human_gate_research"] else {}
        if s["next"] == ["human_gate_image"]:
            edits = {"image_selection": [c["id"] for c in s["values"]["image_candidates"] if c["status"] == "ok"][:1]}
        client.post(f"/api/runs/{rid}/resume", json={"edits": edits})
        s = _wait(client, rid)
        assert {e["node"] for e in _calls(rid)[before:]} == set(expected), (run_type, gates)
        gates += 1
    assert s["values"]["review_status"] == "COMMITTED" and gates >= 2


def test_a_run_records_the_prompt_versions_each_node_used(client):
    """meta.prompt_versions and each llm_call event name the versioned prompts (prompts/versions.json) used."""
    import json

    from backend import runs
    from backend.nodes.common import prompt_versions

    versions = prompt_versions()
    client.post("/api/runs", json={"id": "pv1", "type": "research", "researchers": ["historian", "psychologist"]})
    client.post("/api/runs/pv1/start")
    _wait(client, "pv1")
    used = client.get("/api/runs/pv1").json()["prompt_versions"]
    # the historian: its role prompt, the shared research format and its task line; nothing unversioned
    assert used["historian"] == {n: versions[n] for n in ("historian", "research_format", "task_historian")}
    # the psychologist's own prompt is not versioned; the research format it shares is
    assert used["psychologist"] == {"research_format": versions["research_format"]}
    events = json.loads((runs.run_dir("pv1") / "metrics.json").read_text())
    events = events["events"] if isinstance(events, dict) else events
    calls = {e["node"]: e for e in events if e.get("kind") == "llm_call"}
    assert calls["historian"]["prompts"] == used["historian"]


def test_lore_run_that_overwrites_canon(client):
    from backend import runs

    runs.create_run(run_id="seed", run_type="lore", title="seed", brief="b")
    runs.write_ledger("seed", [{"id": "seed-1", "kind": "lore", "entity": "Drought", "change": "where",
                                "detail": "Greater Arabia", "source": "ai"},
                               {"id": "seed-2", "kind": "lore", "entity": "Drought", "change": "road",
                                "detail": "the Arabian caravans", "source": "ai"}])
    runs.update_meta("seed", status="committed", committed_at=runs.now_iso())

    client.post("/api/runs", json={"id": "lore-troy", "type": "lore", "title": "Troy",
                                   "brief": "overwrite: the drought is in Troy", "researchers": ["psychologist"]})
    client.post("/api/runs/lore-troy/start")
    s = _wait(client, "lore-troy")
    change = s["values"]["research_proposals"][0]["changes"][0]
    assert change["ref"] == "seed-1" and change["was"] == "Drought — where: Greater Arabia"
    client.post("/api/runs/lore-troy/resume", json={"edits": {"research_proposals": _decide_all(s, "accepted")}})
    s = _wait(client, "lore-troy")
    assert "Changes to existing canon" in s["values"]["research_notes"]
    client.post("/api/runs/lore-troy/resume", json={"edits": {}})
    s = _wait(client, "lore-troy")
    assert s["next"] == ["human_gate_ledger"]

    ledger = s["values"]["proposed_ledger"]
    by_kind = {e["kind"]: e for e in ledger}
    assert by_kind["revise"]["ref_id"] == "seed-1" and by_kind["revise"]["data"]["was"]["detail"] == "Greater Arabia"
    assert by_kind["retire"]["ref_id"] == "seed-2"
    edit = by_kind["prehistory_edit"]
    assert edit["ref_id"] == "world" and edit["data"]["old"] == "Egypt, 1160 BCE. Tiye plots." and edit["accepted"]

    edit["data"]["old"] = "a passage that is not there"
    r = client.post("/api/runs/lore-troy/resume", json={"edits": {"proposed_ledger": ledger}})
    assert r.status_code == 400 and "not in the file" in r.text
    edit["data"]["old"] = "Tiye plots."
    edit["data"]["new"] = "Tiye plots at Troy."
    client.post("/api/runs/lore-troy/resume", json={"edits": {"proposed_ledger": ledger}})
    s = _wait(client, "lore-troy")
    assert s["values"]["review_status"] == "COMMITTED"

    assert client.get("/api/lore/prehistory").json()["world"] == "Egypt, 1160 BCE. Tiye plots at Troy."
    present = client.get("/api/lore/present").json()
    facts = {e["detail"]: e for e in present["entries"]}
    assert "Greater Arabia" not in facts and "the Arabian caravans" not in facts
    assert facts["Placeholder overwritten fact"]["replaces"] == "seed-1"

    assert client.post("/api/runs/lore-troy/revert").json()["warnings"] == []
    assert client.get("/api/lore/prehistory").json()["world"] == "Egypt, 1160 BCE. Tiye plots."
    assert {"Greater Arabia", "the Arabian caravans"} <= {e["detail"] for e in client.get("/api/lore/present").json()["entries"]}
    assert client.post("/api/runs/lore-troy/restore").json() == {"ok": True, "warnings": []}
    assert client.get("/api/lore/prehistory").json()["world"] == "Egypt, 1160 BCE. Tiye plots at Troy."


def test_lore_run_stays_in_bounds_without_an_order(client):
    """Without "overwrite" in the brief the fakes change nothing that exists, as the real prompts ask."""
    client.post("/api/runs", json={"id": "lore-plain", "type": "lore", "brief": "Tiye's youth", "researchers": []})
    client.post("/api/runs/lore-plain/start")
    s = _wait(client, "lore-plain")
    client.post("/api/runs/lore-plain/resume", json={"edits": {}})
    s = _wait(client, "lore-plain")
    assert not [e for e in s["values"]["proposed_ledger"] if e["kind"] in ("revise", "retire", "prehistory_edit")]
