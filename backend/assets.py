"""Image files and their records. Image bytes never enter graph state: state holds asset ids.

  runs/<run_id>/candidates/<asset_id>.jpg + .json   every generated image (gitignored)
  runs/<run_id>/assets/<asset_id>.jpg + .json       images committed to canon (Git LFS)
  data/thumbs/<asset_id>-<size>.jpg                 derived previews, rebuilt on demand

Each image has a JSON sidecar recording how it was made: prompt, model, tier, parameters,
references, parents, cost and hash. A blocked or failed call gets a sidecar with no file, so
the review shows why. An asset id is `<run_id>-i<NNN>`, so the id alone locates the folder.

Bytes go through _write_bytes/_read_bytes only, so a remote store (S3) can replace them later.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
from pathlib import Path

from . import config, runs

ASSET_ID_RE = re.compile(r"^(?P<run>[a-z0-9][a-z0-9_-]{0,63})-i(?P<n>\d{3,})$")
JOB_RE = re.compile(r"^j(\d+)$")
EXT = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
PREVIEW_SIZES = {"thumb": 384, "preview": 1568}  # long edge in px; 1568 is also what vision models get
CANDIDATES, ASSETS = "candidates", "assets"


def make_id(run_id: str, n: int) -> str:
    return f"{run_id}-i{n:03d}"


def parse_id(asset_id: str) -> tuple[str, int]:
    m = ASSET_ID_RE.match(asset_id or "")
    if not m:
        raise ValueError(f"invalid asset id {asset_id!r}")
    return m["run"], int(m["n"])


def _dir(run_id: str, kind: str) -> Path:
    return runs.run_dir(run_id) / kind


def _write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _read_bytes(path: Path) -> bytes:
    return path.read_bytes()


def _write_record(path: Path, record: dict) -> None:
    _write_bytes(path, (json.dumps(record, indent=2, ensure_ascii=False) + "\n").encode())


def _records_in(folder: Path) -> list[dict]:
    out = []
    if folder.is_dir():
        for p in sorted(folder.glob("*.json")):
            try:
                out.append(json.loads(p.read_text()))
            except (OSError, json.JSONDecodeError):
                continue
    return out


def run_records(run_id: str) -> list[dict]:
    """Every sidecar of a run, committed copies winning over candidates, in id order."""
    by_id = {r["id"]: r for r in _records_in(_dir(run_id, CANDIDATES)) if r.get("id")}
    by_id.update({r["id"]: r for r in _records_in(_dir(run_id, ASSETS)) if r.get("id")})
    return [by_id[k] for k in sorted(by_id)]


def next_number(run_id: str) -> int:
    nums = [parse_id(r["id"])[1] for r in run_records(run_id) if ASSET_ID_RE.match(r["id"])]
    return max(nums, default=0) + 1


def next_job_id(run_id: str, state: dict) -> str:
    """A job id no sidecar, candidate or queued job of this run has used."""
    used = [r.get("job_id") for r in run_records(run_id)]
    used += [c.get("job_id") for c in state.get("image_candidates") or []]
    used += [j.get("job_id") for j in state.get("image_jobs") or []]
    nums = [int(m[1]) for u in used if u and (m := JOB_RE.match(u))]
    return f"j{max(nums, default=0) + 1:03d}"


def job_records(run_id: str, job_id: str) -> dict[int, dict]:
    """Sidecars already written for a job, by index: a retried image_gen skips these instead of paying twice."""
    return {r.get("index", 0): r for r in run_records(run_id) if r.get("job_id") == job_id}


def save(run_id: str, record: dict, data: bytes | None) -> dict:
    """Write a candidate's image (if any) and its sidecar. Fills file, mime, size and hash from the bytes."""
    rec = dict(record)
    if data:
        from PIL import Image

        with Image.open(io.BytesIO(data)) as im:
            rec["width"], rec["height"] = im.size
            mime = Image.MIME.get(im.format or "", rec.get("mime") or "image/jpeg")
        rec["mime"] = mime
        rec["file"] = rec["id"] + EXT.get(mime, ".img")
        rec["sha256"] = hashlib.sha256(data).hexdigest()
        rec["bytes"] = len(data)
        _write_bytes(_dir(run_id, CANDIDATES) / rec["file"], data)
    else:
        rec.update(file=None, sha256=None, width=None, height=None)
    _write_record(_dir(run_id, CANDIDATES) / f"{rec['id']}.json", rec)
    return rec


def record(asset_id: str) -> dict | None:
    run_id, _ = parse_id(asset_id)
    for kind in (ASSETS, CANDIDATES):
        p = _dir(run_id, kind) / f"{asset_id}.json"
        if p.is_file():
            try:
                return json.loads(p.read_text())
            except json.JSONDecodeError:
                return None
    return None


def image_path(asset_id: str) -> Path | None:
    """The image file: the committed copy if there is one, else the candidate. None if missing (e.g. a fresh
    clone without the LFS objects, or a blocked call)."""
    rec = record(asset_id)
    if not rec or not rec.get("file"):
        return None
    run_id, _ = parse_id(asset_id)
    for kind in (ASSETS, CANDIDATES):
        p = _dir(run_id, kind) / rec["file"]
        if p.is_file():
            return p
    return None


def read_image(asset_id: str) -> tuple[bytes, str] | None:
    p = image_path(asset_id)
    if p is None:
        return None
    return _read_bytes(p), (record(asset_id) or {}).get("mime") or "image/jpeg"


def promote(run_id: str, asset_ids: list[str]) -> list[dict]:
    """Copy accepted candidates into runs/<id>/assets/ (tracked by Git LFS). Raises if one is missing,
    so commit fails before the ledger is written and the run stays uncommitted."""
    out = []
    for aid in asset_ids:
        rid, _ = parse_id(aid)
        if rid != run_id:
            raise ValueError(f"{aid} belongs to {rid}, not {run_id}")
        src_rec = _dir(run_id, CANDIDATES) / f"{aid}.json"
        rec = record(aid)
        if not rec or not rec.get("file"):
            raise FileNotFoundError(f"asset {aid} has no image to commit")
        dst = _dir(run_id, ASSETS)
        if not (dst / rec["file"]).is_file():
            src = _dir(run_id, CANDIDATES) / rec["file"]
            if not src.is_file():
                raise FileNotFoundError(f"asset {aid}: {src} is missing")
            dst.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst / rec["file"])
        if src_rec.is_file() and not (dst / f"{aid}.json").is_file():
            shutil.copy2(src_rec, dst / f"{aid}.json")
        out.append(rec)
    return out


def preview(asset_id: str, size: str) -> Path | None:
    """A cached JPEG no longer than PREVIEW_SIZES[size] on its long edge."""
    src = image_path(asset_id)
    if src is None:
        return None
    limit = PREVIEW_SIZES[size]
    out = config.DATA_DIR / "thumbs" / f"{asset_id}-{size}.jpg"
    if out.is_file() and out.stat().st_mtime >= src.stat().st_mtime:
        return out
    from PIL import Image

    with Image.open(src) as im:
        im = im.convert("RGB")
        im.thumbnail((limit, limit))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=85)
    _write_bytes(out, buf.getvalue())
    return out
