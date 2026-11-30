"""Visual canon: entity registry, visual specs, inheritance, the design run (FAKE_LLM)."""

import json
import time

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from backend import app as app_module
from backend import commands, config, lore, runs, visual
from backend.graph import build_graph
from backend.nodes.common import render_canon
from backend.nodes.maestro import decide

KIT = {"id": "kit-sherden", "type": "kit", "name": "Sherden", "aliases": [], "parents": [], "marks": [], "of": ""}
MARK = {"id": "mark-rylit-eyes", "type": "mark", "name": "Rylit eyes", "aliases": [], "parents": [], "marks": [], "of": ""}
ARCH = {"id": "arch-sherden-mercenary", "type": "archetype", "name": "Sherden mercenary", "aliases": ["Sherden guard"],
        "parents": ["kit-sherden"], "marks": ["mark-rylit-eyes"], "of": ""}


_CLOCK = iter(range(10, 60))


def _commit_design(run_id, entity, spec, change="create", at=None):
    """A committed design run written by hand, like test_lore's _commit; commits apply in call order."""
    runs.create_run(run_id=run_id, run_type="design", title=run_id, brief="b",
                    extra={"entity_id": entity["id"], "entity_draft": entity, "image_stages": []})
    rows = visual.ledger_rows(entity, spec, None if change == "create" else entity)
    ledger = [{**{k: v for k, v in r.items() if k != "accepted"}, "id": f"{run_id}-{i}"} for i, r in enumerate(rows, 1)]
    runs.write_ledger(run_id, ledger)
    runs.update_meta(run_id, status="committed", committed_at=at or f"2026-01-01T00:00:{next(_CLOCK)}+00:00")


# ---------------- visual.py ----------------

def test_clean_spec_types_fields_and_drops_bad_values():
    s = visual.clean_spec({"summary": "  s ", "height_cm": "180", "palette": [{"name": "red", "hex": "red", "where": ""},
                                                                                {"name": "", "hex": "", "where": ""}],
                           "motifs": ["", "spiral"], "unknown": 1})
    assert s["summary"] == "s" and s["height_cm"] == 180
    assert s["palette"] == [{"name": "red", "hex": "", "where": ""}]
    assert s["motifs"] == ["spiral"] and "unknown" not in s
    assert visual.clean_spec(None)["materials"] == []


def test_spec_hash_ignores_the_summary_but_not_the_look():
    a = {"summary": "one", "silhouette": "tall"}
    assert visual.spec_hash(a) == visual.spec_hash({**a, "summary": "reworded"})
    assert visual.spec_hash(a) != visual.spec_hash({**a, "silhouette": "short"})


def test_resolve_merges_parents_root_first_and_inherits_marks():
    known = {e["id"]: e for e in (KIT, MARK, ARCH)}
    specs = {
        "kit-sherden": {"summary": "kit summary", "palette": [{"name": "bronze", "hex": "#b08d57", "where": "arms"},
                                                              {"name": "linen", "hex": "", "where": "kilt"}],
                        "avoid": ["iron"]},
        "mark-rylit-eyes": {"summary": "violet irises"},
        "arch-sherden-mercenary": {"summary": "arch summary", "silhouette": "horned helmet",
                                   "palette": [{"name": "Bronze", "hex": "#a07040", "where": "helmet"}],
                                   "avoid": ["Iron", "stirrups"]},
    }
    r = visual.resolve("arch-sherden-mercenary", known, specs)
    assert r["summary"] == "arch summary" and r["silhouette"] == "horned helmet"
    assert [p["name"] for p in r["palette"]] == ["Bronze", "linen"]  # child replaces by name, case-insensitive
    assert r["palette"][0]["hex"] == "#a07040"
    assert r["avoid"] == ["iron", "stirrups"]
    assert r["marks"] == ["Rylit eyes: violet irises"]
    # a parent's summary never leaks into a child without its own
    assert visual.resolve("arch-x", {**known, "arch-x": {**ARCH, "id": "arch-x"}}, specs)["summary"] == ""


def test_check_entity_rules():
    known = {e["id"]: e for e in (KIT, MARK)}
    assert visual.check_entity(visual.clean_entity(ARCH), known, new=True) is None
    assert "unknown parent" in visual.check_entity({**ARCH, "parents": ["kit-nope"]}, known, new=True)
    assert "not a known mark" in visual.check_entity({**ARCH, "marks": ["kit-sherden"]}, known, new=True)
    assert "already exists" in visual.check_entity(KIT, known, new=True)
    assert "starts with arch-" in visual.check_entity({**ARCH, "id": "kit-wrong"}, known, new=True)
    assert "parents are kits" in visual.check_entity({**ARCH, "parents": ["mark-rylit-eyes"], "marks": []}, known, new=True)
    assert "only items" in visual.check_entity({**ARCH, "of": "kit-sherden"}, known, new=True)
    cyc = {**known, "arch-a": {"id": "arch-a", "type": "archetype", "name": "A", "parents": ["arch-b"], "marks": []},
           "arch-b": {"id": "arch-b", "type": "archetype", "name": "B", "parents": [], "marks": []}}
    assert "descends from" in visual.check_entity({**cyc["arch-b"], "parents": ["arch-a"]}, cyc, new=False)


# ---------------- lore fold ----------------

def test_entities_fold_from_ledgers_and_revert_drops_them():
    _commit_design("design-kit", KIT, {"summary": "kit look", "palette": [{"name": "linen", "hex": "", "where": "kilt"}]})
    _commit_design("design-mark", MARK, {"summary": "violet irises"})
    _commit_design("design-arch", ARCH, {"summary": "arch look", "silhouette": "horns"})
    ents = lore.entity_index()
    assert list(ents) == ["kit-sherden", "mark-rylit-eyes", "arch-sherden-mercenary"]
    arch = ents["arch-sherden-mercenary"]
    assert arch["source_run"] == "design-arch" and arch["spec"]["summary"] == "arch look"
    assert arch["resolved"]["palette"][0]["name"] == "linen" and arch["resolved"]["marks"] == ["Rylit eyes: violet irises"]

    canon = render_canon(lore.build_canon("x"))
    assert "## Visual canon" in canon and "**Sherden mercenary** (archetype of Sherden)" in canon
    assert "arch look" in canon and "Marks: Rylit eyes: violet irises." in canon

    warnings = lore.revert_run("design-kit")
    assert any("design-arch builds on" in w and "kit-sherden" in w for w in warnings)
    ents = lore.entity_index()
    assert "kit-sherden" not in ents
    assert ents["arch-sherden-mercenary"]["resolved"]["palette"] == []  # its parent's palette went with it
    lore.restore_run("design-kit")
    assert lore.entity_index()["arch-sherden-mercenary"]["resolved"]["palette"]


def test_a_later_spec_wins_and_reverting_it_falls_back():
    _commit_design("d1", KIT, {"summary": "first"}, at="2026-01-01T00:00:00+00:00")
    _commit_design("d2", KIT, {"summary": "second"}, change="update", at="2026-01-02T00:00:00+00:00")
    assert lore.entity_index()["kit-sherden"]["spec"]["summary"] == "second"
    assert [r["kind"] for r in runs.read_ledger("d2")] == ["visual_spec"]  # unchanged entity: spec row only
    lore.revert_run("d2")
    assert lore.entity_index()["kit-sherden"]["spec"]["summary"] == "first"


def test_entity_overrides_rename_and_hide():
    _commit_design("d1", KIT, {"summary": "kit"})
    config.LORE_DIR.mkdir(parents=True, exist_ok=True)
    (config.LORE_DIR / "entities.json").write_text(json.dumps(
        {"items": [MARK], "overrides": {"kit-sherden": {"name": "Shardana", "id": "kit-hijack"}}}))
    ents = lore.entity_index()
    assert ents["kit-sherden"]["name"] == "Shardana" and ents["mark-rylit-eyes"]["created_by"] == "user"
    (config.LORE_DIR / "entities.json").write_text(json.dumps({"items": [], "overrides": {"kit-sherden": {"deleted": True}}}))
    assert lore.entity_index() == {}


def test_commands_cannot_change_entity_ids():
    _commit_design("d1", KIT, {"summary": "kit"})
    before = commands.snapshot()
    rel = "runs/d1/ledger.json"
    after = {**before, rel: before[rel].replace("kit-sherden", "kit-shardana")}
    assert "can't change entity ids" in commands.validate(before, after)
    renamed = {**before, rel: before[rel].replace('"Sherden"', '"Shardana"')}
    assert commands.validate(before, renamed) is None


# ---------------- graph ----------------

def _design_state(run_id, entity, researchers=()):
    runs.create_run(run_id=run_id, run_type="design", title=entity["name"], brief="a horned helmet",
                    researchers=list(researchers), extra={"entity_id": entity["id"], "entity_draft": entity})
    return {"run_id": run_id, "run_type": "design", "title": entity["name"], "brief": "a horned helmet",
            "researchers": list(researchers), "canon": lore.build_canon(run_id), "revision_count": 0,
            "entity_id": entity["id"], "entity_draft": entity, "image_stages": [], "visual_spec": {}}


@pytest.mark.asyncio
async def test_design_run_routes_through_outline_and_ledger_gates_and_commits():
    g = build_graph(MemorySaver())
    cfg = {"configurable": {"thread_id": "design-kit"}}
    await g.ainvoke(_design_state("design-kit", KIT), cfg)
    st = await g.aget_state(cfg)
    assert st.next == ("human_gate_outline",)
    spec = st.values["visual_spec"]
    assert spec["summary"].startswith("Placeholder look for Sherden") and spec["palette"]
    await g.aupdate_state(cfg, {"visual_spec": {**spec, "summary": "MY KIT", "palette": [{"name": "madder red",
                                                                                            "hex": "#9b2d20", "where": ""}]}})
    await g.ainvoke(None, cfg)
    st = await g.aget_state(cfg)
    assert st.next == ("human_gate_ledger",)
    rows = st.values["proposed_ledger"]
    assert [r["kind"] for r in rows] == ["entity", "visual_spec"]
    assert rows[1]["data"]["summary"] == "MY KIT" and rows[1]["data"]["spec_hash"]
    assert st.values["characters_present"] == []
    await g.ainvoke(None, cfg)
    assert runs.read_meta("design-kit")["status"] == "committed"
    assert json.loads(runs.read_artifact("design-kit", "spec"))["summary"] == "MY KIT"
    assert lore.entity_index()["kit-sherden"]["spec"]["palette"][0]["name"] == "madder red"


@pytest.mark.asyncio
async def test_designer_sees_inherited_spec_and_research_is_steered():
    _commit_design("d-kit", KIT, {"summary": "kit", "materials": [{"name": "KIT BRONZE", "where": "arms"}]})
    _commit_design("d-mark", MARK, {"summary": "violet irises"})
    g = build_graph(MemorySaver())
    cfg = {"configurable": {"thread_id": "d-arch"}}
    await g.ainvoke(_design_state("d-arch", ARCH, researchers=["antiquarian"]), cfg)
    st = await g.aget_state(cfg)
    assert st.next == ("human_gate_research",)
    from backend.nodes.researchers import task_for
    assert "visual record of Sherden mercenary" in task_for("antiquarian", st.values)
    await g.ainvoke(None, cfg)
    st = await g.aget_state(cfg)
    assert st.next == ("human_gate_outline",)
    seen = st.values["visual_spec"]["summary"]  # the fake echoes the first line of each prompt section
    assert "Entity to design" in seen and "Inherited from its parents" in seen and "KIT BRONZE" in seen


def test_maestro_refuses_unknown_run_types():
    with pytest.raises(ValueError):
        decide({"run_type": "nonsense", "research_complete": True, "review_status": "RESEARCH_APPROVED"})


# ---------------- HTTP ----------------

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


def _design(client, run_id, entity=None, entity_id="", **kw):
    body = {"id": run_id, "type": "design", "brief": "make it period-accurate", "researchers": [],
            **({"entity": entity} if entity else {}), "entity_id": entity_id, **kw}
    return client.post("/api/runs", json=body)


def _finish(client, run_id, spec_patch=None):
    client.post(f"/api/runs/{run_id}/start")
    s = _wait(client, run_id)
    assert s["next"] == ["human_gate_outline"], s["next"]
    edits = {"visual_spec": {**s["values"]["visual_spec"], **spec_patch}} if spec_patch else {}
    assert client.post(f"/api/runs/{run_id}/resume", json={"edits": edits}).status_code == 200
    s = _wait(client, run_id)
    assert s["next"] == ["human_gate_ledger"]
    assert client.post(f"/api/runs/{run_id}/resume", json={"edits": {}}).status_code == 200
    return _wait(client, run_id)


def test_design_flow_over_http(client):
    new_kit = {"type": "kit", "name": "Sherden"}
    assert "needs an entity" in _design(client, "design-x").text
    assert "text canon only" in _design(client, "design-x", new_kit, image_stages=["sketch"]).text
    assert "unknown image stages" in _design(client, "design-x", {"type": "archetype", "name": "A"},
                                             image_stages=["turnaround"]).text
    assert "unknown parent" in _design(client, "design-x", {**ARCH, "id": ""}).text

    r = _design(client, "design-kit", new_kit)
    assert r.status_code == 200, r.text
    meta = r.json()
    assert meta["entity_id"] == "kit-sherden" and meta["title"] == "Sherden" and meta["entity_draft"]["type"] == "kit"
    assert "already designing" in _design(client, "design-kit-2", new_kit).text
    assert client.get("/api/runs/design-kit/state").json()["next_nodes"] == ["designer"]

    s = _finish(client, "design-kit", {"summary": "KIT LOOK"})
    assert s["values"]["review_status"] == "COMMITTED"
    ents = client.get("/api/lore/entities").json()
    assert [e["id"] for e in ents] == ["kit-sherden"] and ents[0]["spec"]["summary"] == "KIT LOOK"
    assert "already exists" in _design(client, "design-kit-2", new_kit).text

    # an archetype on that kit; its entity can be edited at the outline gate, but not its id or type
    r = _design(client, "design-arch", {"type": "archetype", "name": "Sherden mercenary", "parents": ["kit-sherden"]})
    assert r.status_code == 200, r.text
    client.post("/api/runs/design-arch/start")
    s = _wait(client, "design-arch")
    draft = s["values"]["entity_draft"]
    bad = client.post("/api/runs/design-arch/resume", json={"edits": {"entity_draft": {**draft, "type": "item"}}})
    assert bad.status_code == 400 and "can't change" in bad.text
    bad = client.post("/api/runs/design-arch/resume", json={"edits": {"entity_draft": {**draft, "parents": ["kit-nope"]}}})
    assert bad.status_code == 400 and "unknown parent" in bad.text
    client.post("/api/runs/design-arch/regenerate", json={"notes": "MORE BRONZE"})
    s = _wait(client, "design-arch")
    assert "MORE BRONZE" in s["values"]["visual_spec"]["summary"]
    client.post("/api/runs/design-arch/resume",
                json={"edits": {"entity_draft": {**draft, "aliases": ["Shardana guard"]}}})
    s = _wait(client, "design-arch")
    assert s["next"] == ["human_gate_ledger"]
    ledger = s["values"]["proposed_ledger"]
    assert ledger[0]["data"]["aliases"] == ["Shardana guard"]
    ledger[0]["accepted"] = False  # drop the new entity but keep its spec: refused
    bad = client.post("/api/runs/design-arch/resume", json={"edits": {"proposed_ledger": ledger}})
    assert bad.status_code == 400 and "keep the entity row" in bad.text
    client.post("/api/runs/design-arch/resume", json={"edits": {}})
    _wait(client, "design-arch")
    arch = {e["id"]: e for e in client.get("/api/lore/entities").json()}["arch-sherden-mercenary"]
    assert arch["aliases"] == ["Shardana guard"] and arch["resolved"]["palette"]

    # revising an existing entity: its current spec reaches the designer, and only a spec row is proposed
    r = _design(client, "design-kit-v2", entity_id="kit-sherden")
    assert r.status_code == 200, r.text
    client.post("/api/runs/design-kit-v2/start")
    s = _wait(client, "design-kit-v2")
    assert "Current spec" in s["values"]["visual_spec"]["summary"]
    client.post("/api/runs/design-kit-v2/resume", json={"edits": {}})
    s = _wait(client, "design-kit-v2")
    assert [e["kind"] for e in s["values"]["proposed_ledger"]] == ["visual_spec"]
    # regenerate at a design run's ledger gate goes back to the spec, kept as approved, without an LLM call
    approved = s["values"]["visual_spec"]
    client.post("/api/runs/design-kit-v2/regenerate", json={"notes": ""})
    s = _wait(client, "design-kit-v2")
    assert s["next"] == ["human_gate_outline"] and s["values"]["visual_spec"] == approved

    r = client.post("/api/runs/design-kit/revert").json()
    assert any("design-arch builds on" in w for w in r["warnings"])
    assert [e["id"] for e in client.get("/api/lore/entities").json()] == ["arch-sherden-mercenary"]

    metrics = client.get("/api/metrics").json()
    docs = {d["doc"]: d for d in metrics["totals"]["docs"]}
    assert docs["visual_spec"]["runs"] >= 2
