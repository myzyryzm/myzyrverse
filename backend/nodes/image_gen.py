"""image_gen: runs the queued image jobs through the provider. Code, not an LLM.

A job is {job_id, op, n, tier, parents, instruction, by}:
  generate  n images from the stage prompt (queued by the art director); with parents (the last
            stage's picks), the finished version of the design those images show
  more      n more from the stage prompt; with one parent, variations of that image
  edit      change one image as the instruction says (Phase 0: "change only X" changes only X)
  mix       combine two or more images as the instruction says

Every call is checked against the caps before it is made, with an upper-end cost estimate
reserved; calls run concurrently (IMAGE_CONCURRENCY). Each result is written to disk as it
returns, and a retried job skips the (job_id, index) pairs already on disk, so Retry or Cancel
never pays twice. Blocked and failed calls are kept as candidates with the reason.
"""

from __future__ import annotations

import asyncio
import time

from .. import assets, config, imagegen, logbus, metrics, runs
from ..state import RunState


def _parent_refs(parents: list[str], role: str) -> list[tuple[imagegen.Reference, dict]]:
    out = []
    for i, aid in enumerate(parents):
        got = assets.read_image(aid)
        if got is None:
            raise ValueError(f"image {aid} has no file to use as a reference")
        rec = assets.record(aid) or {}
        r = role if i == 0 or role != "edit_base" else "subject"
        out.append((imagegen.Reference(data=got[0], mime=got[1], role=r), {"asset_id": aid, "sha256": rec.get("sha256"), "as": r}))
    return out


def request_parts(state: RunState, job: dict, stage: str) -> tuple[str, list[tuple[imagegen.Reference, dict]]]:
    """The prompt text and reference images for one job."""
    fmt = imagegen.STAGES[stage]["format"]
    base = state.get("image_prompt") or ""
    parents = job.get("parents") or []
    instruction = (job.get("instruction") or "").strip()
    op = job.get("op")
    if op == "edit":
        return (f"Edit the attached image. Change only this: {instruction}\n\n"
                "Keep everything else exactly as it is: the subject, pose, framing, lighting, background, colours and "
                f"rendering.\n\nFormat: {fmt}"), _parent_refs(parents[:1], "edit_base")
    if op == "mix":
        return (f"Make one new image that combines the attached images: {instruction}\n\n"
                "Render it the way the first attached image is rendered. The images were made from this description:\n"
                f"{base}"), _parent_refs(parents, "subject")
    if op == "more" and parents:
        return ("Make a new variation of the attached image: keep its subject, rendering, palette and mood, and change "
                f"the composition and details.{(' ' + instruction) if instruction else ''}\n\n"
                f"It was made from this description:\n{base}"), _parent_refs(parents[:1], "subject")
    if op == "generate" and parents:  # a stage built on the last stage's picks: the concept of the chosen sketch
        one = len(parents) == 1
        return (f"Make the finished version of the design shown in the attached image{'' if one else 's'}. Keep that "
                "design exactly: the same silhouette, clothing, gear, colours and proportions"
                f"{'' if one else ', combining the attached images into one design'}. Render it cleanly at full "
                f"detail, with true materials and correct anatomy.\n\nThe design, described:\n{base}"), _parent_refs(parents, "subject")
    if instruction:  # "more" with a nudge
        return f"{base}\n\nAlso: {instruction}", []
    return base, []


def candidate(rec: dict) -> dict:
    """The state's small view of a sidecar."""
    status = "ok" if rec.get("file") else ("error" if rec.get("error") else "blocked")
    return {"id": rec["id"], "job_id": rec.get("job_id"), "index": rec.get("index", 0), "stage": rec.get("stage"),
            "role": rec.get("role"), "op": rec.get("op"), "parents": rec.get("parents") or [],
            "instruction": rec.get("instruction") or "", "by": rec.get("by"), "subject": rec.get("subject") or "",
            "status": status, "reason": rec.get("blocked_reason") or rec.get("error") or "",
            "cost_usd": rec.get("cost_usd") or 0, "tier": rec.get("tier"), "model": rec.get("model"),
            "width": rec.get("width"), "height": rec.get("height"), "discarded": False}


async def image_gen(state: RunState) -> dict:
    run_id = state["run_id"]
    stage = state.get("image_stage") or ""
    spec = imagegen.STAGES[stage]
    candidates = list(state.get("image_candidates") or [])
    known = {c["id"] for c in candidates}
    count = int(state.get("image_count") or 0)
    spend = float(state.get("image_spend_usd") or 0.0)
    day = metrics.image_spend_today()
    prov = imagegen.provider()
    entity_id = state.get("entity_id") or ""
    style_id = state.get("style_id") or (entity_id if state.get("run_type") == "style" else "")

    planned: list[tuple[dict, int, str, imagegen.ImageRequest, list[dict], float]] = []
    reused: list[dict] = []
    notices: list[str] = []
    next_n = assets.next_number(run_id)
    for job in state.get("image_jobs") or []:
        done = assets.job_records(run_id, job["job_id"])
        tier = job.get("tier") or spec["tier"]
        size, aspect = job.get("size") or spec["size"], job.get("aspect") or spec["aspect"]
        prompt, refs = request_parts(state, job, stage)
        for idx in range(max(1, int(job.get("n") or 1))):
            if idx in done:  # made before a retry or cancel: keep it, don't pay again
                if done[idx]["id"] not in known:
                    reused.append(done[idx])
                    count += 1
                    spend += done[idx].get("cost_usd") or 0
                continue
            est = imagegen.estimate_cost(tier, size, len(refs), len(prompt))
            reason = imagegen.cap_reason(count, spend, day, est)
            if reason:
                notices.append(f"stopped before {job['job_id']} #{idx + 1}: {reason}")
                break
            count += 1
            spend += est  # reserved; replaced by the real cost below
            day += est
            aid = assets.make_id(run_id, next_n)
            next_n += 1
            req = imagegen.ImageRequest(prompt=prompt, tier=tier, size=size, aspect=aspect,
                                        references=[r for r, _ in refs], label=aid)
            planned.append((job, idx, aid, req, [m for _, m in refs], est))

    sem = asyncio.Semaphore(max(1, config.IMAGE_CONCURRENCY))

    async def one(job: dict, idx: int, aid: str, req: imagegen.ImageRequest, refs: list[dict]) -> dict:
        async with sem:
            t0 = time.monotonic()
            res, error = None, None
            try:
                res = await prov.generate(req)
            except imagegen.ProviderError as e:
                error = str(e)
            parents = job.get("parents") or []
            rec = {
                "id": aid, "run_id": run_id, "created_at": runs.now_iso(), "stage": stage, "role": spec["role"],
                "entity_id": entity_id, "variant": "base", "style_id": style_id, "subjects": [],
                "op": job.get("op"), "job_id": job["job_id"], "index": idx, "by": job.get("by") or "author",
                "subject": job.get("subject") or "",
                "provider": res.provider if res else prov.name, "model": res.model if res else imagegen.model_for(req.tier),
                "tier": req.tier, "params": {"size": req.size, "aspect": req.aspect},
                "prompt": req.prompt, "instruction": job.get("instruction") or "",
                "references": refs, "parents": parents,
                "parent_hashes": {r["asset_id"]: r["sha256"] for r in refs},
                "cost_usd": res.cost_usd if res else 0.0, "cost_basis": res.cost_basis if res else "none",
                "duration_ms": res.duration_ms if res else int((time.monotonic() - t0) * 1000),
                "usage": res.usage if res else {}, "finish_reason": res.finish_reason if res else "error",
                "blocked_reason": res.blocked_reason if res else None, "error": error,
                "text": (res.text or "")[:600] if res else "",
                "view": None, "pose": None, "projection": None, "background": None, "subject_bbox": None,
            }
            rec = assets.save(run_id, rec, res.data if res else None)
            metrics.record(run_id, "image_call", asset_id=aid, stage=stage, op=rec["op"], provider=rec["provider"],
                           model=rec["model"], tier=req.tier, size=req.size, cost_usd=rec["cost_usd"],
                           cost_basis=rec["cost_basis"], duration_ms=rec["duration_ms"],
                           blocked=bool(rec["blocked_reason"]), error=bool(error))
            what = "ok" if rec.get("file") else (f"failed: {error}" if error else f"blocked: {rec['blocked_reason']}")
            logbus.log(run_id, f"image_gen: {aid} {what} ({rec['model']}, ${rec['cost_usd']:.3f}, "
                               f"{rec['duration_ms'] / 1000:.0f}s)", kind="info" if rec.get("file") else "warn")
            return rec

    if planned:
        logbus.log(run_id, f"image_gen: {len(planned)} call(s) for {stage}, up to {config.IMAGE_CONCURRENCY} at a time")
    results = await asyncio.gather(*(one(j, i, a, r, refs) for j, i, a, r, refs, _ in planned), return_exceptions=True)
    bugs = [r for r in results if isinstance(r, BaseException)]
    made = [r for r in results if isinstance(r, dict)]
    if bugs:  # the finished ones are on disk; a retry picks them up without paying again
        raise bugs[0]
    spend += sum(r["cost_usd"] for r in made) - sum(est for *_, est in planned)
    new = reused + made
    candidates += [candidate(r) for r in new]
    if notices:
        for n in dict.fromkeys(notices):
            logbus.log(run_id, f"image_gen: {n}", kind="warn")
    return {"image_jobs": [], "image_candidates": candidates, "image_fresh": [r["id"] for r in new],
            "image_count": count, "image_spend_usd": round(max(spend, 0.0), 6),
            "image_notice": "; ".join(dict.fromkeys(notices))}
