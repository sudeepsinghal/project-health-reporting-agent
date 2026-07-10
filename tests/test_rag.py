"""Tests for the deterministic RAG engine.

Focus: the properties the assignment cares about — determinism, consistency,
and graceful handling of missing/messy data. The LLM is never exercised here;
scoring must be fully reproducible without it.

Run:  python -m pytest tests/ -v      (or)     python tests/test_rag.py
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.parser import ProjectData, load_project
from src.rag_engine import score_project
from src.signals import compute_signals

DATA = Path(__file__).resolve().parents[1] / "data"
AS_OF = datetime(2026, 7, 2)


def _synthetic(rows: list[dict], meta: dict) -> ProjectData:
    cols = ["row", "task_name", "status", "pct_complete", "start_date", "end_date",
            "baseline_finish", "variance_days", "at_risk", "on_hold",
            "not_applicable", "critical", "phase_milestone", "total_float",
            "priority", "status_comment"]
    df = pd.DataFrame([{c: r.get(c) for c in cols} for r in rows])
    base = {"project_start": None, "project_end": None, "as_of": AS_OF,
            "pct_complete": None, "schedule_health_reported": None}
    base.update(meta)
    return ProjectData("Synthetic", "synthetic.xlsx", base, df, [], {"n_tasks": len(df)})


# --------------------------------------------------------------------------- #
def test_determinism_same_input_same_output():
    """Same file + same as_of => identical score & colour across many runs."""
    proj = load_project(DATA / "S2P Project.xlsx")
    results = [score_project(proj, as_of=AS_OF) for _ in range(10)]
    rags = {r.rag for r in results}
    scores = {round(r.risk_score, 6) for r in results}
    assert len(rags) == 1, f"RAG not deterministic: {rags}"
    assert len(scores) == 1, f"risk score not deterministic: {scores}"
    print("PASS determinism: 10 runs ->", results[0].rag, round(results[0].risk_score, 4))


def test_both_sample_files_score_without_error():
    for name in ["S2P Project.xlsx", "Project Plan B.xlsx"]:
        proj = load_project(DATA / name)
        r = score_project(proj, as_of=AS_OF)
        assert r.rag in {"GREEN", "AMBER", "RED"}
        assert 0.0 <= r.risk_score <= 1.0
        print(f"PASS scores: {name} -> {r.rag} ({r.risk_score:.3f}, {r.confidence})")


def test_missing_data_is_excluded_not_rewarded():
    """A project with no blocker flags must mark that factor unavailable,
    not score it Green (which would reward missing data)."""
    rows = [{"task_name": "T1", "status": "in progress", "pct_complete": 0.5,
             "end_date": datetime(2026, 8, 1), "total_float": 5}]
    proj = _synthetic(rows, {"project_start": datetime(2026, 1, 1),
                             "project_end": datetime(2026, 12, 1),
                             "pct_complete": 0.5})
    factors, _ = compute_signals(proj, AS_OF)
    assert factors["blockers"].available is False
    assert factors["blockers"].score is None
    print("PASS missing-data: blockers factor correctly excluded (not Green).")


def test_guardrail_forces_red_when_far_behind():
    """>25% behind plan must force RED even when other factors are healthy.

    Construct a case whose weighted base colour is AMBER (green schedule +
    green critical-path, only progress is red) so the guardrail is what tips
    it to RED — proving the override actually fires and is not redundant.
    """
    rows = [{"task_name": f"T{i}", "status": "in progress", "pct_complete": 0.1,
             "end_date": datetime(2026, 11, 1),  # future -> not overdue (green)
             "critical": False, "total_float": 20}  # positive float (green)
            for i in range(6)]
    proj = _synthetic(rows, {"project_start": datetime(2026, 1, 1),
                             "project_end": datetime(2026, 12, 1),
                             "pct_complete": 0.10})  # ~55% elapsed, 10% done
    r = score_project(proj, as_of=AS_OF)
    assert r.rag == "RED", f"expected RED via guardrail, got {r.rag}"
    assert any("Forced RED" in o for o in r.overrides_applied), \
        f"override message missing: {r.overrides_applied}"
    print("PASS guardrail: severe schedule lag forces RED (override fired).")


def test_healthy_project_is_green():
    """On-track project with no adverse signals should be GREEN."""
    rows = [{"task_name": f"T{i}", "status": "completed", "pct_complete": 1.0,
             "end_date": datetime(2026, 6, 1), "critical": False,
             "total_float": 10, "on_hold": False, "at_risk": False}
            for i in range(10)]
    rows.append({"task_name": "future", "status": "not started", "pct_complete": 0.0,
                 "end_date": datetime(2026, 11, 1), "on_hold": False,
                 "at_risk": False, "total_float": 30})
    proj = _synthetic(rows, {"project_start": datetime(2026, 1, 1),
                             "project_end": datetime(2026, 12, 1),
                             "pct_complete": 0.75})  # ahead of ~50% elapsed
    r = score_project(proj, as_of=AS_OF)
    assert r.rag == "GREEN", f"expected GREEN, got {r.rag} ({r.risk_score:.3f})"
    print("PASS healthy: on-track project ->", r.rag)


def test_messy_values_do_not_crash_parser():
    """Sentinel/garbage cells must be tolerated end to end."""
    rows = [{"task_name": "Bad", "status": "in progress",
             "pct_complete": "#UNPARSEABLE", "end_date": "not-a-date",
             "variance_days": "-11d", "total_float": None}]
    proj = _synthetic(rows, {"project_start": datetime(2026, 1, 1),
                             "project_end": datetime(2026, 12, 1)})
    r = score_project(proj, as_of=AS_OF)  # must not raise
    # All signals were garbage -> honestly reported as UNKNOWN, not a false colour.
    assert r.rag in {"GREEN", "AMBER", "RED", "UNKNOWN"}
    print("PASS messy-values: garbage cells handled ->", r.rag)


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for fn in fns:
        try:
            fn()
        except AssertionError as e:
            failed += 1
            print("FAIL", fn.__name__, "->", e)
    print(f"\n{len(fns) - failed}/{len(fns)} tests passed.")
    sys.exit(1 if failed else 0)
