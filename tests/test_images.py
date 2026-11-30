"""Image foundations and the style run (FAKE_LLM: the fake provider makes free placeholder JPEGs)."""

import asyncio
import io
import json
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend import app as app_module
from backend import assets, commands, config, imagegen, lore, metrics, runs, visual
from backend.nodes import image_gen as image_gen_node
from backend.nodes.common import render_canon

# ---------------- provider ----------------


def test_fake_provider_makes_a_jpeg_priced_like_the_tier():
    res = asyncio.run(imagegen.FakeProvider().generate(
        imagegen.ImageRequest(prompt="a scene", tier="premium", size="1K", aspect="4:3", label="r-i001")))
    im = Image.open(io.BytesIO(res.data))
    assert im.format == "JPEG" and im.size == (768, 576)
    assert res.cost_usd == pytest.approx(0.134, abs=0.001) and res.model == config.IMAGE_TIERS["premium"]
    blocked = asyncio.run(imagegen.FakeProvider().generate(imagegen.ImageRequest(prompt="x [fake:block]", tier="mid")))
    assert blocked.data is None and blocked.blocked_reason
    with pytest.raises(imagegen.ProviderError):
        asyncio.run(imagegen.FakeProvider().generate(imagegen.ImageRequest(prompt="x [fake:error]", tier="mid")))


def test_cost_from_usage_matches_the_price_page():
    # Phase 0's mid-tier edit: 1169 input tokens (1120 of them an image), 1120 image tokens out, 646 other out, 297 thought.
    usage = {"total_input_tokens": 1169, "total_output_tokens": 1766, "total_thought_tokens": 297,
             "output_tokens_by_modality": [{"modality": "image", "tokens": 1120}]}
    expected = (1169 * 1.50 + 1120 * 30.0 + (646 + 297) * 7.50) / 1e6
    assert imagegen.cost_from_usage("gemini-nano-banana-2.1", usage) == pytest.approx(expected)
    assert imagegen.estimate_cost("premium") >= 0.134


def test_tests_never_reach_gemini():
    assert isinstance(imagegen.provider(), imagegen.FakeProvider)
    with pytest.raises(imagegen.ProviderError):
        imagegen.GeminiProvider("")


def test_cap_reason(monkeypatch):
    monkeypatch.setattr(config, "MAX_IMAGES_PER_RUN", 3)
    monkeypatch.setattr(config, "MAX_IMAGE_SPEND_PER_RUN_USD", 1.0)
    monkeypatch.setattr(config, "MAX_IMAGE_SPEND_PER_DAY_USD", 2.0)
    assert imagegen.cap_reason(2, 0, 0, 0.1) is None
    assert "MAX_IMAGES_PER_RUN" in imagegen.cap_reason(3, 0, 0, 0.1)
    assert "MAX_IMAGE_SPEND_PER_RUN_USD" in imagegen.cap_reason(0, 0.95, 0, 0.1)
    assert "MAX_IMAGE_SPEND_PER_DAY_USD" in imagegen.cap_reason(0, 0, 1.95, 0.1)


# ---------------- assets ----------------

def _jpeg(color=(200, 10, 10)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), color).save(buf, "JPEG")
    return buf.getvalue()


def test_asset_store_save_record_preview_promote():
    runs.create_run(run_id="r1", run_type="style", title="r1", brief="b")
    aid = assets.make_id("r1", assets.next_number("r1"))
    assert aid == "r1-i001" and assets.parse_id(aid) == ("r1", 1)
    rec = assets.save("r1", {"id": aid, "job_id": "j001", "index": 0, "stage": "sample"}, _jpeg())
    assert rec["file"] == "r1-i001.jpg" and rec["width"] == 64 and len(rec["sha256"]) == 64
    assets.save("r1", {"id": "r1-i002", "job_id": "j001", "index": 1, "blocked_reason": "no"}, None)
    assert assets.next_number("r1") == 3 and set(assets.job_records("r1", "j001")) == {0, 1}
    assert assets.image_path("r1-i002") is None and assets.record("r1-i002")["file"] is None
    assert Image.open(assets.preview(aid, "thumb")).size == (64, 48)  # never upscaled
    assets.promote("r1", [aid])
    assert (runs.run_dir("r1") / "assets" / "r1-i001.jpg").is_file()
    assert assets.image_path(aid).parent.name == "assets"
    with pytest.raises(FileNotFoundError):
        assets.promote("r1", ["r1-i002"])
    with pytest.raises(ValueError):
        assets.parse_id("../etc/passwd")
    assert assets.next_job_id("r1", {"image_jobs": [{"job_id": "j004"}]}) == "j005"


def test_image_gen_skips_work_already_on_disk_and_stops_at_the_cap(monkeypatch):
    runs.create_run(run_id="r2", run_type="style", title="r2", brief="b")
    assets.save("r2", {"id": "r2-i001", "job_id": "j001", "index": 0, "stage": "sample", "cost_usd": 0.134,
                       "tier": "premium"}, _jpeg())
    state = {"run_id": "r2", "run_type": "style", "image_stage": "sample", "image_prompt": "a scene",
             "image_jobs": [{"job_id": "j001", "op": "generate", "n": 3, "tier": "premium", "parents": []}],
             "image_candidates": [], "image_count": 0, "image_spend_usd": 0.0}
    monkeypatch.setattr(config, "MAX_IMAGES_PER_RUN", 2)
    out = asyncio.run(image_gen_node.image_gen(state))
    ids = [c["id"] for c in out["image_candidates"]]
    assert ids == ["r2-i001", "r2-i002"]  # #1 reused (not paid again), #2 made, #3 stopped by the cap
    assert out["image_count"] == 2 and "MAX_IMAGES_PER_RUN" in out["image_notice"] and out["image_jobs"] == []
    assert out["image_spend_usd"] == pytest.approx(0.134 * 2, abs=0.002)
    calls = [e for e in metrics.load("r2")["events"] if e["kind"] == "image_call"]
    assert [e["asset_id"] for e in calls] == ["r2-i002"]
    assert metrics.image_spend_today() == pytest.approx(calls[0]["cost_usd"])


def test_commands_cannot_touch_image_records():
    runs.create_run(run_id="r3", run_type="style", title="r3", brief="b")
    assets.save("r3", {"id": "r3-i001", "job_id": "j001", "index": 0}, _jpeg())
    side = runs.run_dir("r3") / "candidates" / "r3-i001.json"
    assert "written by the app" in commands.write_denied(str(side.resolve()))
    assert "r3/candidates" not in " ".join(commands.snapshot())


# ---------------- the style run over HTTP ----------------

@pytest.fixture
def client():
    with TestClient(app_module.app) as c:
        yield c


def _wait(client, run_id, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        s = client.get(f"/api/runs/{run_id}/state").json()
        if not s["running"]:
            assert not s["error"], s["error"]
            return s
        time.sleep(0.05)
    raise AssertionError("run did not pause in time")


def _ok(s, stage="sample"):
    return [c["id"] for c in s["values"]["image_candidates"] if c["stage"] == stage and c["status"] == "ok"]


def _act(client, run_id, **body):
    r = client.post(f"/api/runs/{run_id}/image-action", json=body)
    assert r.status_code == 200, r.text
    return _wait(client, run_id)


def _to_image_gate(client, run_id="style-baroque", name="Baroque"):
    r = client.post("/api/runs", json={"id": run_id, "type": "style", "brief": "Sherden guards at a palace gate",
                                       "researchers": [], "entity": {"name": name}})
    assert r.status_code == 200, r.text
    assert client.get(f"/api/runs/{run_id}/state").json()["next_nodes"] == ["designer"]
    client.post(f"/api/runs/{run_id}/start")
    s = _wait(client, run_id)
    assert s["next"] == ["human_gate_outline"] and s["next_nodes"] == ["art_director"]
    guide = {**s["values"]["style_guide"], "treatment": "MY TREATMENT"}
    client.post(f"/api/runs/{run_id}/resume", json={"edits": {"style_guide": guide}})
    return _wait(client, run_id)


def test_style_run_from_guide_to_committed_samples(client):
    r = client.post("/api/runs", json={"id": "style-x", "type": "style", "entity": {"name": "X", "parents": ["kit-a"]}})
    assert r.status_code == 400 and "no parents" in r.text

    s = _to_image_gate(client)
    meta = s["meta"]
    assert meta["entity_id"] == "style-baroque" and meta["image_stages"] == ["sample"] and meta["title"] == "Baroque"
    assert s["next"] == ["human_gate_image"] and s["next_nodes"] == []  # the only stage: the registrar is next
    v = s["values"]
    assert "MY TREATMENT" in v["image_prompt"] and "Format: One finished image" in v["image_prompt"]
    assert "Avoid: painted frame or canvas edge" in v["image_prompt"]
    first = _ok(s)
    assert len(first) == 2 and v["image_count"] == 2 and v["image_spend_usd"] > 0.2
    assert s["images"]["max_images"] == config.MAX_IMAGES_PER_RUN and s["images"]["fake"] is True

    # the files are served, with their records
    img = client.get(f"/api/assets/{first[0]}?size=thumb")
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
    assert Image.open(io.BytesIO(img.content)).format == "JPEG"
    rec = client.get(f"/api/assets/{first[0]}/record").json()
    assert rec["model"] == config.IMAGE_TIERS["premium"] and rec["job_id"] == "j001" and rec["prompt"] == v["image_prompt"]
    assert client.get("/api/assets/nope/record").status_code == 400

    # edit, mix, more, a blocked one; each comes back to the same gate with the new images added
    s = _act(client, "style-baroque", op="edit", assets=[first[0]], instruction="make the sky darker",
             selection=[first[1]])
    edited = s["values"]["image_fresh"]
    assert len(edited) == 1 and s["next"] == ["human_gate_image"]
    assert s["values"]["image_selection"] == [first[1]]  # unsent picks survive the action
    erec = client.get(f"/api/assets/{edited[0]}/record").json()
    assert erec["op"] == "edit" and erec["parents"] == [first[0]] and "Change only this: make the sky darker" in erec["prompt"]
    assert erec["references"][0]["as"] == "edit_base"
    s = _act(client, "style-baroque", op="mix", assets=first, instruction="the gate of one, the light of the other")
    assert len(s["values"]["image_fresh"]) == 1
    s = _act(client, "style-baroque", op="more", n=2, tier="mid")
    more = s["values"]["image_fresh"]
    assert len(more) == 2 and {c["tier"] for c in s["values"]["image_candidates"] if c["id"] in more} == {"mid"}
    s = _act(client, "style-baroque", op="more", instruction="[fake:block]")
    blocked = s["values"]["image_fresh"][0]
    assert next(c for c in s["values"]["image_candidates"] if c["id"] == blocked)["status"] == "blocked"
    assert client.post("/api/runs/style-baroque/image-action",
                       json={"op": "edit", "assets": [blocked], "instruction": "x"}).status_code == 400
    assert client.post("/api/runs/style-baroque/image-action",
                       json={"op": "edit", "assets": first, "instruction": "x"}).status_code == 400
    client.post("/api/runs/style-baroque/image-action", json={"op": "discard", "assets": [more[0]]})
    s = client.get("/api/runs/style-baroque/state").json()
    assert s["next"] == ["human_gate_image"] and not s["running"]
    assert next(c for c in s["values"]["image_candidates"] if c["id"] == more[0])["discarded"] is True

    # approving needs usable picks
    assert client.post("/api/runs/style-baroque/resume", json={"edits": {"image_selection": []}}).status_code == 400
    assert client.post("/api/runs/style-baroque/resume", json={"edits": {"image_selection": [blocked]}}).status_code == 400
    picks = [first[1], edited[0]]
    client.post("/api/runs/style-baroque/resume", json={"edits": {"image_selection": picks}})
    s = _wait(client, "style-baroque")
    assert s["next"] == ["human_gate_ledger"]
    rows = s["values"]["proposed_ledger"]
    assert [r["kind"] for r in rows] == ["entity", "style_guide", "asset", "asset"]
    assert rows[1]["data"]["samples"] == picks and rows[1]["data"]["treatment"] == "MY TREATMENT"
    assert [r["data"]["asset_id"] for r in rows[2:]] == picks and rows[3]["data"]["parents"][0]["asset_id"] == first[0]

    # the guide can't be dropped while its images are kept
    bad = [dict(r, accepted=r["kind"] != "style_guide") for r in rows]
    assert "keep the spec or style guide" in client.post("/api/runs/style-baroque/resume",
                                                         json={"edits": {"proposed_ledger": bad}}).text
    # back to the images and approve again
    client.post("/api/runs/style-baroque/regenerate", json={"notes": ""})
    s = _wait(client, "style-baroque")
    assert s["next"] == ["human_gate_image"]
    client.post("/api/runs/style-baroque/resume", json={"edits": {"image_selection": picks}})
    s = _wait(client, "style-baroque")
    ledger = [dict(r, accepted=not (r["kind"] == "asset" and r["data"]["asset_id"] == edited[0]))
              for r in s["values"]["proposed_ledger"]]
    client.post("/api/runs/style-baroque/resume", json={"edits": {"proposed_ledger": ledger}})
    s = _wait(client, "style-baroque")
    assert s["values"]["review_status"] == "COMMITTED"

    # only the kept sample was promoted; candidates stay where they were
    run = runs.run_dir("style-baroque")
    assert sorted(p.name for p in (run / "assets").iterdir()) == [f"{first[1]}.jpg", f"{first[1]}.json"]
    assert json.loads(runs.read_artifact("style-baroque", "style"))["treatment"] == "MY TREATMENT"
    styles = client.get("/api/lore/styles").json()
    assert [st["id"] for st in styles] == ["style-baroque"] and styles[0]["style"]["samples"] == [first[1]]
    assert "Baroque" not in render_canon(lore.build_canon("other"))  # styles stay out of the agents' visual canon

    m = client.get("/api/metrics").json()
    run_m = next(r for r in m["runs"] if r["id"] == "style-baroque")
    assert run_m["images"]["calls"] == 7 and run_m["images"]["blocked"] == 1 and run_m["images"]["actions"] == 4
    assert m["totals"]["images"]["cost_usd"] > 0.5 and {d["doc"] for d in m["totals"]["docs"]} == {"style_guide"}

    client.post("/api/runs/style-baroque/revert")
    assert client.get("/api/lore/styles").json() == []


def test_regenerate_at_the_image_gate_writes_a_new_prompt_and_keeps_old_images(client):
    s = _to_image_gate(client)
    old = _ok(s)
    client.post("/api/runs/style-baroque/regenerate", json={"notes": "NIGHT SCENE"})
    s = _wait(client, "style-baroque")
    assert s["next"] == ["human_gate_image"] and "NIGHT SCENE" in s["values"]["image_prompt"]
    assert _ok(s)[:2] == old and len(_ok(s)) == 4


def test_caps_refuse_actions_and_stop_generation(client, monkeypatch):
    monkeypatch.setattr(config, "MAX_IMAGES_PER_RUN", 3)
    s = _to_image_gate(client)
    r = client.post("/api/runs/style-baroque/image-action", json={"op": "more", "n": 2})
    assert r.status_code == 400 and "MAX_IMAGES_PER_RUN" in r.text
    monkeypatch.setattr(config, "MAX_IMAGES_PER_RUN", 1)
    client.post("/api/runs/style-baroque/regenerate", json={"notes": ""})
    s = _wait(client, "style-baroque")
    assert "MAX_IMAGES_PER_RUN" in s["values"]["image_notice"] and s["values"]["image_count"] == 2


# ---------------- the design run with image stages ----------------

def test_design_run_sketches_then_concept_then_commits_the_concept_with_the_spec(client):
    kit = {"id": "kit-sherden", "type": "kit", "name": "Sherden", "aliases": [], "parents": [], "marks": [], "of": ""}
    runs.create_run(run_id="design-kit", run_type="design", title="kit", brief="b",
                    extra={"entity_id": kit["id"], "entity_draft": kit, "image_stages": []})
    rows = visual.ledger_rows(kit, {"palette": [{"name": "KIT RED", "hex": "#aa0000", "where": "cloak"}],
                                    "avoid": ["KIT AVOID"]}, None)
    runs.write_ledger("design-kit", [{**r, "id": f"design-kit-{i}"} for i, r in enumerate(rows, 1)])
    runs.update_meta("design-kit", status="committed", committed_at="2026-01-01T00:00:01+00:00")

    r = client.post("/api/runs", json={"id": "design-arch", "type": "design", "brief": "b", "researchers": [],
                                       "entity": {"type": "archetype", "name": "Sherden guard", "parents": ["kit-sherden"]},
                                       "image_stages": ["concept", "sketch"]})
    assert r.status_code == 200, r.text
    assert r.json()["image_stages"] == ["sketch", "concept"]  # always in pipeline order
    client.post("/api/runs/design-arch/start")
    s = _wait(client, "design-arch")
    assert s["next"] == ["human_gate_outline"] and s["next_nodes"] == ["art_director"]
    client.post("/api/runs/design-arch/resume", json={"edits": {"visual_spec": {**s["values"]["visual_spec"], "build": "MY BUILD"}}})
    s = _wait(client, "design-arch")

    # sketches: the mid tier, several, from the resolved spec (the kit's palette and avoid list included)
    assert s["next"] == ["human_gate_image"] and s["values"]["image_stage"] == "sketch"
    assert s["next_nodes"] == ["art_director"]  # the concept stage follows
    v = s["values"]
    sketches = _ok(s, "sketch")
    assert len(sketches) == config.SKETCH_BATCH and {c["tier"] for c in v["image_candidates"]} == {"mid"}
    assert "MY BUILD" in v["image_prompt"] and "KIT RED" in v["image_prompt"]
    assert "plain, even light-grey background" in v["image_prompt"]
    assert "KIT AVOID" in v["image_prompt"] and "Roman segmented armour" in v["image_prompt"]

    # back to the spec from the image gate: no LLM call, the spec as approved, the sketches kept
    client.post("/api/runs/design-arch/regenerate", json={"notes": "", "back": True})
    s = _wait(client, "design-arch")
    assert s["next"] == ["human_gate_outline"] and s["values"]["visual_spec"]["build"] == "MY BUILD"
    client.post("/api/runs/design-arch/resume",
                json={"edits": {"visual_spec": {**s["values"]["visual_spec"], "build": "NEW BUILD"}}})
    s = _wait(client, "design-arch")
    assert s["values"]["image_stage"] == "sketch" and "NEW BUILD" in s["values"]["image_prompt"]
    again = s["values"]["image_fresh"]
    assert len(again) == config.SKETCH_BATCH and set(sketches) <= set(_ok(s, "sketch"))

    # an edit of one sketch, then pick it: the concept is made from the pick, on the premium tier
    s = _act(client, "design-arch", op="edit", assets=[again[0]], instruction="longer horns")
    pick = s["values"]["image_fresh"][0]
    client.post("/api/runs/design-arch/resume", json={"edits": {"image_selection": [pick]}})
    s = _wait(client, "design-arch")
    assert s["next"] == ["human_gate_image"] and s["values"]["image_stage"] == "concept" and s["next_nodes"] == []
    concept = _ok(s, "concept")
    assert len(concept) == 1
    rec = client.get(f"/api/assets/{concept[0]}/record").json()
    assert rec["tier"] == "premium" and rec["role"] == "concept" and rec["parents"] == [pick]
    assert rec["references"][0]["as"] == "subject" and "finished version of the design" in rec["prompt"]
    assert rec["entity_id"] == "arch-sherden-guard" and rec["params"]["size"] == "2K"

    client.post("/api/runs/design-arch/resume", json={"edits": {"image_selection": concept}})
    s = _wait(client, "design-arch")
    assert s["next"] == ["human_gate_ledger"]
    rows = s["values"]["proposed_ledger"]
    assert [r["kind"] for r in rows] == ["entity", "visual_spec", "asset"]
    assert rows[2]["data"]["asset_id"] == concept[0] and rows[2]["data"]["role"] == "concept"
    # a concept can't be kept without the spec it shows
    bad = [dict(r, accepted=r["kind"] != "visual_spec") for r in rows]
    assert "keep the spec or style guide" in client.post("/api/runs/design-arch/resume",
                                                         json={"edits": {"proposed_ledger": bad}}).text
    client.post("/api/runs/design-arch/resume", json={"edits": {}})
    s = _wait(client, "design-arch")
    assert s["values"]["review_status"] == "COMMITTED"
    assert sorted(p.name for p in (runs.run_dir("design-arch") / "assets").iterdir()) == [f"{concept[0]}.jpg", f"{concept[0]}.json"]

    # canon: the entity carries its concept, current and not stale
    arch = {e["id"]: e for e in client.get("/api/lore/entities").json()}["arch-sherden-guard"]
    assert arch["images"] == [{"asset_id": concept[0], "role": "concept", "run_id": "design-arch",
                               "superseded": False, "stale": False}]
    assert rows[2]["data"]["depicts"]["spec_hash"] == arch["spec_hash"]

    # the kit's palette changes: the concept, made from the old one, is stale
    runs.create_run(run_id="design-kit-2", run_type="design", title="kit", brief="b",
                    extra={"entity_id": kit["id"], "entity_draft": kit, "image_stages": []})
    rows2 = visual.ledger_rows(kit, {"palette": [{"name": "KIT BLUE", "hex": "#0000aa", "where": "cloak"}]}, kit)
    runs.write_ledger("design-kit-2", [{**r, "id": f"design-kit-2-{i}"} for i, r in enumerate(rows2, 1)])
    runs.update_meta("design-kit-2", status="committed", committed_at="2026-12-31T00:00:01+00:00")
    arch = {e["id"]: e for e in client.get("/api/lore/entities").json()}["arch-sherden-guard"]
    assert arch["images"][0]["stale"] is True

    # reverting the design run takes its picture out of canon with its spec
    client.post("/api/runs/design-arch/revert")
    assert "arch-sherden-guard" not in {e["id"] for e in client.get("/api/lore/entities").json()}
