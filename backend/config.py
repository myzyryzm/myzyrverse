"""Paths, per-node model settings, and runtime flags.

Every LLM node looks up its settings here, so swapping a model or effort level
is a one-line change. FAKE_LLM=1 makes runner.run_agent return canned output so
the graph and UI can be exercised without spending subscription usage.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

# The image provider's key is held here, never in os.environ: every agent runs as a `claude`
# subprocess that inherits the environment, and none of them needs it. GEMINI_API_KEY_FILE may
# point at a file outside the workspace instead, out of reach of the agents' Read tool.
GEMINI_API_KEY = (os.environ.pop("GEMINI_API_KEY", "") or os.environ.pop("GOOGLE_API_KEY", "")).strip()
os.environ.pop("GOOGLE_API_KEY", None)
if not GEMINI_API_KEY and os.environ.get("GEMINI_API_KEY_FILE"):
    _key_file = Path(os.environ["GEMINI_API_KEY_FILE"]).expanduser()
    GEMINI_API_KEY = _key_file.read_text().strip() if _key_file.is_file() else ""

# Where lore, runs, checkpoints and the manuscript live. Point MYZYRVERSE_WORKSPACE at
# another folder to experiment (e.g. with FAKE_LLM) without touching the real universe.
WORKSPACE = Path(os.environ.get("MYZYRVERSE_WORKSPACE") or ROOT).expanduser().resolve()

LORE_DIR = WORKSPACE / "lore"
PREHISTORY_DIR = LORE_DIR / "prehistory"
SOURCES_DIR = LORE_DIR / "sources"
OPEN_QUESTIONS_FILE = LORE_DIR / "open_questions.json"
EVENTS_FILE = LORE_DIR / "events.json"
HOOKS_FILE = LORE_DIR / "hooks.json"
TIMELINES_FILE = LORE_DIR / "timelines.json"
RUNS_DIR = WORKSPACE / "runs"
MANUSCRIPT_FILE = WORKSPACE / "manuscript.md"
DATA_DIR = WORKSPACE / "data"
CHECKPOINT_DB = DATA_DIR / "checkpoints.sqlite"
PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"
FRONTEND_DIST = ROOT / "frontend" / "dist"

FAKE_LLM = os.environ.get("FAKE_LLM", "").lower() in ("1", "true", "yes")

MAX_REVISIONS = int(os.environ.get("MAX_REVISIONS", "3"))

RESEARCHERS = ("antiquarian", "historian", "mythographer", "psychologist")

# Proposal volume: each researcher's list is cut to the first N, then the research editor
# keeps at most MAX_PROPOSALS across all of them for the author to review.
MAX_PROPOSALS_PER_RESEARCHER = int(os.environ.get("MAX_PROPOSALS_PER_RESEARCHER", "3"))
MAX_PROPOSALS = int(os.environ.get("MAX_PROPOSALS", "8"))

RESEARCH_TOOLS = ["WebSearch", "WebFetch", "Read", "Grep", "Glob"]

OPUS = "claude-opus-5-5"
FABLE = "claude-fable-5-1"

# model / effort / tools per node. Override any model with e.g. MODEL_WRITER=claude-opus-5-5
NODE_SETTINGS: dict[str, dict] = {
    "antiquarian": {"model": OPUS, "effort": "high", "tools": RESEARCH_TOOLS},
    "historian": {"model": OPUS, "effort": "high", "tools": RESEARCH_TOOLS},
    "mythographer": {"model": OPUS, "effort": "high", "tools": RESEARCH_TOOLS},
    "psychologist": {"model": OPUS, "effort": "high", "tools": ["Read", "Grep", "Glob"]},
    "research_editor": {"model": OPUS, "effort": "high", "tools": []},
    "weaver": {"model": OPUS, "effort": "high", "tools": []},
    "arcmaster": {"model": OPUS, "effort": "high", "tools": []},
    "loremaster": {"model": OPUS, "effort": "high", "tools": []},
    "writer": {"model": FABLE, "effort": "high", "tools": []},
    "grand_critic": {"model": OPUS, "effort": "high", "tools": []},
    "archivist": {"model": OPUS, "effort": "high", "tools": []},
    "designer": {"model": OPUS, "effort": "high", "tools": []},
    # The command bar's agent. The only node that may write, and only through runner's write_guard;
    # no web tools, since it reads web-derived research text while it can edit files.
    "commander": {"model": OPUS, "effort": "medium", "tools": ["Read", "Grep", "Glob", "Edit", "Write"]},
}
for _name, _s in NODE_SETTINGS.items():
    _s["model"] = os.environ.get(f"MODEL_{_name.upper()}", _s["model"])
    _s["effort"] = os.environ.get(f"EFFORT_{_name.upper()}", _s["effort"])

# Models a run may pick per node (the control deck's dropdowns). NODE_SETTINGS stays the default.
MODELS: list[dict] = [
    {"id": OPUS, "label": "Opus 5.5"},
    {"id": FABLE, "label": "Fable 5.1"},
    {"id": "claude-sonnet-5-5", "label": "Sonnet 5.5"},
    {"id": "claude-haiku-5-5", "label": "Haiku 5.5"},
]


def allowed_models() -> set[str]:
    """The listed models plus whatever a MODEL_<NODE> override set as a default."""
    return {m["id"] for m in MODELS} | {s["model"] for s in NODE_SETTINGS.values()}
