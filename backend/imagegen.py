"""Image providers: one interface, a Gemini implementation and a free fake.

A provider turns an ImageRequest (prompt, tier, size, aspect, reference images) into an
ImageResult (bytes or a blocked reason, usage, cost). It knows nothing about runs, stages or
assets; image_gen (nodes/image_gen.py) does the bookkeeping and backend/assets.py the files.

Tiers, not model ids, are what the rest of the code asks for: config.IMAGE_TIERS maps them to
models, config.IMAGE_PRICES prices them. Cost is computed from the usage the API reports
(Phase 0 found it exact), so the spend caps track the real bill.

The key never reaches os.environ (config.py pops it), so the `claude` subprocesses can't see it.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import time
from dataclasses import dataclass, field
from typing import Protocol

from . import config

TIERS = ("mid", "premium")
SIZES = ("1K", "2K", "4K")
ASPECTS = ("1:1", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4", "9:16", "16:9", "21:9")

# What each image stage makes by default. `format` is appended to every prompt of the stage in code,
# so format rules never depend on the model writing the prompt. Phase 0: models take framing words
# literally ("museum painting" gave a framed canvas with a plaque), so the clause names what not to add.
NO_EXTRAS = ("No frame, border, canvas edge, mount, plaque, caption, signature, watermark, logo or any "
             "lettering anywhere in the image.")
# A design image shows the subject alone so the design can be judged: nothing else in the frame. Phase 0:
# "concept sketch" came back as a pencil drawing, so the clause says how it is rendered.
DESIGN_FORMAT = ("The subject alone, shown whole with nothing cropped, in three-quarter view, standing or resting "
                 "naturally, centred, against a plain, even light-grey background with a soft contact shadow under it. "
                 "Even neutral daylight, no dramatic lighting. Rendered realistically in full colour with true "
                 f"materials, not as a drawing or sketch on paper. No scenery, no other figures or objects. {NO_EXTRAS}")
STAGES: dict[str, dict] = {
    "sample": {"role": "style_sample", "tier": "premium", "n": 2, "size": "1K", "aspect": "4:3",
               "label": "Style samples",
               "format": f"One finished image that fills the whole frame edge to edge. {NO_EXTRAS}"},
    # Design runs. Sketches are cheap and several, to choose a design from; the concept is the one
    # premium image of the chosen design that goes to canon with the spec.
    "sketch": {"role": "sketch", "tier": "mid", "n": config.SKETCH_BATCH, "size": "1K", "aspect": "3:4",
               "label": "Concept sketches", "format": DESIGN_FORMAT},
    "concept": {"role": "concept", "tier": "premium", "n": 1, "size": "2K", "aspect": "3:4",
                "label": "Locked concept", "format": DESIGN_FORMAT},
}
# The stages each visual run type may run, in order. Kits and marks are text canon only: there is no one
# figure to draw.
DESIGN_STAGES = ("sketch", "concept")
DESIGN_IMAGE_TYPES = ("archetype", "character", "creature", "item")


@dataclass
class Reference:
    data: bytes
    mime: str
    role: str = "subject"  # edit_base | subject | object | style


@dataclass
class ImageRequest:
    prompt: str
    tier: str
    size: str = "1K"
    aspect: str = "3:4"
    references: list[Reference] = field(default_factory=list)
    label: str = ""  # drawn on fake images, e.g. the asset id


@dataclass
class ImageResult:
    data: bytes | None
    mime: str
    model: str
    provider: str
    text: str = ""
    usage: dict = field(default_factory=dict)
    cost_usd: float = 0.0
    cost_basis: str = "usage_metadata"
    duration_ms: int = 0
    finish_reason: str = ""
    blocked_reason: str | None = None


class ProviderError(Exception):
    """The call failed for a reason other than the content filter (network, quota, bad request)."""


class Provider(Protocol):
    name: str

    async def generate(self, req: ImageRequest) -> ImageResult: ...


def model_for(tier: str) -> str:
    if tier not in config.IMAGE_TIERS:
        raise ValueError(f"unknown image tier {tier!r}")
    return config.IMAGE_TIERS[tier]


def _prices(model: str) -> dict:
    p = config.IMAGE_PRICES.get(model)
    if not p:
        raise ValueError(f"no price for image model {model!r}: add it to config.IMAGE_PRICES")
    return p


def estimate_cost(tier: str, size: str = "1K", n_refs: int = 0, prompt_chars: int = 2000) -> float:
    """Upper-end estimate of one call, for cap checks before it is made (thinking counted generously)."""
    p = _prices(model_for(tier))
    image_out = p["image_tokens"].get(size, max(p["image_tokens"].values()))
    text_in = prompt_chars / 3.5 + n_refs * p["input_image_tokens"]
    # Thinking plus non-image text output, billed at the text rate. Measured: mid about 1700 tokens a call, Pro about 300.
    text_out = p.get("text_out_allowance", 2500)
    return round((text_in * p["input"] + image_out * p["image_output"] + text_out * p["text_output"]) / 1e6, 4)


def cost_from_usage(model: str, usage: dict) -> float:
    """USD for one call from the reported usage. Thought tokens are reported outside total_output_tokens
    and billed at the text rate; output tokens that aren't image tokens are text."""
    p = _prices(model)
    inp = usage.get("total_input_tokens") or 0
    out = usage.get("total_output_tokens") or 0
    thought = usage.get("total_thought_tokens") or 0
    image_out = sum(m.get("tokens") or 0 for m in usage.get("output_tokens_by_modality") or []
                    if m.get("modality") == "image")
    text_out = max(0, out - image_out) + thought
    return round((inp * p["input"] + image_out * p["image_output"] + text_out * p["text_output"]) / 1e6, 6)


def caps() -> dict:
    return {"max_images": config.MAX_IMAGES_PER_RUN, "max_run_usd": config.MAX_IMAGE_SPEND_PER_RUN_USD,
            "max_day_usd": config.MAX_IMAGE_SPEND_PER_DAY_USD}


def cap_reason(count: int, run_spend: float, day_spend: float, cost: float, n: int = 1) -> str | None:
    """Why `n` more calls costing `cost` each would break a cap, or None."""
    c = caps()
    if count + n > c["max_images"]:
        return f"this run has made {count} of its {c['max_images']} images (MAX_IMAGES_PER_RUN)"
    if run_spend + n * cost > c["max_run_usd"] + 1e-9:
        return (f"this run has spent ${run_spend:.2f} of its ${c['max_run_usd']:.2f} "
                f"and {n} more would cost about ${n * cost:.2f} (MAX_IMAGE_SPEND_PER_RUN_USD)")
    if day_spend + n * cost > c["max_day_usd"] + 1e-9:
        return (f"${day_spend:.2f} of today's ${c['max_day_usd']:.2f} is spent "
                f"and {n} more would cost about ${n * cost:.2f} (MAX_IMAGE_SPEND_PER_DAY_USD)")
    return None


# ---------------- Gemini ----------------

_BLOCK_WORDS = ("safety", "blocked", "prohibited", "policy", "harm", "sexual", "violat")


class GeminiProvider:
    name = "gemini"

    def __init__(self, api_key: str):
        if not api_key:
            raise ProviderError("no Gemini API key: set GEMINI_API_KEY in .env or GEMINI_API_KEY_FILE")
        self._key = api_key
        self._client = None

    def _get_client(self):
        if self._client is None:
            from google import genai  # imported lazily: tests and fake mode never need it
            self._client = genai.Client(api_key=self._key)
        return self._client

    def _create(self, model: str, req: ImageRequest):
        parts: list[dict] = [{"type": "image", "data": base64.b64encode(r.data).decode(), "mime_type": r.mime}
                             for r in req.references]
        parts.append({"type": "text", "text": req.prompt})
        return self._get_client().interactions.create(
            model=model, input=parts,
            response_format={"type": "image", "aspect_ratio": req.aspect, "image_size": req.size},
            store=False,  # stateless: an edit sends the image back with the instruction
            timeout=config.IMAGE_TIMEOUT_S,
        )

    async def generate(self, req: ImageRequest) -> ImageResult:
        model = model_for(req.tier)
        t0 = time.monotonic()
        try:
            it = await asyncio.to_thread(self._create, model, req)
        except Exception as e:  # the Interactions client has its own error classes; classify by code and text
            code = getattr(e, "status_code", None) or getattr(e, "code", None)
            text = str(getattr(e, "message", None) or e)[:600]
            ms = int((time.monotonic() - t0) * 1000)
            if str(code) == "400" and any(w in text.lower() for w in _BLOCK_WORDS):
                # A refused request. Google doesn't say whether these are billed; recorded as unpriced.
                return ImageResult(data=None, mime="", model=model, provider=self.name, duration_ms=ms,
                                   cost_basis="none", finish_reason="blocked", blocked_reason=text)
            raise ProviderError(f"{type(e).__name__} {code or ''}: {text}".strip()) from e
        ms = int((time.monotonic() - t0) * 1000)
        usage = it.usage.model_dump(exclude_none=True) if getattr(it, "usage", None) is not None else {}
        cost = cost_from_usage(model, usage) if usage else 0.0
        out_text = it.output_text if isinstance(getattr(it, "output_text", None), str) else ""
        status = str(getattr(it, "status", "") or "")
        img = getattr(it, "output_image", None)
        if img is not None and getattr(img, "data", None):
            return ImageResult(data=base64.b64decode(img.data), mime=img.mime_type or "image/jpeg", model=model,
                               provider=self.name, text=out_text, usage=usage, cost_usd=cost,
                               cost_basis="usage_metadata" if usage else "none", duration_ms=ms, finish_reason=status)
        errors = "; ".join(str(x) for x in (getattr(it, "errors", None) or []))
        return ImageResult(data=None, mime="", model=model, provider=self.name, text=out_text, usage=usage,
                           cost_usd=cost, cost_basis="usage_metadata" if usage else "none", duration_ms=ms,
                           finish_reason=status or "no_image",
                           blocked_reason=(errors or out_text or f"no image returned (status {status or 'unknown'})")[:600])


# ---------------- fake ----------------

def fake_dimensions(aspect: str, long_edge: int = 768) -> tuple[int, int]:
    w, h = (int(x) for x in aspect.split(":"))
    return (long_edge, round(long_edge * h / w)) if w >= h else (round(long_edge * w / h), long_edge)


class FakeProvider:
    """Free placeholder images with the request drawn on them, priced as the real tier would be.

    "[fake:block]" in a prompt returns a blocked result and "[fake:error]" raises, for tests.
    """
    name = "fake"

    async def generate(self, req: ImageRequest) -> ImageResult:
        from PIL import Image, ImageDraw, ImageFont

        model = model_for(req.tier)
        p = _prices(model)
        usage = {"total_input_tokens": int(len(req.prompt) / 3.5) + len(req.references) * p["input_image_tokens"],
                 "output_tokens_by_modality": [{"modality": "image", "tokens": p["image_tokens"].get(req.size, 1120)}],
                 "total_output_tokens": p["image_tokens"].get(req.size, 1120), "total_thought_tokens": 0}
        if "[fake:error]" in req.prompt:
            raise ProviderError("fake provider error")
        if "[fake:block]" in req.prompt:
            return ImageResult(data=None, mime="", model=model, provider=self.name, cost_basis="none",
                               finish_reason="blocked", blocked_reason="fake: blocked by the content filter")
        w, h = fake_dimensions(req.aspect)
        digest = hashlib.sha256(f"{req.label}|{req.prompt}".encode()).digest()
        img = Image.new("RGB", (w, h), (90 + digest[0] % 120, 70 + digest[1] % 110, 50 + digest[2] % 90))
        draw = ImageDraw.Draw(img)
        try:
            font = ImageFont.load_default(size=20)
        except TypeError:  # Pillow without FreeType sizes
            font = ImageFont.load_default()
        lines = [f"FAKE {req.tier} {req.size} {req.aspect}", req.label, f"{len(req.references)} reference(s)", ""]
        words, line = req.prompt.split(), ""
        for word in words:
            if len(line) + len(word) > 48:
                lines.append(line)
                line = ""
            line += word + " "
        lines.append(line)
        y = 16
        for text in lines[:28]:
            draw.text((16, y), text, fill=(250, 245, 235), font=font)
            y += 26
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=80)
        return ImageResult(data=buf.getvalue(), mime="image/jpeg", model=model, provider=self.name, usage=usage,
                           cost_usd=cost_from_usage(model, usage), duration_ms=1, finish_reason="completed")


def provider() -> Provider:
    """Chosen at call time, so tests (FAKE_LLM) and FAKE_IMAGES=1 never reach Gemini."""
    if config.FAKE_LLM or config.FAKE_IMAGES:
        return FakeProvider()
    return GeminiProvider(config.GEMINI_API_KEY)
