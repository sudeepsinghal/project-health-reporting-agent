"""Compute the five RAG factors from a ProjectData.

Each factor returns a `FactorResult` with:
  - score:      0 (Green) / 1 (Amber) / 2 (Red), or None if not computable
  - available:  whether the data supported computing it
  - metric:     the raw computed number (for transparency)
  - evidence:   a short, human-readable justification + supporting facts

The functions here are pure and deterministic: same ProjectData + same as_of
date always yields the same numbers. No LLM, no randomness.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

import pandas as pd

from . import config
from .parser import ProjectData

# Task statuses that are "done" or "not real work" and excluded from "active".
_DONE = {"completed", "complete", "done"}
_NA = {"not applicable", "n/a", "cancelled"}


@dataclass
class FactorResult:
    name: str
    score: int | None          # 0/1/2 or None
    available: bool
    metric: float | None
    label: str                 # GREEN / AMBER / RED / N/A
    evidence: str
    facts: dict = field(default_factory=dict)


def _band(value: float, thresholds: dict) -> int:
    """Map a metric to 0/1/2 given {'amber_below', 'red_below'}."""
    if value <= thresholds["amber_below"]:
        return 0
    if value <= thresholds["red_below"]:
        return 1
    return 2


_LABELS = {0: "GREEN", 1: "AMBER", 2: "RED", None: "N/A"}


def _resolve_as_of(project: ProjectData, as_of: datetime | None) -> datetime:
    if as_of:
        return as_of
    if project.meta.get("as_of"):
        return project.meta["as_of"]
    # Last resort: latest known date in the plan.
    dates = pd.concat([project.tasks["end_date"], project.tasks["start_date"]]).dropna()
    return dates.max() if len(dates) else datetime.now()


def _active_mask(tasks: pd.DataFrame) -> pd.Series:
    """Active = has real work outstanding: not completed, not N/A, has started
    or was due (i.e. not purely future not-started with no signal)."""
    status = tasks["status"].fillna("")
    done = status.isin(_DONE) | tasks["not_applicable"].fillna(False)
    na = status.isin(_NA)
    return ~(done | na)


# --------------------------------------------------------------------------- #
# Factor 1: schedule slippage
# --------------------------------------------------------------------------- #
def factor_schedule_slippage(project, as_of) -> FactorResult:
    t = project.tasks
    active = _active_mask(t)
    has_end = t["end_date"].notna()
    considered = t[active & has_end]
    if len(considered) == 0:
        return FactorResult("schedule_slippage", None, False, None, "N/A",
                            "No active tasks with end dates to assess slippage.")
    overdue = considered[considered["end_date"] < as_of]
    ratio = len(overdue) / len(considered)
    score = _band(ratio, config.SCHEDULE_SLIPPAGE)
    # Corroborate with baseline variance where present (evidence only).
    var = considered["variance_days"].dropna()
    behind = var[var < 0]
    ev = (f"{len(overdue)} of {len(considered)} active tasks ({ratio:.0%}) are "
          f"past their finish date as of {as_of:%d %b %Y}.")
    if len(behind):
        ev += f" {len(behind)} tasks carry negative baseline variance."
    return FactorResult("schedule_slippage", score, True, ratio, _LABELS[score], ev,
                        {"overdue": int(len(overdue)), "active": int(len(considered)),
                         "overdue_ratio": round(ratio, 3)})


# --------------------------------------------------------------------------- #
# Factor 2: progress vs plan (schedule-based earned-value proxy)
# --------------------------------------------------------------------------- #
def factor_progress_vs_plan(project, as_of) -> FactorResult:
    start = project.meta.get("project_start")
    end = project.meta.get("project_end")
    actual = project.meta.get("pct_complete")
    # Fall back to task-derived values if summary is missing.
    if actual is None and len(project.tasks):
        pc = project.tasks["pct_complete"].dropna()
        actual = float(pc.mean()) if len(pc) else None
    if start is None or end is None or actual is None or end <= start:
        return FactorResult("progress_vs_plan", None, False, None, "N/A",
                            "Missing project start/end or %-complete; cannot "
                            "compare progress to schedule.")
    elapsed = (as_of - start).days / (end - start).days
    elapsed = min(max(elapsed, 0.0), 1.0)
    delta = elapsed - actual  # positive == behind plan
    score = _band(delta, config.PROGRESS_VS_PLAN)
    ev = (f"Timeline is {elapsed:.0%} elapsed but work is {actual:.0%} complete "
          f"— {abs(delta):.0%} {'behind' if delta > 0 else 'ahead of'} plan.")
    return FactorResult("progress_vs_plan", score, True, delta, _LABELS[score], ev,
                        {"elapsed": round(elapsed, 3), "actual": round(actual, 3),
                         "delta": round(delta, 3)})


# --------------------------------------------------------------------------- #
# Factor 3: milestone health
# --------------------------------------------------------------------------- #
def _milestone_mask(t: pd.DataFrame) -> tuple[pd.Series, str]:
    """Prefer explicit Phase/Milestone rows; fall back to critical tasks."""
    if t["phase_milestone"].notna().any():
        return t["phase_milestone"].notna(), "phase/milestone rows"
    if t["critical"].any():
        return t["critical"].fillna(False), "critical-path tasks (no milestone column)"
    return pd.Series(False, index=t.index), "none"


def factor_milestone_health(project, as_of) -> FactorResult:
    t = project.tasks
    mask, basis = _milestone_mask(t)
    milestones = t[mask]
    if len(milestones) == 0:
        return FactorResult("milestone_health", None, False, None, "N/A",
                            "No milestone or critical-task markers available.")
    active = _active_mask(milestones)
    overdue = milestones[active & milestones["end_date"].notna()
                         & (milestones["end_date"] < as_of)]
    count = int(len(overdue))
    score = _band(count, config.MILESTONE_HEALTH)
    ev = (f"{count} of {len(milestones)} key milestones ({basis}) are overdue "
          f"and incomplete.")
    return FactorResult("milestone_health", score, True, float(count), _LABELS[score],
                        ev, {"overdue_milestones": count,
                             "total_milestones": int(len(milestones)), "basis": basis})


# --------------------------------------------------------------------------- #
# Factor 4: blockers
# --------------------------------------------------------------------------- #
def factor_blockers(project, as_of) -> FactorResult:
    t = project.tasks
    active = _active_mask(t)
    status = t["status"].fillna("")
    blocked = active & (t["on_hold"].fillna(False)
                        | t["at_risk"].fillna(False)
                        | status.eq("on hold"))
    count = int(blocked.sum())
    # Only score this factor when the source actually carries blocker signals.
    # If the On-Hold / At-Risk columns are entirely empty we treat blockers as
    # UNKNOWN (excluded, lowering confidence) rather than assuming zero — absent
    # data must never be rewarded as good news.
    flags_present = bool(t["on_hold"].any() or t["at_risk"].any()
                         or status.eq("on hold").any())
    if not flags_present:
        return FactorResult("blockers", None, False, None, "N/A",
                            "No On-Hold/At-Risk data recorded in this plan; "
                            "blocker risk is unknown (excluded from score).")
    score = _band(count, config.BLOCKERS)
    ev = f"{count} active task(s) flagged On-Hold or At-Risk."
    return FactorResult("blockers", score, True, float(count), _LABELS[score], ev,
                        {"blocked_tasks": count, "flags_present": flags_present})


# --------------------------------------------------------------------------- #
# Factor 5: critical-path health
# --------------------------------------------------------------------------- #
def factor_critical_path(project, as_of) -> FactorResult:
    t = project.tasks
    if not t["critical"].any() and not t["total_float"].notna().any():
        return FactorResult("critical_path", None, False, None, "N/A",
                            "No critical-path or float data available.")
    active = _active_mask(t)
    crit = t["critical"].fillna(False)
    overdue = active & crit & t["end_date"].notna() & (t["end_date"] < as_of)
    neg_float = active & (t["total_float"].fillna(0) < 0)
    count = int((overdue | neg_float).sum())
    score = _band(count, config.CRITICAL_PATH)
    ev = (f"{count} critical-path task(s) are overdue or have negative float.")
    return FactorResult("critical_path", score, True, float(count), _LABELS[score], ev,
                        {"critical_at_risk": count,
                         "total_critical": int(crit.sum())})


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #
_FACTOR_FUNCS = {
    "schedule_slippage": factor_schedule_slippage,
    "progress_vs_plan": factor_progress_vs_plan,
    "milestone_health": factor_milestone_health,
    "blockers": factor_blockers,
    "critical_path": factor_critical_path,
}


def _coerce_types(project: ProjectData) -> ProjectData:
    """Defensively normalise column dtypes so factor math never crashes on a
    stray string. Operates on a copy to keep scoring a pure function."""
    t = project.tasks.copy()
    for col in ("start_date", "end_date", "baseline_finish"):
        if col in t:
            t[col] = pd.to_datetime(t[col], errors="coerce")
    for col in ("pct_complete", "total_float", "variance_days"):
        if col in t:
            t[col] = pd.to_numeric(t[col], errors="coerce")
    for col in ("at_risk", "on_hold", "not_applicable", "critical"):
        if col in t:
            t[col] = t[col].fillna(False).astype(bool)
    return ProjectData(project.name, project.source_file, project.meta, t,
                       project.comments, project.data_quality)


def compute_signals(project: ProjectData, as_of: datetime | None = None
                    ) -> tuple[dict[str, FactorResult], datetime]:
    project = _coerce_types(project)
    as_of = _resolve_as_of(project, as_of)
    return {name: fn(project, as_of) for name, fn in _FACTOR_FUNCS.items()}, as_of
