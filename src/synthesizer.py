"""Monthly synthesis across all weekly reports.

Reads every weekly JSON in the reports directory, aggregates them into a
portfolio view, and asks the LLM for cross-project TRENDS, emerging RISKS, and
executive RECOMMENDATIONS. The aggregation (counts, factor tallies, trend
direction) is deterministic; only the narrative insight is LLM-generated, with
a deterministic fallback.
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from .llm import LLMClient

_ORDER = {"UNKNOWN": -1, "GREEN": 0, "AMBER": 1, "RED": 2}


def load_reports(reports_dir: str | Path = "reports") -> list[dict]:
    reports = []
    for p in sorted(Path(reports_dir).glob("*.json")):
        try:
            reports.append(json.loads(p.read_text()))
        except Exception:
            continue
    return reports


def _latest_per_project(reports: list[dict]) -> dict[str, dict]:
    """Keep the newest report per project (by as_of)."""
    latest: dict[str, dict] = {}
    for r in reports:
        name = r["project_name"]
        if name not in latest or r["as_of"] > latest[name]["as_of"]:
            latest[name] = r
    return latest


def _trend_per_project(reports: list[dict]) -> dict[str, list[tuple[str, str]]]:
    """History of (as_of, rag) per project, sorted in time."""
    hist = defaultdict(list)
    for r in reports:
        hist[r["project_name"]].append((r["as_of"], r["rag"]))
    for name in hist:
        hist[name].sort()
    return dict(hist)


def aggregate(reports: list[dict]) -> dict:
    """Deterministic portfolio roll-up used by both the deck and the LLM."""
    latest = _latest_per_project(reports)
    trends = _trend_per_project(reports)

    rag_counts = {"GREEN": 0, "AMBER": 0, "RED": 0, "UNKNOWN": 0}
    factor_flags = defaultdict(lambda: {"GREEN": 0, "AMBER": 0, "RED": 0})
    all_blockers, worst = [], []

    for name, r in latest.items():
        rag_counts[r["rag"]] = rag_counts.get(r["rag"], 0) + 1
        for fname, f in r["factors"].items():
            if f["available"] and f["label"] in factor_flags[fname]:
                factor_flags[fname][f["label"]] += 1
        all_blockers += [(name, b) for b in r["narrative"]["blockers"]]
        worst.append((name, r["rag"], r["risk_score"]))

    # Direction of travel per project (first vs last status).
    directions = {}
    for name, hist in trends.items():
        first_rag, last_rag = hist[0][1], hist[-1][1]
        rated = first_rag != "UNKNOWN" and last_rag != "UNKNOWN"
        if len(hist) >= 2 and rated and first_rag != last_rag:
            first, last = _ORDER[first_rag], _ORDER[last_rag]
            directions[name] = ("deteriorating" if last > first else "improving")
        else:
            directions[name] = "stable"

    # Factors most often flagged Amber/Red across the portfolio.
    hotspots = sorted(
        ((f, v["AMBER"] + v["RED"]) for f, v in factor_flags.items()),
        key=lambda x: x[1], reverse=True)

    worst.sort(key=lambda x: (-_ORDER[x[1]], -x[2]))

    return {
        "n_projects": len(latest),
        "rag_counts": rag_counts,
        "factor_flags": dict(factor_flags),
        "hotspots": hotspots,
        "blockers": all_blockers,
        "directions": directions,
        "trends": trends,
        "worst_first": worst,
        "latest": latest,
        "as_of": max((r["as_of"] for r in latest.values()), default=""),
    }


def _fallback_synthesis(agg: dict) -> dict:
    rc = agg["rag_counts"]
    top_factor = agg["hotspots"][0][0].replace("_", " ") if agg["hotspots"] else "schedule"
    unknown = rc.get("UNKNOWN", 0)
    unk = f", {unknown} Insufficient-data" if unknown else ""
    trends = [f"Portfolio of {agg['n_projects']} projects: "
              f"{rc['RED']} Red, {rc['AMBER']} Amber, {rc['GREEN']} Green{unk}.",
              f"'{top_factor}' is the most widely flagged risk factor across projects.",
              f"{sum(1 for d in agg['directions'].values() if d=='deteriorating')} "
              f"project(s) are trending worse."]
    risks = [f"{name}: {b}" for name, b in agg["blockers"][:5]] or \
            ["No blockers captured in the weekly reports."]
    recs = ["Prioritise recovery plans for Red/Amber projects with overdue milestones.",
            f"Address the recurring '{top_factor}' issue at portfolio level.",
            "Escalate unresolved cross-project blockers to stakeholders."]
    return {"trends": trends, "risks": risks, "recommendations": recs,
            "headline": f"{rc['RED']} Red / {rc['AMBER']} Amber / {rc['GREEN']} "
                        f"Green across {agg['n_projects']} projects"}


def synthesize(reports: list[dict], llm: LLMClient | None = None) -> dict:
    """Return {'trends','risks','recommendations','headline', 'aggregate', ...}."""
    agg = aggregate(reports)
    llm = llm or LLMClient()
    fallback = _fallback_synthesis(agg)

    if llm.available:
        facts = {
            "as_of": agg["as_of"],
            "n_projects": agg["n_projects"],
            "rag_counts": agg["rag_counts"],
            "direction_of_travel": agg["directions"],
            "risk_factor_hotspots": agg["hotspots"],
            "top_blockers": [f"{n}: {b}" for n, b in agg["blockers"][:10]],
            "projects": {n: {"rag": r["rag"], "risk": r["risk_score"],
                             "top_evidence": [f["evidence"] for f in r["factors"].values()
                                              if f["available"] and f["score"]][:3]}
                         for n, r in agg["latest"].items()},
        }
        prompt = (
            "You are preparing a monthly executive portfolio review for a VP. "
            "Using the aggregated data below, produce STRICT JSON:\n"
            "{\n"
            '  "headline": "one punchy sentence summarising portfolio health",\n'
            '  "trends": ["3-4 CROSS-project trends, not per-project summaries"],\n'
            '  "risks": ["3-4 emerging risks, most material first"],\n'
            '  "recommendations": ["3-4 specific, actionable exec recommendations"]\n'
            "}\n"
            "Focus on patterns ACROSS projects (shared root causes, common "
            "failing factors, direction of travel).\n"
            "CRITICAL — accuracy rules:\n"
            "- Do NOT state specific task counts, milestone counts, or exact "
            "integers. Describe magnitude qualitatively (e.g. 'both projects', "
            "'over 10% of tasks', 'the majority').\n"
            "- Only reference a number if it appears verbatim in DATA. Never "
            "invent or paraphrase figures.\n"
            "- Ground every statement in DATA; do not speculate. No markdown.\n\n"
            f"DATA:\n{json.dumps(facts, indent=2)}"
        )
        data = llm.complete_json(prompt, fallback=fallback)
        # Validate shape; fall back field-by-field.
        result = {
            "headline": data.get("headline") or fallback["headline"],
            "trends": _as_list(data.get("trends")) or fallback["trends"],
            "risks": _as_list(data.get("risks")) or fallback["risks"],
            "recommendations": _as_list(data.get("recommendations"))
                               or fallback["recommendations"],
            "llm_used": True,
        }
    else:
        result = {**fallback, "llm_used": False}

    result["aggregate"] = agg
    result["llm_model"] = llm.status.model if llm.available else "deterministic-fallback"
    result["generated_at"] = datetime.now().isoformat(timespec="seconds")
    return result


def _as_list(v) -> list[str]:
    if isinstance(v, list):
        return [str(x) for x in v if str(x).strip()]
    if isinstance(v, str) and v.strip():
        return [v]
    return []
