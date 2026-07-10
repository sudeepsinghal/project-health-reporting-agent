"""Excel -> normalised project model.

The two sample plans have different column layouts, sparsely-filled columns,
`#UNPARSEABLE` sentinel cells, string-encoded variances ("-11d"), and mixed
date formats. This module turns any such file into one predictable structure:

    ProjectData(meta, tasks, comments, data_quality)

Nothing downstream ever touches raw cells, so all the mess is contained here.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import openpyxl
import pandas as pd

# Sentinels that appear in the sample data and must be treated as "missing".
_MISSING = {"", "#unparseable", "#n/a", "n/a", "na", "none", "null", "-"}

# Canonical field name -> list of possible header spellings (lower-cased,
# stripped). We match by header text so column ORDER never matters.
_COLUMN_ALIASES: dict[str, list[str]] = {
    "task_name": ["task name"],
    "status": ["status"],
    "pct_complete": ["% complete", "percent complete"],
    "start_date": ["start date", "start"],
    "end_date": ["end date", "finish"],
    "baseline_start": ["baseline start", "baseline start date", "baseline start2"],
    "baseline_finish": ["baseline finish", "baseline end date", "baseline finish2"],
    "variance": ["variance", "variance2"],
    "at_risk": ["at risk?", "at risk"],
    "on_hold": ["on hold?", "on hold"],
    "not_applicable": ["not applicable?", "not applicable"],
    "critical": ["critical ?", "critical?", "critical"],
    "phase_milestone": ["phase/milestone", "phase / milestone", "milestone"],
    "total_float": ["total float"],
    "priority": ["priority"],
    "owner": ["owner", "assigned to"],
    "status_comment": ["status comment"],
    "comments": ["comments"],
    "level": ["level"],
}

# Canonical task columns, in order. Used so an empty plan still yields a
# DataFrame with the expected schema (never a column-less frame that would
# KeyError downstream).
_TASK_COLUMNS = [
    "row", "task_name", "status", "pct_complete", "start_date", "end_date",
    "baseline_finish", "variance_days", "at_risk", "on_hold", "not_applicable",
    "critical", "phase_milestone", "total_float", "priority", "status_comment",
]


@dataclass
class ProjectData:
    """Everything the rest of the pipeline needs from one workbook."""
    name: str
    source_file: str
    meta: dict            # project-level facts (dates, %complete, stage, ...)
    tasks: pd.DataFrame   # one normalised row per task
    comments: list[dict]  # free-text notes: {row, text, author, date}
    data_quality: dict = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# Low-level cell coercion helpers
# --------------------------------------------------------------------------- #
def _is_missing(v) -> bool:
    if v is None:
        return True
    if isinstance(v, str) and v.strip().lower() in _MISSING:
        return True
    return False


def _to_date(v):
    """Coerce a cell to a datetime, or None. Handles datetime, str, Excel-ish."""
    if _is_missing(v):
        return None
    if isinstance(v, datetime):
        return v
    if isinstance(v, str):
        for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%m/%d/%y",
                    "%Y-%m-%d %H:%M:%S", "%d-%b-%Y", "%d-%b-%y"):
            try:
                return datetime.strptime(v.strip(), fmt)
            except ValueError:
                continue
    return None


def _to_float(v):
    if _is_missing(v):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        m = re.search(r"-?\d+(\.\d+)?", v.replace(",", ""))
        if m:
            return float(m.group())
    return None


def _to_bool(v) -> bool:
    """Flag columns hold True / 'Yes' / 1, and blank == False."""
    if _is_missing(v):
        return False
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    return str(v).strip().lower() in {"yes", "y", "true", "1", "x"}


def _variance_days(v):
    """Variance is stored as strings like '-11d', '0', '-41d'. Returns int days
    (negative == behind schedule per the source convention) or None."""
    if _is_missing(v):
        return None
    if isinstance(v, (int, float)):
        return int(v)
    m = re.search(r"-?\d+", str(v))
    return int(m.group()) if m else None


# --------------------------------------------------------------------------- #
# Sheet discovery + header mapping
# --------------------------------------------------------------------------- #
def _pick_sheet(wb, prefer_not: set[str]):
    """The main plan sheet is the widest one that isn't Comments/Summary."""
    candidates = [ws for ws in wb.worksheets if ws.title.lower() not in prefer_not]
    return max(candidates, key=lambda ws: ws.max_column) if candidates else wb.worksheets[0]


def _map_headers(ws) -> dict[str, int]:
    """canonical field name -> 1-based column index, using the alias table."""
    header_to_idx = {}
    for c in range(1, ws.max_column + 1):
        h = ws.cell(1, c).value
        if isinstance(h, str) and h.strip():
            header_to_idx[h.strip().lower()] = c
    mapping = {}
    for field_name, aliases in _COLUMN_ALIASES.items():
        for alias in aliases:
            if alias in header_to_idx and field_name not in mapping:
                mapping[field_name] = header_to_idx[alias]
    return mapping


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #
def load_project(path: str | Path) -> ProjectData:
    path = Path(path)
    wb = openpyxl.load_workbook(path, data_only=True)

    main = _pick_sheet(wb, prefer_not={"comments", "summary"})
    colmap = _map_headers(main)

    rows, dq_missing = [], {}
    for r in range(2, main.max_row + 1):

        def cell(fieldname):
            idx = colmap.get(fieldname)
            return main.cell(r, idx).value if idx else None

        # Skip fully-empty rows.
        if _is_missing(cell("task_name")) and _is_missing(cell("status")):
            continue

        rows.append({
            "row": r,
            "task_name": (str(cell("task_name")).strip()
                          if not _is_missing(cell("task_name")) else None),
            "status": (str(cell("status")).strip().lower()
                       if not _is_missing(cell("status")) else None),
            "pct_complete": _to_float(cell("pct_complete")),
            "start_date": _to_date(cell("start_date")),
            "end_date": _to_date(cell("end_date")),
            "baseline_finish": _to_date(cell("baseline_finish")),
            "variance_days": _variance_days(cell("variance")),
            "at_risk": _to_bool(cell("at_risk")),
            "on_hold": _to_bool(cell("on_hold")),
            "not_applicable": _to_bool(cell("not_applicable")),
            "critical": _to_bool(cell("critical")),
            "phase_milestone": (str(cell("phase_milestone")).strip()
                                if not _is_missing(cell("phase_milestone")) else None),
            "total_float": _to_float(cell("total_float")),
            "priority": (str(cell("priority")).strip()
                         if not _is_missing(cell("priority")) else None),
            "status_comment": (str(cell("status_comment")).strip()
                               if not _is_missing(cell("status_comment")) else None),
        })

    tasks = pd.DataFrame(rows, columns=_TASK_COLUMNS)

    # Column-level completeness, for the data-quality report.
    for f in ["pct_complete", "start_date", "end_date", "baseline_finish",
              "variance_days", "phase_milestone"]:
        if f in tasks:
            filled = tasks[f].notna().sum()
            dq_missing[f] = {"filled": int(filled), "total": int(len(tasks))}

    meta = _read_summary(wb, default_name=path.stem)
    comments = _read_comments(wb)

    data_quality = {
        "columns_found": sorted(colmap.keys()),
        "columns_missing": sorted(set(_COLUMN_ALIASES) - set(colmap)),
        "column_fill": dq_missing,
        "n_tasks": int(len(tasks)),
        "n_comments": len(comments),
    }

    return ProjectData(
        name=meta.get("project_name") or path.stem,
        source_file=str(path.name),
        meta=meta,
        tasks=tasks,
        comments=comments,
        data_quality=data_quality,
    )


def _read_summary(wb, default_name: str) -> dict:
    """The Summary tab is a two-column key/value list. Robust to missing keys."""
    meta = {"project_name": None}
    if "Summary" not in wb.sheetnames:
        meta["project_name"] = default_name
        return meta
    ws = wb["Summary"]
    kv = {}
    for r in range(1, ws.max_row + 1):
        k, v = ws.cell(r, 1).value, ws.cell(r, 2).value
        if isinstance(k, str) and k.strip():
            kv[k.strip().lower()] = v

    def g(*keys):
        for k in keys:
            if k in kv and not _is_missing(kv[k]):
                return kv[k]
        return None

    meta.update({
        "project_name": g("project name") or default_name,
        "project_manager": g("project manager"),
        "project_start": _to_date(g("project start date")),
        "project_end": _to_date(g("project end date")),
        "as_of": _to_date(g("today's date", "todays date")),
        "pct_complete": _to_float(g("% complete", "percent complete")),
        "schedule_health_reported": g("schedule health"),
        "at_risk_reported": g("at risk"),
        "project_stage": g("project stage"),
        "project_status": g("project status"),
        "count_not_started": _to_float(g("not started")),
        "count_in_progress": _to_float(g("in progress")),
        "count_completed": _to_float(g("completed")),
        "count_on_hold": _to_float(g("on hold")),
        "duration": _to_float(g("duration")),
    })
    return meta


def _read_comments(wb) -> list[dict]:
    """Comments tab: free-text notes. Layout varies (1 or 4 columns), so we
    read defensively and keep any non-trivial text."""
    if "Comments" not in wb.sheetnames:
        return []
    ws = wb["Comments"]
    out = []
    for r in range(1, ws.max_row + 1):
        vals = [ws.cell(r, c).value for c in range(1, ws.max_column + 1)]
        vals = [v for v in vals if not _is_missing(v)]
        if not vals:
            continue
        # Heuristic: longest string is the note; short ones are row/author/date.
        texts = [str(v) for v in vals]
        note = max(texts, key=len)
        if len(note) < 8:  # too short to be a real comment
            continue
        others = [t for t in texts if t != note]
        out.append({
            "text": note,
            "meta": " | ".join(others),
        })
    return out
