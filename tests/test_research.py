"""Merging and rendering structured research, and the research editor's selection."""

from backend import config
from backend.nodes.archivist import doc_entries
from backend.nodes.loremaster import doc_list
from backend.nodes.research_editor import apply_selection
from backend.nodes.researchers import merge_research, render_research


def _out(src_url, title="T"):
    return {
        "background": [{"heading": "Context", "body": "A fact [1]. Another [2].", "refs": [1, 2]}],
        "proposals": [{"title": title, "kind": "plot", "text": "She acts [1, 2].", "canon_fit": "Fits [2].",
                       "affects": ["Tiye"], "refs": [1, 2], "basis": "An analogue [2].",
                       "options": ["Opt A", "  ", "Opt B", "Opt C", "Opt D"]}],
        "sources": [{"n": 1, "title": "Shared", "url": "https://x.org/a/"},
                    {"n": 2, "title": "Own", "url": src_url}],
    }


def test_merge_numbers_sources_across_researchers():
    bg, props, sources = merge_research(["historian", "mythographer"],
                                        {"historian": _out("https://h.org"), "mythographer": _out("https://m.org")})
    assert [s["n"] for s in sources] == [1, 2, 3]
    assert sources[0]["researchers"] == ["historian", "mythographer"]
    # mythographer's local [2] is run-wide source 3
    assert bg[1]["body"] == "A fact [1]. Another [3]." and bg[1]["refs"] == [1, 3]
    assert props[1]["kind"] == "plot"
    assert [(pt["label"], pt["text"]) for pt in props[1]["parts"]] == [("plot", "She acts [1, 3]."),
                                                                      ("integration", "Fits [3].")]
    assert props[1]["parts"][0]["refs"] == [1, 3]
    assert props[1]["options"] == ["Opt A", "Opt B", "Opt C"]  # blanks dropped, capped at MAX_OPTIONS
    assert props[1]["chosen"] is None and props[1]["questions"] == []
    assert props[1]["basis"] == "An analogue [3]."
    assert props[1]["id"] == "mythographer-1" and props[1]["decision"] == "pending"


def test_merge_caps_proposals_per_researcher():
    out = _out("https://h.org")
    out["proposals"] = [{**out["proposals"][0], "title": f"P{i}"} for i in range(6)]
    _, props, _ = merge_research(["historian"], {"historian": out})
    assert [p["title"] for p in props] == [f"P{i}" for i in range(config.MAX_PROPOSALS_PER_RESEARCHER)]


def test_render_applies_decisions_and_drops_refs():
    bg, props, _ = merge_research(["historian"], {"historian": {**_out("https://h.org"), "proposals": [
        _out("")["proposals"][0], {**_out("")["proposals"][0], "title": "GONE"}]}})
    props[0].update(decision="accepted", note="change X")
    props[0]["parts"][0]["note"] = "part note"
    props[0]["chosen"] = 1
    props[1]["decision"] = "rejected"
    text = render_research(bg, props)
    assert "GONE" not in text and "1 proposal(s) were rejected" in text
    assert "ACCEPTED WITH CHANGES" in text and "change X" in text and "part note" in text
    # only the chosen option reaches later nodes; the basis never does
    assert "**How it plays out (chosen by the author)**: Opt B" in text
    assert "Opt A" not in text and "Opt C" not in text and "An analogue" not in text
    assert "[1]" not in text and "A fact. Another." in text


def test_render_status_lines():
    _, props, _ = merge_research(["historian"], {"historian": {**_out("https://h.org"), "proposals": [
        {**_out("")["proposals"][0], "title": t} for t in ("PLAIN", "MAYBE", "LEGACY")]}})
    props[0]["decision"] = "accepted"
    props[1]["decision"] = "maybe"
    props[2]["decision"] = "modified"  # old runs: still reads as accepted with changes
    text = render_research([], props)
    plain, maybe, legacy = text.split("### ")[1:]
    assert "Status: ACCEPTED by the author" in plain
    assert "Status: MAYBE" in maybe and "ACCEPTED" not in maybe
    assert "ACCEPTED WITH CHANGES" in legacy
    assert "rejected" not in text


def _p(pid, researcher):
    return {"id": pid, "researcher": researcher, "title": pid, "parts": []}


def test_editor_selection_keeps_order_merges_duplicates_and_cuts_the_rest():
    props = [_p("historian-1", "historian"), _p("historian-2", "historian"),
             _p("mythographer-1", "mythographer"), _p("psychologist-1", "psychologist")]
    kept, cut = apply_selection(props, [
        {"id": "mythographer-1", "duplicates": ["historian-2", "nope"], "reason": ""},
        {"id": "historian-2", "duplicates": [], "reason": ""},  # already merged into the first
        {"id": "ghost", "duplicates": [], "reason": ""},
        {"id": "historian-1", "duplicates": [], "reason": ""},
    ], limit=8)
    assert [p["id"] for p in kept] == ["mythographer-1", "historian-1"]
    assert kept[0]["also_from"] == ["historian"] and kept[1]["also_from"] == []
    assert [p["id"] for p in cut] == ["historian-2", "psychologist-1"]


def test_editor_selection_respects_the_limit():
    props = [_p(f"historian-{i}", "historian") for i in range(5)]
    kept, cut = apply_selection(props, [{"id": p["id"], "duplicates": [], "reason": ""} for p in props], limit=2)
    assert len(kept) == 2 and len(cut) == 3


def test_render_without_proposals_is_background_only():
    text = render_research([{"researcher": "psychologist", "heading": "", "body": "plain notes"}], [])
    assert "plain notes" in text and "## Proposals" not in text


DOC = """# Guild

## Summary
- not a hook

## Proposed open questions
- Did the beds ever **fail**?
- How many nodes exist?

## Hooks
- Tyre holds the autumn run,
  and the guild bends.
  - a sub-point
* Jon finds the tanks.
Trailing prose ends the list.
- not a hook either
"""


def test_doc_list_reads_one_section():
    assert doc_list(DOC, "Proposed open questions") == ["Did the beds ever fail?", "How many nodes exist?"]
    assert doc_list(DOC, "Hooks") == ["Tyre holds the autumn run, and the guild bends. a sub-point", "Jon finds the tanks."]
    assert doc_list(DOC, "Missing") == []


def test_doc_entries_are_ticked_rows_and_skip_known_questions():
    rows = doc_entries(DOC, "Purple guild", {"how many nodes exist?"})
    assert [(r["kind"], r["detail"]) for r in rows] == [
        ("new_question", "Did the beds ever fail?"),
        ("hook", "Tyre holds the autumn run, and the guild bends. a sub-point"),
        ("hook", "Jon finds the tanks."),
    ]
    assert all(r["accepted"] and r["entity"] == "Purple guild" for r in rows)


def test_versioned_prompts_follow_versions_json(tmp_path, monkeypatch):
    """prompts/versions.json picks the file a versioned prompt is read from, with no restart."""
    import json

    from backend import config
    from backend.nodes import common
    from backend.nodes.researchers import task_for

    # the shipped file: every listed prompt has the version it names
    for name, version in common.prompt_versions().items():
        assert (config.PROMPTS_DIR / name / f"{version}.md").is_file(), name
    assert task_for("historian", {}) == common.load_prompt("task_historian")
    assert common.load_prompt("research_format") in common.system_prompt("historian", research=True)

    monkeypatch.setattr(config, "PROMPTS_DIR", tmp_path)
    (tmp_path / "plain.md").write_text("PLAIN\n")
    (tmp_path / "role").mkdir()
    (tmp_path / "role" / "v1.md").write_text("ONE\n")
    (tmp_path / "role" / "v2.md").write_text("TWO\n")
    (tmp_path / "versions.json").write_text(json.dumps({"role": "v1"}))
    assert common.load_prompt("plain") == "PLAIN" and common.load_prompt("role") == "ONE"
    (tmp_path / "versions.json").write_text(json.dumps({"role": "v2"}))
    assert common.load_prompt("role") == "TWO"  # switched without a restart
    (tmp_path / "versions.json").write_text(json.dumps({"role": "v9"}))
    try:
        common.load_prompt("role")
    except FileNotFoundError as e:
        assert "versions.json" in str(e)
    else:
        raise AssertionError("a missing version must fail loudly")


def test_render_ignores_a_missing_or_stale_option_pick():
    _, props, _ = merge_research(["historian"], {"historian": _out("https://h.org")})
    props[0]["decision"] = "accepted"
    for chosen in (None, 7, -1, True, "1"):
        props[0]["chosen"] = chosen
        assert "How it plays out" not in render_research([], props)


def test_proposal_changes_show_what_canon_says_now():
    from backend.nodes.research_editor import render_candidates

    out = _out("https://h.org")
    out["proposals"][0]["changes"] = [{"ref": "[lore-a-1]", "becomes": "The drought began in Troy."},
                                      {"ref": "history.md: began in Greater Arabia", "becomes": ""},
                                      {"ref": " ", "becomes": "dropped: no ref"}]
    _, props, _ = merge_research(["historian"], {"historian": out}, {"lore-a-1": "Drought — where: Greater Arabia"})
    assert props[0]["changes"] == [
        {"ref": "[lore-a-1]", "was": "Drought — where: Greater Arabia", "becomes": "The drought began in Troy."},
        {"ref": "history.md: began in Greater Arabia", "was": "", "becomes": ""}]
    props[0]["decision"] = "accepted"
    md = render_research([], props)
    assert "**Changes to existing canon**" in md
    assert "- [lore-a-1] (now: Drought — where: Greater Arabia) -> The drought began in Troy." in md
    assert "- history.md: began in Greater Arabia -> removed" in md
    assert "(now: Drought — where: Greater Arabia)" in render_candidates(props)
    # older prompt versions return no changes at all
    _, props, _ = merge_research(["historian"], {"historian": _out("https://h.org")})
    assert props[0]["changes"] == [] and "Changes to existing canon" not in render_research([], props)


def test_archivist_checks_changes_against_canon():
    from backend import lore
    from backend.nodes.archivist import change_entries, prehistory_rows

    facts = [{"id": "a-1", "entity": "Drought", "change": "where", "detail": "Greater Arabia", "run_id": "a"}]
    questions = [{"id": "q-1", "question": "Where did it start?", "about": "Drought", "answer": ""}]
    row = {"entity": "Drought", "change": "where", "detail": "Troy", "characters": [], "confidence": "high"}
    out = change_entries([{**row, "kind": "revise", "ref_id": "[a-1 · ai]"},
                          {**row, "kind": "retire", "ref_id": "a-1"},  # a second change of a-1
                          {**row, "kind": "revise", "ref_id": "nope"},
                          {**row, "kind": "retire", "ref_id": "nope"},
                          {**row, "kind": "revise", "ref_id": "q-1", "detail": "Where in Troy did it start?"},
                          {**row, "kind": "lore", "ref_id": ""}], facts, questions, None)
    assert [(e["kind"], e["ref_id"]) for e in out] == [("revise", "a-1"), ("lore", ""), ("retire", "q-1"),
                                                       ("new_question", ""), ("lore", "")]
    assert out[0]["data"]["was"]["detail"] == "Greater Arabia"
    assert out[2]["data"]["was"]["question"] == "Where did it start?" and out[3]["detail"] == "Where in Troy did it start?"

    lore.write_prehistory("history", "The drought began in\nGreater Arabia.")
    rows = prehistory_rows([{"file": "lore/prehistory/history.md", "old": "began in Greater Arabia", "new": "began in Troy",
                             "reason": "brief"},
                            {"file": "history", "old": "Greater Arabia", "new": "", "reason": "already replaced"}])
    assert rows[0]["ref_id"] == "history" and rows[0]["data"]["old"] == "began in\nGreater Arabia" and rows[0]["accepted"]
    assert rows[1]["accepted"] is False and "not in the file" in rows[1]["data"]["problem"]
    assert rows[1]["change"] == "remove"
