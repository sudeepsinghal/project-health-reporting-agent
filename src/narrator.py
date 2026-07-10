"""Turns the deterministic RAGResult into human-facing narrative.

Two LLM jobs, both optional (deterministic fallbacks always exist):
  1. read_comments(): extract blockers + stakeholder sentiment from free text.
  2. write_reasoning(): a plain-English paragraph explaining the RAG status.

The LLM is given the ALREADY-DECIDED colour and factor facts. It explains and
summarises; it does not decide. This keeps the verdict deterministic while the
prose stays readable.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from .llm import LLMClient
from .parser import ProjectData
from .rag_engine import RAGResult

_SYS = ("You are a delivery/PMO analyst writing crisp, factual status updates "
        "for executives. Be concise and specific. Never invent numbers.")


@dataclass
class Narrative:
    reasoning: str
    sentiment: str                 # positive / neutral / negative / unknown
    blockers: list[str] = field(default_factory=list)
    llm_used: bool = False


def _fallback_blockers(project: ProjectData) -> list[str]:
    """Deterministic blocker list from structured flags + status comments."""
    out = []
    t = project.tasks
    for _, row in t[t["on_hold"].fillna(False) | t["at_risk"].fillna(False)].iterrows():
        tag = "On-Hold" if row["on_hold"] else "At-Risk"
        out.append(f"[{tag}] {row['task_name']}")
    for _, row in t[t["status_comment"].notna()].iterrows():
        sc = row["status_comment"]
        if any(w in sc.lower() for w in ("pending", "block", "delay", "risk",
                                         "impact", "hold", "waiting")):
            out.append(f"{row['task_name']}: {sc}")
    return out[:8]


def read_comments(project: ProjectData, llm: LLMClient) -> tuple[list[str], str, bool]:
    """Return (blockers, sentiment, llm_used)."""
    notes = [c["text"] for c in project.comments]
    # Include a few salient status comments as extra signal.
    notes += [f"{r['task_name']}: {r['status_comment']}"
              for _, r in project.tasks[project.tasks["status_comment"].notna()]
              .head(15).iterrows()]

    fallback_blk = _fallback_blockers(project)
    if not notes:
        return fallback_blk, "unknown", False
    if not llm.available:
        return fallback_blk, "unknown", False

    prompt = (
        "Below are free-text project notes and status comments. Extract:\n"
        "1. `blockers`: concrete blockers/risks/dependencies mentioned "
        "(short phrases, max 6).\n"
        "2. `sentiment`: overall stakeholder tone — one of "
        "'positive','neutral','negative'.\n\n"
        "Return strict JSON: {\"blockers\": [..], \"sentiment\": \"..\"}.\n\n"
        "NOTES:\n" + "\n".join(f"- {n}" for n in notes[:40])
    )
    data = llm.complete_json(prompt, system=_SYS,
                             fallback={"blockers": fallback_blk, "sentiment": "unknown"})
    blockers = data.get("blockers") or fallback_blk
    if isinstance(blockers, str):
        blockers = [blockers]
    sentiment = str(data.get("sentiment", "unknown")).lower()
    if sentiment not in {"positive", "neutral", "negative"}:
        sentiment = "unknown"
    return blockers[:6], sentiment, True


def _fallback_reasoning(result: RAGResult, blockers: list[str], sentiment: str) -> str:
    drivers = sorted(
        [f for f in result.factors.values() if f.available and f.score],
        key=lambda f: f.score, reverse=True)
    lead = (f"{result.project_name} is rated {result.rag} "
            f"(risk {result.risk_score:.2f}, {result.confidence} confidence).")
    if drivers:
        pieces = "; ".join(f"{f.name.replace('_', ' ')} is {f.label} ({f.evidence})"
                           for f in drivers[:3])
        body = f" The status is driven by: {pieces}."
    else:
        body = " No adverse signals were detected in the available data."
    ovr = (" " + " ".join(result.overrides_applied)) if result.overrides_applied else ""
    blk = f" Open blockers: {', '.join(blockers[:3])}." if blockers else ""
    return lead + body + ovr + blk


def write_reasoning(result: RAGResult, blockers: list[str], sentiment: str,
                    llm: LLMClient) -> tuple[str, bool]:
    fallback = _fallback_reasoning(result, blockers, sentiment)
    if not llm.available:
        return fallback, False

    facts = {
        "project": result.project_name,
        "rag_status": result.rag,
        "risk_score": round(result.risk_score, 2),
        "confidence": result.confidence,
        "as_of": result.as_of.strftime("%d %b %Y"),
        "factors": {n: {"status": f.label, "evidence": f.evidence}
                    for n, f in result.factors.items() if f.available},
        "guardrail_overrides": result.overrides_applied,
        "blockers": blockers,
        "stakeholder_sentiment": sentiment,
        "reported_schedule_health": result.reported_status,
    }
    prompt = (
        "Write a 4-6 sentence plain-English explanation of THIS project's health "
        "for an executive. Rules:\n"
        f"- The RAG status is already decided as {result.rag}. Explain WHY using "
        "the evidence; do not change or second-guess the colour.\n"
        "- Reference the specific numbers in the evidence.\n"
        "- If reported_schedule_health differs from rag_status, note it briefly "
        "(our status is holistic; theirs is schedule-only).\n"
        "- End with the single most important action to take.\n"
        "- No preamble, no bullet points, no markdown headers.\n\n"
        f"FACTS:\n{json.dumps(facts, indent=2)}"
    )
    out = llm.complete(prompt, system=_SYS, fallback=fallback)
    return (out or fallback), True


def build_narrative(project: ProjectData, result: RAGResult,
                    llm: LLMClient) -> Narrative:
    if result.rag == "UNKNOWN":
        n = project.data_quality.get("n_tasks", len(project.tasks))
        reasoning = (
            f"{result.project_name} cannot be rated: only "
            f"{result.coverage:.0%} of the health signals could be computed "
            f"from the supplied plan ({n} task rows parsed), below the minimum "
            "needed for a reliable RAG status. This usually means the file is "
            "empty, on an unexpected sheet, or missing key columns (dates, "
            "status, baselines). Provide a completed project plan to enable "
            "scoring.")
        blockers, sentiment, used = read_comments(project, llm)
        return Narrative(reasoning=reasoning, sentiment=sentiment,
                         blockers=blockers, llm_used=used)

    blockers, sentiment, used1 = read_comments(project, llm)
    reasoning, used2 = write_reasoning(result, blockers, sentiment, llm)
    return Narrative(reasoning=reasoning, sentiment=sentiment,
                     blockers=blockers, llm_used=used1 or used2)
