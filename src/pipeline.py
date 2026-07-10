"""Orchestrates a single project's weekly run and writes the outputs.

    load -> score (deterministic) -> narrate (LLM prose) -> write JSON + Markdown

The JSON is the machine-readable record that feeds the monthly synthesis; the
Markdown is the human-readable weekly deliverable.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from .llm import LLMClient
from .narrator import build_narrative
from .parser import load_project
from .rag_engine import score_project

_BADGE = {"GREEN": "🟢", "AMBER": "🟡", "RED": "🔴", "UNKNOWN": "⚪"}


def run_project(path: str | Path, as_of: datetime | None = None,
                out_dir: str | Path = "reports",
                llm: LLMClient | None = None) -> dict:
    """Run the full weekly report for one project. Returns the report dict and
    writes <slug>_<date>.json and .md into out_dir."""
    project = load_project(path)
    result = score_project(project, as_of=as_of)
    llm = llm or LLMClient()
    narrative = build_narrative(project, result, llm)

    report = result.to_dict()
    report["narrative"] = {
        "reasoning": narrative.reasoning,
        "sentiment": narrative.sentiment,
        "blockers": narrative.blockers,
        "llm_used": narrative.llm_used,
        "llm_model": llm.status.model if llm.available else "deterministic-fallback",
    }
    report["data_quality"] = project.data_quality
    report["generated_at"] = datetime.now().isoformat(timespec="seconds")

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = _slug(project.name)
    stamp = result.as_of.strftime("%Y-%m-%d")
    (out_dir / f"{slug}_{stamp}.json").write_text(json.dumps(report, indent=2))
    (out_dir / f"{slug}_{stamp}.md").write_text(render_markdown(report))
    return report


def _slug(name: str) -> str:
    return "".join(c if c.isalnum() else "_" for c in name).strip("_")[:40]


def render_markdown(report: dict) -> str:
    r = report
    badge = _BADGE.get(r["rag"], "")
    if r["rag"] == "UNKNOWN":
        status_line = (f"**Status:** {badge} **INSUFFICIENT DATA**  |  "
                       f"Only {r['coverage']:.0%} of health signals computable "
                       f"(minimum not met).")
    else:
        status_line = (f"**RAG status:** {badge} **{r['rag']}**  |  "
                       f"**Risk score:** {r['risk_score']:.2f}/1.00  |  "
                       f"**Confidence:** {r['confidence']} "
                       f"({r['coverage']:.0%} data coverage)")
    lines = [
        f"# {badge} Weekly Project Health — {r['project_name']}",
        "",
        status_line,
        f"**As of:** {r['as_of']}  |  "
        f"**Plan's own Schedule Health:** {r.get('reported_status') or 'n/a'}",
        "",
        "## Why this status",
        r["narrative"]["reasoning"],
        "",
    ]
    if r["overrides_applied"]:
        lines += ["> **Guardrails applied:** " + " ".join(r["overrides_applied"]), ""]

    lines += ["## Factor breakdown", "",
              "| Factor | Status | Weight | Evidence |",
              "|---|---|---|---|"]
    for name, f in r["factors"].items():
        label = f["label"] if f["available"] else "N/A (no data)"
        lines.append(f"| {name.replace('_', ' ').title()} | {label} | "
                     f"{f['weight']:.0%} | {f['evidence']} |")
    lines.append("")

    blk = r["narrative"]["blockers"]
    if blk:
        lines += ["## Open blockers & risks",
                  *[f"- {b}" for b in blk], ""]
    lines += [f"**Stakeholder sentiment:** {r['narrative']['sentiment']}", ""]

    dq = r["data_quality"]
    lines += ["## Data quality",
              f"- Tasks parsed: {dq['n_tasks']}  |  Comments: {dq['n_comments']}",
              f"- Missing columns: {', '.join(dq['columns_missing']) or 'none'}",
              ""]
    fill = dq.get("column_fill", {})
    if fill:
        sparse = [f"{k} ({v['filled']}/{v['total']})" for k, v in fill.items()
                  if v["filled"] < v["total"]]
        if sparse:
            lines.append("- Partially-filled fields: " + ", ".join(sparse))
    lines += ["",
              f"_Generated {r['generated_at']} · reasoning by "
              f"{r['narrative']['llm_model']} · scoring is deterministic._"]
    return "\n".join(lines)
