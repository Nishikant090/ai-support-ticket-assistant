"""Central configuration: paths, environment settings and tunable thresholds.

All thresholds live here so they are easy to find, explain and tune.
They were tuned with leave-one-out runs on the past tickets
(`python -m solution devtest`), not on the practice tickets.
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
MODULES_DIR = DATA_DIR / "modules"
DEFAULT_TICKETS = DATA_DIR / "tickets" / "past_tickets.json"
INDEX_DIR = ROOT / "index"
INDEX_FILE = INDEX_DIR / "kb_index.json"

MODULES = ["finance", "inventory", "sales", "procurement", "hr_payroll"]
ALL_MODULES = MODULES + ["other"]


def _load_dotenv() -> None:
    """Tiny .env reader (no dependency). Existing environment variables win."""
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()

# --- Optional LLM layer -------------------------------------------------------
# Off by default: the system is fully deterministic and costs $0 per ticket.
USE_LLM = os.environ.get("USE_LLM", "0").strip().lower() in ("1", "true", "yes")
LLM_MODEL = os.environ.get("LLM_MODEL", "claude-opus-5-5")
LLM_TIMEOUT_S = float(os.environ.get("LLM_TIMEOUT_S", "10"))
CANDIDATE_NAME = os.environ.get("CANDIDATE_NAME", "")

# USD per 1M tokens (input, output). Used only for telemetry cost_usd.
LLM_PRICES = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}

# --- Retrieval ------------------------------------------------------------------
BM25_K1 = 1.4
BM25_B = 0.6
TOP_K = 5                    # candidates kept per source type
FULL_EVIDENCE_TERMS = 8     # distinct query terms needed for full-strength matching
CODE_MATCH_BONUS = 0.45      # added to relevance when an error code matches exactly
NEGATION_PENALTY = 0.55      # relevance multiplier per conflicting negated term
RELEVANT_MIN = 0.30          # ~70th percentile of leave-one-out top relevance: weaker sources are not cited
ANSWER_MIN = 0.36            # ~85th percentile of leave-one-out top relevance: below this we say "no documented answer"
SECONDARY_RATIO = 0.70       # extra sources must be within this ratio of the best one
MAX_CITATIONS = 3

# --- Decisions ------------------------------------------------------------------
TECH_THRESHOLD = 0.5         # technical score needed to route to a developer
VAGUE_MIN_INFORMATIVE = 6    # fewer distinct informative words than this -> vague ticket
