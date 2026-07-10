"""Streamlit UI for the Project Health Reporting Agent.

A testing/demo surface: upload or pick a plan, see the deterministic RAG verdict
with a full factor breakdown, the LLM's plain-English reasoning, extracted
blockers/sentiment, and the data-quality panel — then generate the monthly deck.

    streamlit run app.py
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from src.config import FACTOR_WEIGHTS
from src.deck import build_deck
from src.llm import LLMClient
from src.narrator import build_narrative
from src.parser import load_project
from src.pipeline import render_markdown, run_project
from src.rag_engine import score_project
from src.synthesizer import load_reports, synthesize

RAG_HEX = {"GREEN": "#1E9E62", "AMBER": "#E09F1E", "RED": "#D14B3F",
           "UNKNOWN": "#8A90A2"}
BADGE = {"GREEN": "🟢", "AMBER": "🟡", "RED": "🔴", "UNKNOWN": "⚪"}
DATA_DIR = Path("data")
REPORTS_DIR = Path("reports")

st.set_page_config(page_title="Project Health Agent", page_icon="🚦", layout="wide")


@st.cache_resource
def get_llm():
    return LLMClient()


def rag_banner(rag: str, risk: float, conf: str, coverage: float):
    if rag == "UNKNOWN":
        label = "INSUFFICIENT DATA"
        detail = (f"Only <b>{coverage:.0%}</b> of health signals computable "
                  "— below the minimum needed to assign a status")
    else:
        label = rag
        detail = (f"Risk score <b>{risk:.2f}/1.00</b> &nbsp;·&nbsp; "
                  f"Confidence <b>{conf}</b> &nbsp;·&nbsp; "
                  f"Data coverage <b>{coverage:.0%}</b>")
    st.markdown(
        f"""<div style="background:{RAG_HEX[rag]};padding:18px 24px;border-radius:12px;
        color:white;display:flex;align-items:center;gap:20px;">
        <div style="font-size:40px;font-weight:800;">{BADGE[rag]} {label}</div>
        <div style="font-size:15px;opacity:.95;">{detail}</div></div>""",
        unsafe_allow_html=True)


def factor_table(result):
    rows = []
    for name, f in result.factors.items():
        rows.append({
            "Factor": name.replace("_", " ").title(),
            "Status": f.label if f.available else "N/A (no data)",
            "Weight": f"{FACTOR_WEIGHTS[name]:.0%}",
            "Evidence": f.evidence,
        })
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- #
st.title("🚦 Project Health Reporting Agent")
st.caption("Deterministic RAG scoring · local open-source LLM for reasoning · "
           "Professional Services")

llm = get_llm()
with st.sidebar:
    st.subheader("Engine status")
    if llm.available:
        st.success(f"LLM online: `{llm.status.model}`")
    else:
        st.warning("LLM offline — using deterministic templates.")
    st.caption(llm.status.detail)
    st.divider()
    st.subheader("How the RAG is decided")
    st.markdown(
        "- **5 weighted factors** → risk score → colour (100% deterministic)\n"
        "- **Guardrails** can force Red / floor at Amber\n"
        "- **Missing data** is excluded (lowers confidence), never scored Green\n"
        "- The **LLM never changes the colour** — it only writes prose & reads "
        "free-text comments")

tab_weekly, tab_monthly = st.tabs(["📄 Weekly report", "📊 Monthly synthesis"])

# ------------------------------- Weekly ------------------------------------ #
with tab_weekly:
    c1, c2, c3 = st.columns([3, 2, 1])
    with c1:
        sample = sorted([p.name for p in DATA_DIR.glob("*.xlsx")]) if DATA_DIR.exists() else []
        choice = st.selectbox("Sample project", ["— choose —"] + sample)
    with c2:
        uploaded = st.file_uploader("…or upload an .xlsx", type=["xlsx"])
    with c3:
        as_of_str = st.text_input("As-of (YYYY-MM-DD)", value="")

    src = None
    if uploaded is not None:
        tmp = Path("data/_uploaded.xlsx")
        tmp.write_bytes(uploaded.getbuffer())
        src = tmp
    elif choice != "— choose —":
        src = DATA_DIR / choice

    if src and st.button("Analyse project health", type="primary"):
        as_of = datetime.strptime(as_of_str, "%Y-%m-%d") if as_of_str.strip() else None
        with st.spinner("Parsing, scoring, and generating reasoning…"):
            project = load_project(src)
            result = score_project(project, as_of=as_of)
            narrative = build_narrative(project, result, llm)
        st.session_state["last"] = (project, result, narrative)

    if "last" in st.session_state:
        project, result, narrative = st.session_state["last"]
        st.markdown(f"### {project.name}")
        rag_banner(result.rag, result.risk_score, result.confidence, result.coverage)
        cols = st.columns(3)
        cols[0].metric("As of", result.as_of.strftime("%d %b %Y"))
        cols[1].metric("Plan's own Schedule Health", result.reported_status or "n/a")
        cols[2].metric("Tasks parsed", project.data_quality["n_tasks"])

        if result.overrides_applied:
            st.info("**Guardrails applied:** " + " ".join(result.overrides_applied))

        st.markdown("#### Why this status")
        st.write(narrative.reasoning)

        st.markdown("#### Factor breakdown")
        df = factor_table(result)
        def _color(v):
            return f"color:{RAG_HEX.get(v.upper().split()[0], '#5B6177')};font-weight:700" \
                if v.split()[0] in ("GREEN", "AMBER", "RED") else ""
        st.dataframe(df.style.map(_color, subset=["Status"]),
                     use_container_width=True, hide_index=True)

        c1, c2 = st.columns(2)
        with c1:
            st.markdown("#### Blockers & risks")
            if narrative.blockers:
                for b in narrative.blockers:
                    st.markdown(f"- {b}")
            else:
                st.caption("None detected.")
            st.markdown(f"**Stakeholder sentiment:** `{narrative.sentiment}`")
        with c2:
            st.markdown("#### Data quality")
            dq = project.data_quality
            st.caption(f"Missing columns: {', '.join(dq['columns_missing']) or 'none'}")
            fill = pd.DataFrame([
                {"Field": k, "Filled": v["filled"], "Total": v["total"]}
                for k, v in dq.get("column_fill", {}).items()])
            if not fill.empty:
                st.dataframe(fill, use_container_width=True, hide_index=True)

        st.divider()
        if st.button("💾 Save weekly report to ./reports"):
            rep = run_project(src, as_of=as_of, out_dir="reports", llm=llm)
            st.success(f"Saved report for {rep['project_name']} "
                       f"({rep['as_of']}).")

# ------------------------------- Monthly ----------------------------------- #
with tab_monthly:
    st.markdown("Generate the executive deck from all saved weekly reports "
                "in `./reports`.")
    reports = load_reports(REPORTS_DIR)
    if not reports:
        st.warning("No weekly reports yet. Analyse projects and click "
                   "**Save weekly report** first, or run `python cli.py run "
                   "--project data/`.")
    else:
        names = sorted({r["project_name"] for r in reports})
        st.caption(f"{len(reports)} report(s) across {len(names)} project(s): "
                   f"{', '.join(names)}")
        if st.button("Generate monthly synthesis + .pptx", type="primary"):
            with st.spinner("Synthesising portfolio trends and building deck…"):
                synthesis = synthesize(reports, llm=llm)
                deck = build_deck(synthesis)
            st.success(f"Deck built: {deck}")
            st.markdown(f"**Headline:** {synthesis['headline']}")
            c1, c2, c3 = st.columns(3)
            with c1:
                st.markdown("**Trends**")
                for t in synthesis["trends"]:
                    st.markdown(f"- {t}")
            with c2:
                st.markdown("**Emerging risks**")
                for r in synthesis["risks"]:
                    st.markdown(f"- {r}")
            with c3:
                st.markdown("**Recommendations**")
                for r in synthesis["recommendations"]:
                    st.markdown(f"- {r}")
            st.download_button("⬇ Download .pptx", data=Path(deck).read_bytes(),
                               file_name=Path(deck).name,
                               mime="application/vnd.openxmlformats-officedocument.presentationml.presentation")
