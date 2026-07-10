"""Comprehensive edge-case / robustness suite.

Probes every layer with the messy inputs a real user could supply. Tests are
written to assert CORRECT behaviour; where the current code is defective a test
will FAIL or CRASH, which is the point — this file is the diagnostic.

Run:  python tests/test_edge_cases.py      (grouped PASS/FAIL/CRASH report)
      python -m pytest tests/test_edge_cases.py -v
"""
from __future__ import annotations

import sys
import tempfile
from datetime import datetime
from pathlib import Path

import openpyxl
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import config, llm as llm_mod
from src.deck import build_deck
from src.llm import LLMClient, LLMStatus, _extract_json, resolve_model
from src.narrator import build_narrative
from src.parser import ProjectData, load_project
from src.rag_engine import _band_to_color, _confidence, score_project
from src.signals import compute_signals
from src.synthesizer import aggregate, synthesize
from src.pipeline import run_project

DATA = ROOT / "data"
AS_OF = datetime(2026, 7, 2)
OFFLINE = LLMClient(LLMStatus(False, "none", "forced offline for tests"))
VALID_RAG = {"GREEN", "AMBER", "RED", "UNKNOWN"}

TASK_COLS = ["row", "task_name", "status", "pct_complete", "start_date",
             "end_date", "baseline_finish", "variance_days", "at_risk",
             "on_hold", "not_applicable", "critical", "phase_milestone",
             "total_float", "priority", "status_comment"]


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def make_xlsx(headers, rows, summary=None, comments=None, title="Plan") -> Path:
    """Write a temp .xlsx with a main sheet (+ optional Summary/Comments)."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = title
    ws.append(headers)
    for r in rows:
        ws.append([r.get(h) for h in headers])
    if summary is not None:
        sh = wb.create_sheet("Summary")
        for k, v in summary.items():
            sh.append([k, v])
    if comments is not None:
        ch = wb.create_sheet("Comments")
        for row in comments:
            ch.append(row)
    p = Path(tempfile.mkdtemp()) / f"{title}.xlsx"
    wb.save(p)
    return p


def synth_project(rows, meta=None) -> ProjectData:
    df = pd.DataFrame([{c: r.get(c) for c in TASK_COLS} for r in rows],
                      columns=TASK_COLS)
    base = {"project_name": "Syn", "project_start": None, "project_end": None,
            "as_of": AS_OF, "pct_complete": None, "schedule_health_reported": None}
    base.update(meta or {})
    return ProjectData("Syn", "syn.xlsx", base, df, [], {"n_tasks": len(df)})


def report_stub(name, rag, as_of, blockers=None, factors=None):
    """Minimal weekly-report dict for synthesizer/deck tests."""
    factors = factors or {
        "schedule_slippage": {"score": 1, "label": "AMBER", "available": True,
                              "weight": 0.30, "metric": 0.1,
                              "evidence": "some slippage", "facts": {}},
    }
    return {
        "project_name": name, "source_file": f"{name}.xlsx", "as_of": as_of,
        "rag": rag, "risk_score": 0.5, "confidence": "high", "coverage": 1.0,
        "reported_status": None, "overrides_applied": [], "factors": factors,
        "narrative": {"reasoning": "r", "sentiment": "neutral",
                      "blockers": blockers or [], "llm_used": False,
                      "llm_model": "x"},
        "data_quality": {"n_tasks": 1, "n_comments": 0, "columns_missing": [],
                         "column_fill": {}},
        "generated_at": "now",
    }


# ========================================================================== #
# A. PARSER
# ========================================================================== #
def A1_empty_workbook_headers_only():
    p = make_xlsx(["Task Name", "Status", "End Date"], [])
    proj = load_project(p)
    r = score_project(proj, as_of=AS_OF)          # must not crash
    assert r.rag == "UNKNOWN"                       # no data -> insufficient


def A2_missing_summary_tab():
    p = make_xlsx(["Task Name", "Status", "End Date"],
                  [{"Task Name": "T", "Status": "In Progress",
                    "End Date": datetime(2026, 8, 1)}], summary=None)
    proj = load_project(p)
    assert proj.meta["project_name"]              # falls back to file stem
    score_project(proj, as_of=AS_OF)


def A3_missing_comments_tab():
    p = make_xlsx(["Task Name", "Status"],
                  [{"Task Name": "T", "Status": "In Progress"}])
    proj = load_project(p)
    assert proj.comments == []


def A4_all_unparseable():
    rows = [{"Task Name": "#UNPARSEABLE", "Status": "#UNPARSEABLE",
             "End Date": "#UNPARSEABLE"} for _ in range(3)]
    p = make_xlsx(["Task Name", "Status", "End Date"], rows)
    proj = load_project(p)
    r = score_project(proj, as_of=AS_OF)          # must not crash
    assert r.rag == "UNKNOWN"                       # all garbage -> insufficient


def A5_mixed_date_formats():
    rows = [
        {"Task Name": "a", "Status": "In Progress", "End Date": datetime(2026, 1, 1)},
        {"Task Name": "b", "Status": "In Progress", "End Date": "2026-02-01"},
        {"Task Name": "c", "Status": "In Progress", "End Date": "01/03/2026"},
        {"Task Name": "d", "Status": "In Progress", "End Date": "not-a-date"},
    ]
    p = make_xlsx(["Task Name", "Status", "End Date"], rows)
    proj = load_project(p)
    ed = proj.tasks["end_date"]
    assert ed.notna().sum() == 3 and ed.isna().sum() == 1


def A6_variance_string_variants():
    rows = [{"Task Name": f"t{i}", "Status": "In Progress", "Variance": v}
            for i, v in enumerate(["-11d", "0", "5 days", "", "abc", None])]
    p = make_xlsx(["Task Name", "Status", "Variance"], rows)
    proj = load_project(p)
    vals = list(proj.tasks["variance_days"])
    assert vals[0] == -11 and vals[1] == 0 and vals[2] == 5
    assert pd.isna(vals[3]) and pd.isna(vals[4]) and pd.isna(vals[5])


def A7_bool_flag_variants():
    rows = [{"Task Name": f"t{i}", "Status": "In Progress", "At Risk?": v}
            for i, v in enumerate([True, "Yes", "x", 1, "no", "", None])]
    p = make_xlsx(["Task Name", "Status", "At Risk?"], rows)
    proj = load_project(p)
    flags = list(proj.tasks["at_risk"])
    assert flags[:4] == [True, True, True, True]
    assert flags[4:] == [False, False, False]


def A8_interspersed_empty_rows():
    rows = [{"Task Name": "real1", "Status": "In Progress"},
            {"Task Name": None, "Status": None},
            {"Task Name": "real2", "Status": "Completed"},
            {"Task Name": None, "Status": None}]
    p = make_xlsx(["Task Name", "Status"], rows)
    proj = load_project(p)
    assert len(proj.tasks) == 2


def A9_header_whitespace_casing():
    rows = [{" Task Name ": "T", "STATUS": "In Progress",
             "End Date": datetime(2026, 8, 1)}]
    p = make_xlsx([" Task Name ", "STATUS", "End Date"], rows)
    proj = load_project(p)
    assert proj.tasks.iloc[0]["task_name"] == "T"
    assert proj.tasks.iloc[0]["status"] == "in progress"


def A10_pct_out_of_range():
    rows = [{"Task Name": "a", "Status": "In Progress", "% Complete": 1.5},
            {"Task Name": "b", "Status": "In Progress", "% Complete": -0.2},
            {"Task Name": "c", "Status": "In Progress", "% Complete": "80%"}]
    p = make_xlsx(["Task Name", "Status", "% Complete"], rows)
    proj = load_project(p)
    r = score_project(proj, as_of=AS_OF)          # must not crash
    assert r.rag in VALID_RAG


def A11_unicode_long_names():
    long = "π-integração-🚀-" + "x" * 300
    rows = [{"Task Name": long, "Status": "In Progress"}]
    p = make_xlsx(["Task Name", "Status"], rows)
    proj = load_project(p)
    assert proj.tasks.iloc[0]["task_name"].startswith("π-integração")


def A12_column_alias_start_finish():
    rows = [{"Task Name": "T", "Status": "In Progress",
             "Start": datetime(2026, 1, 1), "Finish": datetime(2026, 2, 1)}]
    p = make_xlsx(["Task Name", "Status", "Start", "Finish"], rows)
    proj = load_project(p)
    assert proj.tasks.iloc[0]["start_date"] == datetime(2026, 1, 1)
    assert proj.tasks.iloc[0]["end_date"] == datetime(2026, 2, 1)


def A13_nonexistent_file_raises():
    try:
        load_project(Path(tempfile.mkdtemp()) / "nope.xlsx")
    except Exception:
        return
    raise AssertionError("expected an error for a nonexistent file")


def A13b_corrupt_file_raises():
    p = Path(tempfile.mkdtemp()) / "corrupt.xlsx"
    p.write_bytes(b"this is not a real xlsx file at all")
    try:
        load_project(p)
    except Exception:
        return
    raise AssertionError("expected an error for a corrupt file")


def A14_extra_unmapped_columns():
    rows = [{"Task Name": "T", "Status": "In Progress",
             "Random Col": "ignore me", "Another": 42}]
    p = make_xlsx(["Task Name", "Status", "Random Col", "Another"], rows)
    proj = load_project(p)
    assert proj.tasks.iloc[0]["task_name"] == "T"


# ========================================================================== #
# B. SIGNALS
# ========================================================================== #
def B1_zero_tasks_with_columns():
    proj = synth_project([], {"project_start": datetime(2026, 1, 1),
                              "project_end": datetime(2026, 12, 1)})
    factors, _ = compute_signals(proj, AS_OF)     # must not crash
    assert factors["schedule_slippage"].available is False


def B2_all_completed():
    rows = [{"task_name": f"t{i}", "status": "completed", "pct_complete": 1.0,
             "end_date": datetime(2026, 3, 1)} for i in range(5)]
    proj = synth_project(rows, {"project_start": datetime(2026, 1, 1),
                                "project_end": datetime(2026, 12, 1),
                                "pct_complete": 1.0})
    factors, _ = compute_signals(proj, AS_OF)
    assert factors["schedule_slippage"].available is False  # no active tasks


def B3_all_not_started():
    rows = [{"task_name": f"t{i}", "status": "not started", "pct_complete": 0.0,
             "end_date": datetime(2026, 9, 1)} for i in range(5)]
    proj = synth_project(rows, {"project_start": datetime(2026, 1, 1),
                                "project_end": datetime(2026, 12, 1),
                                "pct_complete": 0.0})
    r = score_project(proj, as_of=AS_OF)
    assert r.rag in {"GREEN", "AMBER", "RED"}


def B4_start_equals_end():
    rows = [{"task_name": "t", "status": "in progress", "pct_complete": 0.5,
             "end_date": datetime(2026, 6, 1)}]
    proj = synth_project(rows, {"project_start": datetime(2026, 6, 1),
                                "project_end": datetime(2026, 6, 1),
                                "pct_complete": 0.5})
    factors, _ = compute_signals(proj, AS_OF)     # divide-by-zero guard
    assert factors["progress_vs_plan"].available is False


def B5_asof_outside_bounds():
    rows = [{"task_name": "t", "status": "in progress", "pct_complete": 0.5,
             "end_date": datetime(2026, 6, 1)}]
    proj = synth_project(rows, {"project_start": datetime(2026, 1, 1),
                                "project_end": datetime(2026, 12, 1),
                                "pct_complete": 0.5})
    before = compute_signals(proj, datetime(2025, 1, 1))[0]["progress_vs_plan"]
    after = compute_signals(proj, datetime(2027, 1, 1))[0]["progress_vs_plan"]
    assert -1.0 <= before.metric <= 1.0 and -1.0 <= after.metric <= 1.0


def B6_no_end_dates():
    rows = [{"task_name": "t", "status": "in progress", "pct_complete": 0.5}]
    proj = synth_project(rows, {"project_start": datetime(2026, 1, 1),
                                "project_end": datetime(2026, 12, 1)})
    factors, _ = compute_signals(proj, AS_OF)
    assert factors["schedule_slippage"].available is False


def B7_pct_fallback_to_task_mean():
    rows = [{"task_name": "a", "status": "in progress", "pct_complete": 0.2,
             "end_date": datetime(2026, 8, 1)},
            {"task_name": "b", "status": "in progress", "pct_complete": 0.4,
             "end_date": datetime(2026, 8, 1)}]
    proj = synth_project(rows, {"project_start": datetime(2026, 1, 1),
                                "project_end": datetime(2026, 12, 1),
                                "pct_complete": None})  # summary missing
    f = compute_signals(proj, AS_OF)[0]["progress_vs_plan"]
    assert f.available is True                    # used task mean 0.3


def B8_milestone_fallback_chain():
    # (a) phase rows present
    a = synth_project([{"task_name": "m", "status": "in progress",
                        "phase_milestone": "Build", "end_date": datetime(2026, 3, 1)}],
                      {"project_start": datetime(2026, 1, 1),
                       "project_end": datetime(2026, 12, 1)})
    fa = compute_signals(a, AS_OF)[0]["milestone_health"]
    # (b) no phase, critical present
    b = synth_project([{"task_name": "c", "status": "in progress",
                        "critical": True, "end_date": datetime(2026, 3, 1)}],
                      {"project_start": datetime(2026, 1, 1),
                       "project_end": datetime(2026, 12, 1)})
    fb = compute_signals(b, AS_OF)[0]["milestone_health"]
    # (c) neither
    c = synth_project([{"task_name": "x", "status": "in progress",
                        "end_date": datetime(2026, 3, 1)}],
                      {"project_start": datetime(2026, 1, 1),
                       "project_end": datetime(2026, 12, 1)})
    fc = compute_signals(c, AS_OF)[0]["milestone_health"]
    assert fa.available and fb.available and (fc.available is False)


def B9_blockers_absent_is_unavailable():
    rows = [{"task_name": "t", "status": "in progress", "end_date": datetime(2026, 8, 1)}]
    proj = synth_project(rows, {"project_start": datetime(2026, 1, 1),
                                "project_end": datetime(2026, 12, 1)})
    f = compute_signals(proj, AS_OF)[0]["blockers"]
    assert f.available is False and f.score is None


def B10_critical_via_float_only():
    rows = [{"task_name": "t", "status": "in progress", "total_float": -3,
             "end_date": datetime(2026, 8, 1)}]  # negative float, not flagged critical
    proj = synth_project(rows, {"project_start": datetime(2026, 1, 1),
                                "project_end": datetime(2026, 12, 1)})
    f = compute_signals(proj, AS_OF)[0]["critical_path"]
    assert f.available is True and f.metric >= 1


# ========================================================================== #
# C. RAG ENGINE
# ========================================================================== #
def C1_all_factors_unavailable():
    proj = synth_project([{"task_name": "t", "status": "completed",
                           "pct_complete": 1.0}], {})  # no dates/flags/meta
    r = score_project(proj, as_of=AS_OF)
    assert r.rag == "UNKNOWN" and r.coverage == 0.0 and r.confidence == "insufficient"


def C2_insufficient_data_floor():
    """Coverage below the floor -> UNKNOWN; at/above -> a real colour.
    A single available factor below the floor's weight must be UNKNOWN."""
    # Only 'critical_path' available (weight 0.10 < 0.30 floor) -> UNKNOWN.
    low = synth_project([{"task_name": "t", "status": "in progress",
                          "total_float": -3}], {})  # no dates/meta -> only critical
    rl = score_project(low, as_of=AS_OF)
    assert rl.rag == "UNKNOWN", f"expected UNKNOWN, got {rl.rag} @cov {rl.coverage}"
    # Schedule available alone (weight 0.30 == floor) -> rated.
    ok = synth_project([{"task_name": "t", "status": "in progress",
                         "end_date": datetime(2026, 8, 1)}], {})
    ro = score_project(ok, as_of=AS_OF)
    assert ro.rag in {"GREEN", "AMBER", "RED"}, f"expected a colour, got {ro.rag}"


def C2b_unknown_narrative_is_clear():
    proj = synth_project([{"task_name": "t", "status": "completed",
                           "pct_complete": 1.0}], {})
    r = score_project(proj, as_of=AS_OF)
    nar = build_narrative(proj, r, OFFLINE)
    assert "cannot be rated" in nar.reasoning.lower()


def C3_band_boundaries():
    assert _band_to_color(0.0) == "GREEN"
    assert _band_to_color(0.2499) == "GREEN"
    assert _band_to_color(0.25) == "AMBER"
    assert _band_to_color(0.5499) == "AMBER"
    assert _band_to_color(0.55) == "RED"
    assert _band_to_color(1.0) == "RED"


def C5_floor_amber_on_overdue_critical_milestone():
    # Healthy weighted base, but one overdue critical/milestone => min Amber.
    rows = [{"task_name": "m", "status": "in progress", "pct_complete": 0.9,
             "phase_milestone": "Build", "end_date": datetime(2026, 3, 1),  # overdue
             "critical": True, "total_float": 10}]
    # add on-track filler so base could be green
    rows += [{"task_name": f"f{i}", "status": "completed", "pct_complete": 1.0,
              "end_date": datetime(2026, 6, 1), "total_float": 20} for i in range(8)]
    proj = synth_project(rows, {"project_start": datetime(2026, 1, 1),
                                "project_end": datetime(2026, 12, 1),
                                "pct_complete": 0.75})
    r = score_project(proj, as_of=AS_OF)
    assert r.rag != "GREEN", f"expected floor to AMBER, got {r.rag}"


def C6_confidence_bands():
    assert _confidence(0.90) == "high"
    assert _confidence(0.85) == "high"
    assert _confidence(0.70) == "medium"
    assert _confidence(0.60) == "medium"
    assert _confidence(0.40) == "low"


def C7_determinism_both_files():
    for name in ["S2P Project.xlsx", "Project Plan B.xlsx"]:
        proj = load_project(DATA / name)
        outs = {(*[round(score_project(proj, as_of=AS_OF).risk_score, 8)],
                 score_project(proj, as_of=AS_OF).rag) for _ in range(20)}
        assert len(outs) == 1


# ========================================================================== #
# D. LLM LAYER (offline / mocked — no real model calls)
# ========================================================================== #
def D1_extract_json_variants():
    assert _extract_json('{"a": 1}') == {"a": 1}
    assert _extract_json('Here you go: {"a": 1} thanks') == {"a": 1}
    assert _extract_json("") is None
    assert _extract_json("no json here") is None
    assert _extract_json('{"a": [1,2], "b": {"c": 3}}')["b"]["c"] == 3


def D2_offline_client_returns_fallbacks():
    assert OFFLINE.available is False
    assert OFFLINE.complete("prompt", fallback="FB") == "FB"
    assert OFFLINE.complete_json("prompt", fallback={"k": 1}) == {"k": 1}


def D3_resolve_model_prefers_exact(monkeypatch=None):
    orig = llm_mod._list_models
    try:
        llm_mod._list_models = lambda host: ["qwen2.5:14b", "qwen2.5:7b", "llama3.1:8b"]
        s = resolve_model()
        assert s.available and s.model == config.LLM["model"]  # exact 7b, not 14b
        llm_mod._list_models = lambda host: []
        s2 = resolve_model()
        assert s2.available is False
        llm_mod._list_models = lambda host: ["mistral:latest"]
        s3 = resolve_model()
        assert s3.available and s3.model == "mistral:latest"  # last-resort
    finally:
        llm_mod._list_models = orig


# ========================================================================== #
# E. SYNTHESIZER
# ========================================================================== #
def E1_empty_reports():
    agg = aggregate([])
    assert agg["n_projects"] == 0
    out = synthesize([], llm=OFFLINE)             # must not crash
    assert "headline" in out and "aggregate" in out


def E2_single_report():
    agg = aggregate([report_stub("P1", "AMBER", "2026-07-02")])
    assert agg["n_projects"] == 1 and agg["rag_counts"]["AMBER"] == 1


def E3_trend_direction():
    reports = [report_stub("P1", "GREEN", "2026-05-01"),
               report_stub("P1", "AMBER", "2026-06-01"),
               report_stub("P1", "RED", "2026-07-01"),
               report_stub("P2", "RED", "2026-05-01"),
               report_stub("P2", "GREEN", "2026-07-01")]
    agg = aggregate(reports)
    assert agg["directions"]["P1"] == "deteriorating"
    assert agg["directions"]["P2"] == "improving"
    assert agg["n_projects"] == 2                 # latest-per-project


def E5_fallback_shape_offline():
    out = synthesize([report_stub("P1", "RED", "2026-07-02", blockers=["b1"])],
                     llm=OFFLINE)
    for k in ("headline", "trends", "risks", "recommendations"):
        assert isinstance(out[k], (list, str)) and out[k]


# ========================================================================== #
# F. DECK
# ========================================================================== #
def F1_deck_builds_six_slides():
    reports = [report_stub("P1", "RED", "2026-07-02", blockers=["b1"]),
               report_stub("P2", "AMBER", "2026-07-02")]
    out = synthesize(reports, llm=OFFLINE)
    path = build_deck(out, out_path=Path(tempfile.mkdtemp()) / "d.pptx")
    from pptx import Presentation
    assert path.exists() and len(Presentation(path).slides) == 6


def F2_deck_single_project():
    out = synthesize([report_stub("Solo", "GREEN", "2026-07-02")], llm=OFFLINE)
    path = build_deck(out, out_path=Path(tempfile.mkdtemp()) / "s.pptx")
    assert path.exists()


def F3_deck_long_strings():
    out = synthesize([report_stub("P1", "RED", "2026-07-02")], llm=OFFLINE)
    out["trends"] = ["X " * 400]
    out["risks"] = ["Y " * 400]
    out["recommendations"] = ["Z " * 400]
    path = build_deck(out, out_path=Path(tempfile.mkdtemp()) / "l.pptx")
    assert path.exists()


def F4_deck_with_unknown_project():
    """A portfolio containing an UNKNOWN-status project must not crash the
    synthesis or the deck (counts, trends, chips all handle it)."""
    reports = [report_stub("Good", "GREEN", "2026-07-02"),
               report_stub("NoData", "UNKNOWN", "2026-07-02")]
    out = synthesize(reports, llm=OFFLINE)
    assert out["aggregate"]["rag_counts"]["UNKNOWN"] == 1
    path = build_deck(out, out_path=Path(tempfile.mkdtemp()) / "u.pptx")
    assert path.exists()


# ========================================================================== #
# G. INTEGRATION / PIPELINE
# ========================================================================== #
def G1_full_pipeline_offline_both_files():
    out_dir = Path(tempfile.mkdtemp())
    for name in ["S2P Project.xlsx", "Project Plan B.xlsx"]:
        rep = run_project(DATA / name, as_of=AS_OF, out_dir=out_dir, llm=OFFLINE)
        assert rep["rag"] in {"GREEN", "AMBER", "RED"}
        assert rep["narrative"]["reasoning"]      # fallback prose present
        assert (out_dir / f"{rep['project_name'].replace(' ', '_')}_2026-07-02.json").exists() \
            or list(out_dir.glob("*.json"))


def G2_full_report_determinism_offline():
    a = run_project(DATA / "S2P Project.xlsx", as_of=AS_OF,
                    out_dir=Path(tempfile.mkdtemp()), llm=OFFLINE)
    b = run_project(DATA / "S2P Project.xlsx", as_of=AS_OF,
                    out_dir=Path(tempfile.mkdtemp()), llm=OFFLINE)
    assert a["rag"] == b["rag"] and a["risk_score"] == b["risk_score"]
    assert a["narrative"]["reasoning"] == b["narrative"]["reasoning"]


def G4_cli_helpers():
    from cli import _projects, _parse_date
    assert len(_projects(str(DATA))) == 2         # two xlsx in data/
    assert len(_projects(str(DATA / "S2P Project.xlsx"))) == 1
    assert _parse_date(None) is None
    assert _parse_date("2026-07-02") == datetime(2026, 7, 2)
    try:
        _parse_date("07/02/2026")                 # wrong format
        raise AssertionError("expected ValueError on bad date format")
    except ValueError:
        pass


def G5_performance_large_plan():
    import time
    rows = [{"task_name": f"t{i}", "status": "in progress", "pct_complete": 0.5,
             "end_date": datetime(2026, 8, 1), "total_float": 5} for i in range(3000)]
    proj = synth_project(rows, {"project_start": datetime(2026, 1, 1),
                                "project_end": datetime(2026, 12, 1),
                                "pct_complete": 0.5})
    t = time.time()
    score_project(proj, as_of=AS_OF)
    assert time.time() - t < 5.0, "scoring 3000 tasks should be fast"


# ========================================================================== #
# runner
# ========================================================================== #
def _all_tests():
    g = globals()
    names = [k for k in g if k[0] in "ABCDEFG" and k[1:2].isdigit()
             and callable(g[k])]
    # sort by category letter then numeric
    def key(n):
        i = 1
        while i < len(n) and (n[i].isdigit()):
            i += 1
        return (n[0], int("".join(ch for ch in n if ch.isdigit()) or 0))
    return sorted(names, key=key)


if __name__ == "__main__":
    g = globals()
    results = []
    for name in _all_tests():
        try:
            g[name]()
            results.append((name, "PASS", ""))
        except AssertionError as e:
            results.append((name, "FAIL", str(e) or "assertion failed"))
        except Exception as e:
            results.append((name, "CRASH", f"{type(e).__name__}: {e}"))

    width = max(len(n) for n, _, _ in results)
    cur = ""
    for name, status, msg in results:
        if name[0] != cur:
            cur = name[0]
            print(f"\n--- Category {cur} ---")
        icon = {"PASS": "  ok  ", "FAIL": " FAIL ", "CRASH": "CRASH!"}[status]
        line = f"[{icon}] {name:<{width}}"
        if msg:
            line += f"  ->  {msg[:90]}"
        print(line)

    n_pass = sum(1 for _, s, _ in results if s == "PASS")
    n_fail = sum(1 for _, s, _ in results if s == "FAIL")
    n_crash = sum(1 for _, s, _ in results if s == "CRASH")
    print(f"\n{'='*60}\n{n_pass} passed, {n_fail} failed, {n_crash} crashed "
          f"(of {len(results)})")
    sys.exit(1 if (n_fail or n_crash) else 0)
