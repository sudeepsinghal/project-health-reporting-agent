"""Deterministic RAG scoring.

Combines the five FactorResults into one colour via a weighted average, then
applies hard guardrail overrides. This function is pure: identical signals in
=> identical RAGResult out, every run. No LLM, no clock, no randomness.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from . import config
from .parser import ProjectData
from .signals import FactorResult, compute_signals

_COLOR_ORDER = {"GREEN": 0, "AMBER": 1, "RED": 2}
_ORDER_COLOR = {v: k for k, v in _COLOR_ORDER.items()}


@dataclass
class RAGResult:
    project_name: str
    source_file: str
    as_of: datetime
    rag: str                       # GREEN / AMBER / RED
    risk_score: float              # 0..1 (higher = worse)
    confidence: str                # high / medium / low
    coverage: float                # share of factor weight computed
    factors: dict[str, FactorResult]
    overrides_applied: list[str]
    reported_status: str | None    # the plan's own Schedule Health, for compare
    meta: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "project_name": self.project_name,
            "source_file": self.source_file,
            "as_of": self.as_of.strftime("%Y-%m-%d"),
            "rag": self.rag,
            "risk_score": round(self.risk_score, 4),
            "confidence": self.confidence,
            "coverage": round(self.coverage, 3),
            "reported_status": self.reported_status,
            "overrides_applied": self.overrides_applied,
            "factors": {
                name: {
                    "score": f.score,
                    "label": f.label,
                    "available": f.available,
                    "weight": config.FACTOR_WEIGHTS[name],
                    "metric": f.metric,
                    "evidence": f.evidence,
                    "facts": f.facts,
                }
                for name, f in self.factors.items()
            },
        }


def _band_to_color(risk: float) -> str:
    for color, (lo, hi) in config.RAG_BANDS.items():
        if lo <= risk < hi:
            return color
    return "RED"


def _confidence(coverage: float) -> str:
    if coverage >= config.CONFIDENCE_BANDS["high"]:
        return "high"
    if coverage >= config.CONFIDENCE_BANDS["medium"]:
        return "medium"
    return "low"


def score_project(project: ProjectData, as_of: datetime | None = None) -> RAGResult:
    factors, as_of = compute_signals(project, as_of)

    # Weighted average over AVAILABLE factors only, then re-normalise weights.
    total_weight = sum(config.FACTOR_WEIGHTS[n] for n, f in factors.items()
                       if f.available and f.score is not None)
    weighted = sum(config.FACTOR_WEIGHTS[n] * f.score
                   for n, f in factors.items()
                   if f.available and f.score is not None)
    all_weight = sum(config.FACTOR_WEIGHTS.values())

    if total_weight == 0:
        risk = 0.0
        base_color = "GREEN"
    else:
        risk = weighted / (total_weight * 2)  # normalise to 0..1
        base_color = _band_to_color(risk)

    coverage = total_weight / all_weight

    # ---------------- Insufficient data -> UNKNOWN ----------------------- #
    # Too little of the plan is scoreable to assign a colour honestly. We say
    # so explicitly rather than defaulting to a misleading Green.
    if coverage < config.MIN_COVERAGE_FOR_RATING:
        return RAGResult(
            project_name=project.name,
            source_file=project.source_file,
            as_of=as_of,
            rag="UNKNOWN",
            risk_score=risk,
            confidence="insufficient",
            coverage=coverage,
            factors=factors,
            overrides_applied=[],
            reported_status=project.meta.get("schedule_health_reported"),
            meta=project.meta,
        )

    confidence = _confidence(coverage)

    # ---------------- Guardrail overrides (deterministic) ---------------- #
    color = base_color
    overrides: list[str] = []

    prog = factors.get("progress_vs_plan")
    if (prog and prog.available and prog.metric is not None
            and prog.metric >= config.FORCE_RED_PROGRESS_DELTA):
        if _COLOR_ORDER["RED"] > _COLOR_ORDER[color]:
            overrides.append(
                f"Forced RED: {prog.metric:.0%} behind plan "
                f"(>= {config.FORCE_RED_PROGRESS_DELTA:.0%} threshold).")
        color = "RED"

    if config.FLOOR_AMBER_ON_OVERDUE_CRITICAL_MILESTONE:
        ms = factors.get("milestone_health")
        if (ms and ms.available and ms.facts.get("overdue_milestones", 0) >= 1
                and _COLOR_ORDER[color] < _COLOR_ORDER["AMBER"]):
            overrides.append(
                "Floored to AMBER: at least one overdue key milestone "
                "(cannot be Green).")
            color = "AMBER"

    return RAGResult(
        project_name=project.name,
        source_file=project.source_file,
        as_of=as_of,
        rag=color,
        risk_score=risk,
        confidence=confidence,
        coverage=coverage,
        factors=factors,
        overrides_applied=overrides,
        reported_status=project.meta.get("schedule_health_reported"),
        meta=project.meta,
    )
