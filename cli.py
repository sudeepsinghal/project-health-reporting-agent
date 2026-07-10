#!/usr/bin/env python3
"""Command-line entry point for the Project Health Reporting Agent.

Examples
--------
Weekly run for one project:
    python cli.py run --project "data/S2P Project.xlsx"

Weekly run for every plan in a folder (as-of a specific date):
    python cli.py run --project data/ --as-of 2026-07-02

Monthly synthesis + executive deck from all weekly reports:
    python cli.py synth

Run on a weekly timer (foreground scheduler; Ctrl-C to stop):
    python cli.py schedule --project data/ --day mon --time 09:00

Production note: the agent is a stateless, idempotent CLI, so scheduling is
delegated to any external trigger. A cron equivalent of the above:
    0 9 * * MON  cd /path/to/agent && python cli.py run --project data/
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

from src.deck import build_deck
from src.llm import LLMClient
from src.pipeline import run_project
from src.synthesizer import load_reports, synthesize

_BADGE = {"GREEN": "🟢", "AMBER": "🟡", "RED": "🔴"}


def _projects(path: str) -> list[Path]:
    p = Path(path)
    if p.is_dir():
        return sorted([f for f in p.glob("*.xlsx") if not f.name.startswith("~$")])
    return [p]


def _parse_date(s: str | None):
    return datetime.strptime(s, "%Y-%m-%d") if s else None


def cmd_run(args):
    as_of = _parse_date(args.as_of)
    llm = LLMClient()
    print(f"[llm] {llm.status.detail}")
    for proj in _projects(args.project):
        print(f"\n[run] {proj.name} ...")
        rep = run_project(proj, as_of=as_of, out_dir=args.out, llm=llm)
        badge = _BADGE.get(rep["rag"], "")
        print(f"      {badge} {rep['rag']}  risk={rep['risk_score']:.2f}  "
              f"confidence={rep['confidence']}  (plan said: {rep['reported_status']})")
        print(f"      reasoning: {rep['narrative']['reasoning'][:140]}...")
    print(f"\n[done] weekly reports written to ./{args.out}/")


def cmd_synth(args):
    reports = load_reports(args.reports)
    if not reports:
        sys.exit(f"No weekly reports found in ./{args.reports}/. Run `run` first.")
    llm = LLMClient()
    print(f"[llm] {llm.status.detail}")
    print(f"[synth] synthesising {len(reports)} weekly report(s) ...")
    synthesis = synthesize(reports, llm=llm)
    print(f"[synth] headline: {synthesis['headline']}")
    deck_path = build_deck(synthesis, out_path=args.deck)
    print(f"[done] executive deck: {deck_path}")


def cmd_schedule(args):
    import schedule  # local import so the dep is only needed for this path

    def job():
        print(f"\n=== scheduled run {datetime.now():%Y-%m-%d %H:%M} ===")
        cmd_run(args)
        cmd_synth(argparse.Namespace(reports=args.out, deck=args.deck))

    getattr(schedule.every(), args.day).at(args.time).do(job)
    print(f"[schedule] weekly on {args.day} at {args.time}. Ctrl-C to stop.")
    print("[schedule] running an initial pass now ...")
    job()
    import time
    while True:
        schedule.run_pending()
        time.sleep(30)


def main():
    ap = argparse.ArgumentParser(
        description="Project Health Reporting Agent (open-source, local LLM).")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="Generate weekly health report(s).")
    r.add_argument("--project", required=True,
                   help="Path to an .xlsx or a folder of .xlsx files.")
    r.add_argument("--as-of", help="Report date YYYY-MM-DD (default: plan's own).")
    r.add_argument("--out", default="reports", help="Output directory.")
    r.set_defaults(func=cmd_run)

    s = sub.add_parser("synth", help="Monthly synthesis + executive .pptx.")
    s.add_argument("--reports", default="reports", help="Weekly reports directory.")
    s.add_argument("--deck", default="output/Monthly_Portfolio_Review.pptx")
    s.set_defaults(func=cmd_synth)

    c = sub.add_parser("schedule", help="Run weekly on a timer (foreground).")
    c.add_argument("--project", required=True)
    c.add_argument("--as-of")
    c.add_argument("--out", default="reports")
    c.add_argument("--deck", default="output/Monthly_Portfolio_Review.pptx")
    c.add_argument("--day", default="monday",
                   help="Day of week: monday..sunday.")
    c.add_argument("--time", default="09:00", help="HH:MM 24h.")
    c.set_defaults(func=cmd_schedule)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
