"""Central configuration: all RAG weights, thresholds, and model settings.

Everything that governs the RAG verdict lives here so the methodology doc,
the code, and the reviewer all read from one source of truth. Change a number
here and the whole system stays consistent.
"""
from __future__ import annotations

# --------------------------------------------------------------------------- #
# RAG scoring factors
#
# Each factor is scored 0 (Green) / 1 (Amber) / 2 (Red) by src/signals.py.
# The overall risk is the weight-averaged factor score, normalised to [0, 1]:
#
#     risk = sum(weight_i * score_i) / sum(weight_i * 2)   over AVAILABLE factors
#
# Factors that cannot be computed (missing data) are dropped and the remaining
# weights are re-normalised, so a sparse project is still scored fairly.
# --------------------------------------------------------------------------- #
FACTOR_WEIGHTS: dict[str, float] = {
    "schedule_slippage": 0.30,   # active tasks overdue vs their finish date
    "progress_vs_plan": 0.25,    # expected %-complete (time elapsed) vs actual
    "milestone_health": 0.20,    # key milestones overdue and incomplete
    "blockers": 0.15,            # On-Hold / At-Risk flagged tasks
    "critical_path": 0.10,       # critical tasks overdue or with negative float
}

# Overall risk -> colour. risk in [0, 1]; higher risk is worse.
RAG_BANDS: dict[str, tuple[float, float]] = {
    "GREEN": (0.00, 0.25),   # risk < 0.25
    "AMBER": (0.25, 0.55),   # 0.25 <= risk <= 0.55
    "RED":   (0.55, 1.01),   # risk > 0.55
}

# --------------------------------------------------------------------------- #
# Per-factor thresholds. Each maps a computed metric to a 0/1/2 sub-score.
# Read as: value <= amber_below -> Green; <= red_below -> Amber; else -> Red.
# --------------------------------------------------------------------------- #
# Factor 1: fraction of active (started, not complete) tasks that are overdue.
SCHEDULE_SLIPPAGE = {"amber_below": 0.05, "red_below": 0.15}

# Factor 2: expected %-complete minus actual %-complete (positive == behind).
PROGRESS_VS_PLAN = {"amber_below": 0.05, "red_below": 0.15}

# Factor 3: count of key milestones that are overdue and not complete.
MILESTONE_HEALTH = {"amber_below": 0, "red_below": 1}  # 0 -> G, 1 -> A, >=2 -> R

# Factor 4: count of active blocked/at-risk tasks.
BLOCKERS = {"amber_below": 0, "red_below": 2}  # 0 -> G, 1-2 -> A, >=3 -> R

# Factor 5: count of critical-path tasks overdue or with negative float.
CRITICAL_PATH = {"amber_below": 0, "red_below": 2}  # 0 -> G, 1-2 -> A, >=3 -> R

# --------------------------------------------------------------------------- #
# Guardrail overrides. Deterministic hard rules applied AFTER the weighted
# score, so a single severe signal can never be averaged away.
# --------------------------------------------------------------------------- #
# Progress this far behind plan forces RED regardless of the weighted score.
FORCE_RED_PROGRESS_DELTA = 0.25
# Any overdue critical milestone caps the best-possible colour at AMBER.
FLOOR_AMBER_ON_OVERDUE_CRITICAL_MILESTONE = True

# --------------------------------------------------------------------------- #
# Data-quality / confidence. Confidence = share of the total factor weight we
# were actually able to compute. Below the floor we down-rate confidence.
# --------------------------------------------------------------------------- #
CONFIDENCE_BANDS = {"high": 0.85, "medium": 0.60}  # coverage thresholds

# If we can compute less than this share of the total factor weight, the data
# is too thin to assign a colour honestly -> report status UNKNOWN
# ("Insufficient Data") rather than defaulting to a potentially-misleading Green.
MIN_COVERAGE_FOR_RATING = 0.30

# --------------------------------------------------------------------------- #
# Local LLM (open-source, via Ollama). The LLM never touches the numeric score;
# it only writes prose and reads free-text comments. temperature=0 for
# reproducible wording.
# --------------------------------------------------------------------------- #
LLM = {
    "model": "qwen2.5:7b",        # primary: fast + strong at extraction/prose
    "fallback_model": "llama3.1:8b",  # used if primary is not pulled
    "host": "http://localhost:11434",
    "temperature": 0.0,
    "num_predict": 400,           # cap output length (keeps latency bounded)
    "timeout_s": 200,
}

# Factors that exist in the model but are intentionally NOT scored because the
# source data lacks the columns. Documented so the gap is explicit, not hidden.
UNAVAILABLE_FACTORS = {
    "budget_burn": "No cost/budget columns in the provided plans; would be "
                   "added as a weighted factor if spend data were supplied.",
}
