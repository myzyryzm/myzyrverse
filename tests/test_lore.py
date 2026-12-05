"""Ledger folding, revert/restore, open questions, events, timeline, character lanes."""

import pytest

from backend import lore, runs
from backend.nodes.common import render_canon


def _commit(run_id, entries, run_type="chapter", pov="Tiye", chars=None, target_event_id=""):
    runs.create_run(run_id=run_id, run_type=run_type, title=run_id, brief="b", pov=pov,
                    target_event_id=target_event_id)
    ledger = [{**e, "id": f"{run_id}-{i}", "source": e.get("source", "ai")} for i, e in enumerate(entries, 1)]
    runs.write_ledger(run_id, ledger)
    if run_type == "chapter":
        runs.write_artifact(run_id, "prose", f"prose of {run_id}")
    runs.update_meta(run_id, status="committed", committed_at=runs.now_iso() + run_id,
                     characters_present=chars or [pov])


def test_present_folds_in_commit_order_and_revert_removes():
    _commit("ch01", [{"kind": "lore", "entity": "Tiye", "change": "status", "detail": "plotting"}])
    _commit("ch02", [{"kind": "lore", "entity": "Tiye", "change": "status", "detail": "queen mother"}])
    md = lore.materialize_present()
    assert md.index("plotting") < md.index("queen mother")

    warnings = lore.revert_run("ch01")
    assert any("ch02" in w for w in warnings)
    assert "plotting" not in lore.materialize_present()
    runs.compile_manuscript()
    assert "prose of ch01" not in open(runs.config.MANUSCRIPT_FILE).read()

    lore.restore_run("ch01")
    assert "plotting" in lore.materialize_present()


def test_questions_answered_by_run_and_reverted():
    q = lore.create_question("How did Tiye marry into the harem?", about="Tiye")
    _commit("r1", [{"kind": "answer", "ref_id": q["id"], "detail": "A treaty bride"},
                   {"kind": "new_question", "entity": "Sherden", "detail": "Who pays them?"}], run_type="research")
    qs = {x["id"]: x for x in lore.open_questions()}
    assert qs[q["id"]]["status"] == "answered" and qs[q["id"]]["answered_by_run"] == "r1"
    assert any(x["question"] == "Who pays them?" for x in qs.values())

    lore.revert_run("r1")
    qs = {x["id"]: x for x in lore.open_questions()}
    assert qs[q["id"]]["status"] == "open"
    assert not any(x["question"] == "Who pays them?" for x in qs.values())


def test_manual_override_beats_ledger():
    q = lore.create_question("Q?")
    lore.update_question(q["id"], {"answer": "author's answer"})
    _commit("r1", [{"kind": "answer", "ref_id": q["id"], "detail": "ai answer"}], run_type="research")
    assert lore.open_questions()[0]["answer"] == "author's answer"


def test_sub_events_from_arc_and_event_progress():
    ev = lore.create_event("War with Hatti")
    _commit("arc1", [{"kind": "sub_event", "entity": "Envoy murdered", "change": "1", "detail": "..."}],
            run_type="plan_arc", target_event_id=ev["id"])
    _commit("ch01", [{"kind": "event_update", "ref_id": ev["id"], "change": "in_progress", "detail": "troops gather"}])
    evs = {e["id"]: e for e in lore.events()}
    subs = [e for e in evs.values() if e.get("parent_id") == ev["id"]]
    assert subs and subs[0]["title"] == "Envoy murdered"
    assert evs[ev["id"]]["status"] == "in_progress"


def test_manual_present_entry_on_run_and_general():
    _commit("ch01", [])
    lore.add_manual_entry({"entity": "Pentawere", "change": "wounded", "detail": "lost an eye"}, run_id="ch01")
    lore.add_manual_entry({"entity": "World", "detail": "Nile flood failed"})
    md = lore.materialize_present()
    assert "lost an eye" in md and "[ch01-u1 · user]" in md and "Nile flood failed" in md
    lore.revert_run("ch01")
    md = lore.materialize_present()
    assert "lost an eye" not in md and "Nile flood failed" in md


def test_delete_and_edit_run_fact_via_overrides():
    _commit("r1", [{"kind": "lore", "entity": "Griffin", "change": "symbol", "detail": "emblem of royalty"},
                   {"kind": "lore", "entity": "Griffin", "change": "habitat", "detail": "nests in cliffs, hunts goats"},
                   {"kind": "new_question", "entity": "Griffin", "detail": "Where do they winter?"},
                   {"kind": "hook", "entity": "Griffin", "detail": "a griffin egg is stolen"}], run_type="research")
    ledger_before = runs.read_ledger("r1")

    lore.delete_present_entry("r1-1")
    lore.update_present_entry("r1-2", {"detail": "nests in cliffs"})

    md = lore.materialize_present()
    assert "emblem of royalty" not in md
    assert "nests in cliffs" in md and "hunts goats" not in md
    edited = {e["id"]: e for e in lore.present_entries()}
    assert set(edited) == {"r1-2"} and edited["r1-2"]["edited"] is True
    # The ledger itself is untouched and other kinds still fold in.
    assert runs.read_ledger("r1") == ledger_before
    assert any(q["question"] == "Where do they winter?" for q in lore.open_questions())
    assert any(h["text"] == "a griffin egg is stolen" for h in lore.hooks())

    # Overrides survive revert + restore.
    lore.revert_run("r1")
    lore.restore_run("r1")
    md = lore.materialize_present()
    assert "emblem of royalty" not in md and "hunts goats" not in md and "nests in cliffs" in md


def test_edit_and_delete_manual_present_note():
    note = lore.add_manual_entry({"entity": "World", "detail": "Nile flood failed"})
    lore.update_present_entry(note["id"], {"detail": "Nile flood was low", "entity": "Egypt"})
    [e] = lore.present_entries()
    assert e["detail"] == "Nile flood was low" and e["entity"] == "Egypt"
    lore.delete_present_entry(note["id"])
    assert lore.present_entries() == []


def test_present_edit_rejects_bad_input():
    _commit("r1", [{"kind": "lore", "entity": "X", "detail": "y"}], run_type="research")
    with pytest.raises(ValueError):
        lore.update_present_entry("r1-1", {"detail": "   "})
    with pytest.raises(ValueError):
        lore.update_present_entry("r1-1", {"kind": "hook"})
    with pytest.raises(ValueError):
        lore.update_present_entry("nope", {"detail": "z"})
    with pytest.raises(ValueError):
        lore.delete_present_entry("nope")


def test_timeline():
    _commit("ch01", [], pov="Tiye", chars=["Tiye", "Pentawere"])
    _commit("ch02", [], pov="Ramesses", chars=["Ramesses"])
    t = runs.timeline()
    assert [x["pov"] for x in t] == ["Tiye", "Ramesses"]
    assert t[0]["characters_present"] == ["Tiye", "Pentawere"]


def test_events_default_category_world():
    ev = lore.create_event("Elam attacks Babylon")
    assert ev["category"] == "world"
    store = lore._load_store(runs.config.EVENTS_FILE)
    del store["items"][0]["category"]  # an item written before categories existed
    lore._save_store(runs.config.EVENTS_FILE, store)
    assert lore.events()[0]["category"] == "world"
    assert lore.create_event("Someone dies for Aegon", category="personal")["category"] == "personal"


def test_story_order_levels():
    order = lore.story_order({"Jon": ["a", "b", "c"], "Aegon": ["x", "b", "y"]})
    assert order == {"levels": [["a", "x"], ["b"], ["c", "y"]], "cycle": None}


def test_story_order_cycle_does_not_raise():
    order = lore.story_order({"Jon": ["a", "b"], "Aegon": ["b", "a"], "Tiye": ["z"]})
    assert order["levels"] == [["z"]]
    assert order["cycle"] == ["a", "b"]


def test_set_lane_syncs_characters():
    e1 = lore.create_event("Jon arrives at Knossos", category="personal")
    e2 = lore.create_event("Minotaur trial", characters=["Jon", "Ariadne"], category="personal")
    w = lore.create_event("Elam attacks Babylon")

    view = lore.set_lane("Jon", [e1["id"]])
    evs = {e["id"]: e for e in lore.events()}
    assert "Jon" in evs[e1["id"]]["characters"]
    assert evs[e2["id"]]["characters"] == ["Jon", "Ariadne"]  # never placed, so left alone
    assert view["lanes"]["Jon"] == [e1["id"]] and view["unplaced"]["Jon"] == [e2["id"]]

    lore.set_lane("Jon", [e1["id"], e2["id"]])
    view = lore.set_lane("Jon", [e1["id"]])  # taking it off the placed lane removes Jon
    evs = {e["id"]: e for e in lore.events()}
    assert evs[e2["id"]]["characters"] == ["Ariadne"]
    assert view["unplaced"]["Jon"] == []

    lore.set_lane("World", [w["id"]])
    evs = {e["id"]: e for e in lore.events()}
    assert evs[w["id"]]["characters"] == []

    with pytest.raises(ValueError):
        lore.set_lane("Jon", ["ev-nope"])
    with pytest.raises(ValueError):
        lore.set_lane("../x", [])


def test_unplaced_events_listed_but_not_ordered():
    e1 = lore.create_event("A", characters=["Jon"], category="personal")
    lore.set_lane("Jon", [e1["id"]])
    e2 = lore.create_event("B", characters=["Jon"], category="personal")
    e3 = lore.create_event("C", characters=["Jon"], category="personal")
    w1, w2 = lore.create_event("W1"), lore.create_event("W2")
    placed, unplaced = lore.effective_lanes()
    assert placed["Jon"] == [e1["id"]] and unplaced["Jon"] == [e2["id"], e3["id"]]
    assert placed["World"] == [] and unplaced["World"] == [w1["id"], w2["id"]]
    # unplaced events impose no order on each other
    assert lore.timelines_view()["story_order"]["levels"] == [[e1["id"]]]
    _commit("ch01", [], pov="Aegon")
    assert {"Jon", "Aegon"} <= set(lore.characters())
    lore.set_lane("Helen", [])  # an empty lane still names a character
    assert "Helen" in lore.characters()


def test_shared_event_in_story_order():
    shared = lore.create_event("The harem conspiracy", characters=["Jon", "Aegon"])
    i = lore.create_event("I", characters=["Jon"], category="personal")
    ii = lore.create_event("II", characters=["Aegon"], category="personal")
    iii = lore.create_event("III", characters=["Aegon"], category="personal")
    lore.set_lane("Jon", [i["id"], shared["id"]])
    lore.set_lane("Aegon", [ii["id"], iii["id"], shared["id"]])
    lore.set_lane("World", [shared["id"]])
    levels = lore.timelines_view()["story_order"]["levels"]
    where = {eid: n for n, lvl in enumerate(levels) for eid in lvl}
    assert where[shared["id"]] > max(where[i["id"]], where[ii["id"]], where[iii["id"]])
    assert where[i["id"]] == where[ii["id"]]  # unordered relative to each other


def test_ledger_sub_event_lands_on_lane_and_reverts():
    ev = lore.create_event("War with Hatti")
    _commit("arc1", [{"kind": "sub_event", "entity": "Envoy murdered", "change": "1", "detail": "...",
                      "characters": ["Jon"]}], run_type="plan_arc", target_event_id=ev["id"])
    sub = next(e for e in lore.events() if e.get("parent_id") == ev["id"])
    assert sub["category"] == "personal"
    mine = lore.create_event("Jon earlier", characters=["Jon"], category="personal")
    lore.set_lane("Jon", [mine["id"], sub["id"]])
    lore.revert_run("arc1")
    assert lore.effective_lanes()[0]["Jon"] == [mine["id"]]
    assert sub["id"] in lore._load_timelines()["lanes"]["Jon"]  # stored order kept
    lore.restore_run("arc1")
    assert lore.effective_lanes()[0]["Jon"] == [mine["id"], sub["id"]]


def test_deleting_event_drops_it_from_lanes():
    e = lore.create_event("A", characters=["Jon"])
    lore.set_lane("Jon", [e["id"]])
    lore.delete_event(e["id"])
    assert lore._load_timelines()["lanes"]["Jon"] == []


def test_render_canon_includes_timelines():
    a = lore.create_event("Jon arrives at Knossos", characters=["Jon"], category="personal")
    lore.set_lane("Jon", [a["id"]])
    md = render_canon(lore.build_canon("x"))
    assert "## Story order" in md and "## Character timelines" in md
    assert f"- Jon: [{a['id']}] Jon arrives at Knossos" in md
    assert "(chapter" not in md and "(arc, personal, planned)" in md


# ---------- lore runs that change existing canon ----------

def _facts():
    return [(e["id"], e["detail"]) for e in lore.present_entries()]


def test_revise_replaces_in_place_and_retire_removes():
    _commit("a", [{"kind": "lore", "entity": "Drought", "change": "where", "detail": "Greater Arabia"},
                  {"kind": "lore", "entity": "Drought", "change": "cause", "detail": "the gods"},
                  {"kind": "lore", "entity": "Arabia", "change": "status", "detail": "a desert"}])
    _commit("b", [{"kind": "revise", "ref_id": "a-1", "entity": "Drought", "change": "where", "detail": "Troy"},
                  {"kind": "retire", "ref_id": "a-3", "detail": "the brief removes Greater Arabia"}], run_type="lore")
    assert _facts() == [("b-1", "Troy"), ("a-2", "the gods")]  # the revised fact keeps its slot
    assert next(e for e in lore.present_entries() if e["id"] == "b-1")["replaces"] == "a-1"
    md = lore.materialize_present()
    assert "[b-1 · ai] where: Troy" in md and "Greater Arabia" not in md and "a desert" not in md

    # a later run can revise the revision
    _commit("c", [{"kind": "revise", "ref_id": "b-1", "entity": "Drought", "change": "where", "detail": "Ilion"}],
            run_type="lore")
    assert _facts()[0] == ("c-1", "Ilion")

    warnings = lore.revert_run("b")
    assert any("c revised b-1" in w for w in warnings)
    assert _facts() == [("a-1", "Greater Arabia"), ("a-2", "the gods"), ("a-3", "a desert"), ("c-1", "Ilion")]


def test_revise_drops_old_override_and_takes_new_one():
    _commit("a", [{"kind": "lore", "entity": "Drought", "detail": "Greater Arabia"}])
    lore.update_present_entry("a-1", {"detail": "Greater Arabia, hand-edited"})
    _commit("b", [{"kind": "revise", "ref_id": "a-1", "entity": "Drought", "detail": "Troy"}], run_type="lore")
    assert _facts() == [("b-1", "Troy")]  # the old id's edit no longer masks the run's new text
    lore.update_present_entry("b-1", {"detail": "Troy, hand-edited"})
    assert _facts() == [("b-1", "Troy, hand-edited")]


def test_revise_a_manual_note_and_retire_a_question():
    note = lore.add_manual_entry({"entity": "World", "detail": "Nile flood failed"})
    q = lore.create_question("Where did the drought begin?")
    _commit("b", [{"kind": "revise", "ref_id": note["id"], "entity": "World", "detail": "Nile flood held"},
                  {"kind": "retire", "ref_id": q["id"], "detail": "settled by the brief"}], run_type="lore")
    assert _facts() == [("b-1", "Nile flood held")]
    assert q["id"] not in {x["id"] for x in lore.open_questions()}
    lore.revert_run("b")
    assert _facts() == [(note["id"], "Nile flood failed")]
    assert q["id"] in {x["id"] for x in lore.open_questions()}


def test_change_of_a_missing_fact():
    _commit("b", [{"kind": "revise", "ref_id": "gone-1", "entity": "X", "detail": "new"},
                  {"kind": "retire", "ref_id": "gone-2", "detail": "why"}], run_type="lore")
    assert _facts() == [("b-1", "new")]


def test_find_passage():
    text = "The drought began in Greater Arabia.\n- Greater  Arabia was\n  a desert.\n"
    assert text[slice(*lore.find_passage(text, "began in Greater Arabia"))] == "began in Greater Arabia"
    assert text[slice(*lore.find_passage(text, "Greater Arabia was a desert."))] == "Greater  Arabia was\n  a desert."
    for old, why in (("Greater Arabia", "appears 2 times"), ("Troy", "not in the file"), ("  ", "no passage")):
        with pytest.raises(ValueError, match=why):
            lore.find_passage(text, old)


def _edit(file, old, new):
    return {"kind": "prehistory_edit", "ref_id": file, "detail": "brief", "data": {"old": old, "new": new}}


def _commit_edits(run_id, rows):
    """What commit does: write the prehistory edits, then the ledger."""
    runs.create_run(run_id=run_id, run_type="lore", title=run_id, brief="b")
    lore.apply_prehistory_edits(run_id, rows)
    runs.write_ledger(run_id, [{**r, "id": f"{run_id}-{i}"} for i, r in enumerate(rows, 1)])
    runs.update_meta(run_id, status="committed", committed_at=runs.now_iso() + run_id)


def test_prehistory_edits_apply_revert_restore():
    lore.write_prehistory("history", "# History\n\n- The drought began in Greater Arabia.\n- Arabia was green.\n\nEnd.\n")
    rows = [_edit("history", "began in Greater Arabia", "began in Troy"), _edit("history", "- Arabia was green.", "")]
    assert lore.check_prehistory_edits(rows) == []
    _commit_edits("move", rows)
    assert lore.read_prehistory("history") == "# History\n\n- The drought began in Troy.\n\nEnd.\n"
    assert lore.apply_prehistory_edits("move", rows) is None  # a retried commit changes nothing
    assert lore.read_prehistory("history") == "# History\n\n- The drought began in Troy.\n\nEnd.\n"

    assert lore.revert_run("move") == []  # untouched since: the file goes back whole
    assert lore.read_prehistory("history").startswith("# History\n\n- The drought began in Greater Arabia.\n- Arabia")
    assert lore.restore_run("move") == []
    assert "began in Troy" in lore.read_prehistory("history") and "Arabia was green" not in lore.read_prehistory("history")

    # edited by hand since: passages go back one by one, and a removed one is reported
    lore.write_prehistory("history", lore.read_prehistory("history") + "\nA new note.\n")
    warnings = lore.revert_run("move")
    text = lore.read_prehistory("history")
    assert "began in Greater Arabia" in text and "A new note." in text
    assert len(warnings) == 1 and "Arabia was green" in warnings[0]


def test_prehistory_edit_problems():
    lore.write_prehistory("history", "Greater Arabia. Greater Arabia.")
    problems = lore.check_prehistory_edits([_edit("history", "Greater Arabia", "Troy"), _edit("nope", "x", "y"),
                                            _edit("../evil", "x", "y")])
    assert len(problems) == 3 and "appears 2 times" in problems[0] and "nope.md does not exist" in problems[1]
    with pytest.raises(ValueError):
        lore.apply_prehistory_edits("r", [_edit("history", "Greater Arabia", "Troy")])
    assert lore.read_prehistory("history") == "Greater Arabia. Greater Arabia."
