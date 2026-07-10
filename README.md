# 🚦 Project Health Reporting Agent

An AI agent that reads project plans, assigns a **deterministic RAG
(Red / Amber / Green) status** with **plain-English reasoning**, and rolls the
results up into a **monthly executive presentation** — running entirely on
**open-source, local models** (no paid APIs, no data leaving the machine).

> Built for the Zycus Professional Services brief: *give leadership visibility
> into project health without manually chasing Project Managers every week.*

**Highlights**
- ✅ **Deterministic RAG** — same plan + same date → identical status, every run (the LLM never decides the colour).
- ✅ **Explainable** — every verdict ships with a factor-by-factor breakdown *and* a plain-English "why".
- ✅ **Robust to messy data** — survives `#UNPARSEABLE` cells, missing columns, mixed date formats; sparse plans are handled honestly (never flattered).
- ✅ **100% open-source & local** — Qwen2.5 via Ollama; runs offline on an Apple-Silicon laptop.
- ✅ **Tested** — 53 automated tests (core logic + a broad edge-case sweep).
- ✅ **Two interfaces** — a CLI for automation and a Streamlit UI for exploration.

---

## Table of contents
1. [Deliverables map](#deliverables-map)
2. [Tech stack](#tech-stack)
3. [Architecture](#architecture)
4. [RAG methodology](#rag-methodology)
5. [Input data model](#input-data-model)
6. [Output format](#output-format)
7. [Setup & prerequisites](#setup--prerequisites)
8. [Usage](#usage)
9. [Sample results](#sample-results)
10. [Testing](#testing)
11. [Design decisions & trade-offs](#design-decisions--trade-offs)
12. [Limitations & future work](#limitations--future-work)
13. [Repository layout](#repository-layout)

---

## Deliverables map

| Phase | Deliverable | Where |
|---|---|---|
| **1** | One-page RAG methodology | [`docs/RAG_Methodology.md`](docs/RAG_Methodology.md) |
| **2** | AI agent: reads a plan → RAG + reasoning, handles messy data | `src/`, `cli.py`, `app.py` |
| **2 (bonus)** | Runnable on a weekly schedule | `cli.py schedule` + cron note |
| **3** | Monthly 6-slide executive `.pptx` | `src/deck.py` → `output/Monthly_Portfolio_Review.pptx` |
| — | Sample weekly outputs per project | `reports/*.json`, `reports/*.md` |
| — | Design-decisions write-up | this README |

---

## Tech stack

Everything is open-source; nothing calls a paid or cloud API.

| Layer | Choice | Version | Why |
|---|---|---|---|
| **Language** | Python | 3.11 | Ubiquitous for data + AI; strong typing via dataclasses |
| **Excel parsing** | `openpyxl` + `pandas` | 3.1+ / 2.0+ | `openpyxl` reads `.xlsx` cell-by-cell (needed for messy sheets); `pandas` for vectorised signal maths |
| **LLM runtime** | [Ollama](https://ollama.com) | 0.31+ | Runs open models locally with one command; zero cloud dependency |
| **LLM model** | `qwen2.5:7b` (primary), `llama3.1:8b` (fallback) | — | Qwen2.5 is **Apache-2.0** (safe for commercial use), fast on Apple Silicon, and strong at **JSON extraction** + concise prose. Swappable in one config line |
| **Presentation** | `python-pptx` | 1.0+ | Generates a **real, editable `.pptx`** a VP can open in PowerPoint — not a screenshot or HTML |
| **UI** | `streamlit` | 1.30+ | Fastest path to a clean, testable web front-end in pure Python |
| **Scheduling** | `schedule` + OS cron | 1.2+ | Lightweight in-process timer; production delegates to cron/Airflow |
| **HTTP** | `requests` | 2.31+ | Talks to the local Ollama REST API |
| **Testing** | `pytest`-compatible (also runs standalone) | — | 53 tests covering logic + edge cases |

**Hardware target:** any CPU works; developed on an Apple **M4, 24 GB RAM**.
`qwen2.5:7b` needs ~5 GB RAM. If Ollama is offline the agent still runs using
deterministic template reasoning.

---

## Architecture

A clean, testable pipeline. Each stage is independently unit-tested, and all the
"messy data" handling is contained in the parser.

```
Excel plan ─▶ parser ─▶ signals ─▶ rag_engine ─▶ narrator ─▶ weekly report
             (messy-    (5 factor   (deterministic  (LLM: "why" +   (JSON + Markdown)
              data safe)  metrics)    score+guards)   blockers)
                                                                        │
        all weekly reports ─▶ synthesizer ─▶ deck ─▶ Monthly_Portfolio_Review.pptx
                               (LLM trends)   (python-pptx)
```

| Module | Responsibility |
|---|---|
| `src/config.py` | All weights, thresholds, model settings — **single source of truth** |
| `src/parser.py` | Excel → normalised tasks + meta; survives `#UNPARSEABLE`, blanks, mixed dates, differing layouts |
| `src/signals.py` | Computes the 5 factors, with graceful degradation for missing data |
| `src/rag_engine.py` | Deterministic weighted score + guardrail overrides → RAG (or `UNKNOWN`) |
| `src/llm.py` | Local Ollama client; JSON-validated calls; offline fallback |
| `src/narrator.py` | Plain-English reasoning + comment/sentiment/blocker extraction |
| `src/synthesizer.py` | Cross-project trends / emerging risks / recommendations |
| `src/deck.py` | Builds the editable `.pptx` deck |
| `src/pipeline.py` | Orchestrates one weekly run, writes JSON + Markdown |
| `cli.py` / `app.py` | Command-line entry point / Streamlit UI |

---

## RAG methodology

> This mirrors the one-page Phase 1 deliverable in
> [`docs/RAG_Methodology.md`](docs/RAG_Methodology.md). **Guiding principle: the
> status is a deterministic, auditable function of the plan data — the LLM never
> decides the colour, it only reads free-text and explains the result.**

### The five signals

A project's risk is scored across **five weighted factors**, each computed
directly from the plan and mapped to Green (0) / Amber (1) / Red (2):

| # | Factor | Weight | What it measures | 🟢 | 🟡 | 🔴 |
|---|--------|:---:|------------------|:--:|:--:|:--:|
| 1 | **Schedule slippage** | 30% | Share of active tasks past their finish date | <5% | 5–15% | >15% |
| 2 | **Progress vs plan** | 25% | Expected %-complete (time elapsed) − actual %-complete | ≤5% behind | 5–15% behind | >15% behind |
| 3 | **Milestone health** | 20% | # key milestones overdue and incomplete | 0 | 1 | ≥2 |
| 4 | **Blockers** | 15% | # active tasks flagged On-Hold / At-Risk | 0 | 1–2 | ≥3 |
| 5 | **Critical-path health** | 10% | # critical tasks overdue or with negative float | 0 | 1–2 | ≥3 |

Schedule and progress carry the most weight because a professional-services
delivery lives or dies on the timeline; milestones and blockers capture
execution health; the critical path is a smaller tie-breaker.

### How signals combine into a colour

1. **Weighted risk score** over the *available* factors, normalised to 0–1:
   `risk = Σ(weightᵢ × scoreᵢ) / Σ(weightᵢ × 2)`.
2. **Bands:** `risk < 0.25` → 🟢 **Green**, `0.25–0.55` → 🟡 **Amber**, `> 0.55` → 🔴 **Red**.
3. **Guardrail overrides** (so one severe signal can't be averaged away):
   - Progress **> 25% behind plan** → **forced Red**.
   - Any **overdue critical milestone** → **cannot be Green** (floored to Amber).

### Handling incomplete / messy data

- **A factor is scored only when its data exists.** Missing data is *excluded*
  and the remaining weights re-normalise. **Absent data is never scored Green** —
  a sparse plan is never flattered into looking healthy.
- **Confidence** is reported with every status = the share of factor weight
  actually computed (High ≥85%, Medium ≥60%, else Low).
- **Explicit ⚪ "Insufficient Data" (`UNKNOWN`) status.** If <30% of the factor
  weight is computable (empty plan, wrong sheet, missing key columns), the agent
  refuses to assign a colour and says so — rather than defaulting to a
  misleading Green.
- Sentinel/garbage cells (`#UNPARSEABLE`, bad dates, string variances like
  `"-11d"`) are coerced or dropped, never crash the run.

### Assumptions

- **Budget burn is not scored** — neither sample plan contains cost/spend
  columns. It is documented as a sixth factor to add the moment budget data
  exists.
- **Stakeholder sentiment and comment-derived blockers are advisory context,
  not score inputs** — extracted by the LLM and shown in the narrative, but kept
  out of the numeric score to preserve determinism. (Structured On-Hold/At-Risk
  flags *do* count, via Factor 4.)
- **Expected progress is linear** across the timeline — a transparent
  simplification; an S-curve baseline could replace it if available.
- **As-of date** defaults to the plan's own "Today's Date"; overridable via
  `--as-of` so the agent can be re-run for any reporting week.

### Why deterministic (not "ask the LLM for a colour")

An executive reporting tool must be **consistent, auditable, and cheap to run**.
A rules engine gives the same answer every time and can always point to the exact
factor and threshold behind a verdict. The LLM is reserved for what rules are bad
at — reading messy human comments and writing clear prose — where its occasional
variability is harmless because it cannot move the number.

---

## Input data model

The agent expects an `.xlsx` **project plan** (one row per task/milestone). It is
resilient to column order and naming: headers are matched by **alias**, so the
two sample files — which use different layouts — both parse cleanly.

**Task columns read** (all optional; the agent degrades gracefully):

| Canonical field | Recognised headers | Used for |
|---|---|---|
| `task_name` | Task Name | identification |
| `status` | Status | active/complete detection, blockers |
| `pct_complete` | % Complete | progress factor |
| `start_date` / `end_date` | Start Date/Start, End Date/Finish | schedule, overdue detection |
| `baseline_finish` | Baseline Finish / Baseline End Date | slippage corroboration |
| `variance` | Variance | slippage corroboration (parses `"-11d"`) |
| `at_risk` / `on_hold` | At Risk?, On Hold? | blockers factor |
| `critical` | Critical ? | critical-path factor |
| `phase_milestone` | Phase/Milestone | milestone factor |
| `total_float` | Total Float | critical-path factor |
| `status_comment` | Status Comment | blocker/sentiment extraction |

**Other sheets used**
- **`Summary`** (key/value): project start/end, overall % complete, "Today's
  Date" (default as-of), project stage — read defensively (any missing key is
  tolerated).
- **`Comments`** (free text): stakeholder notes → the LLM extracts blockers and
  sentiment from these.

**Tolerated messiness:** `#UNPARSEABLE`/`#N/A` sentinels, blank cells, empty
rows, mixed date formats, boolean flags as `True`/`"Yes"`/`"x"`/`1`, and
variance stored as strings.

---

## Output format

### 1. Weekly report — JSON (machine-readable, feeds the monthly step)

```jsonc
{
  "project_name": "S2P Project",
  "as_of": "2026-07-02",
  "rag": "AMBER",                 // GREEN | AMBER | RED | UNKNOWN
  "risk_score": 0.5,              // 0..1 (higher = worse)
  "confidence": "high",           // high | medium | low | insufficient
  "coverage": 1.0,                // share of factor weight computed
  "reported_status": "Green",     // the plan's own Schedule Health, for comparison
  "overrides_applied": [],        // any guardrails that fired
  "factors": {
    "schedule_slippage": {
      "score": 1, "label": "AMBER", "available": true, "weight": 0.3,
      "metric": 0.086,
      "evidence": "19 of 222 active tasks (9%) are past their finish date ...",
      "facts": { "overdue": 19, "active": 222, "overdue_ratio": 0.086 }
    }
    // ... 4 more factors
  },
  "narrative": {
    "reasoning": "The S2P Project is rated AMBER because ...",  // LLM prose
    "sentiment": "neutral",
    "blockers": ["JDE field mapping pending", "OTK sample delayed ..."],
    "llm_used": true, "llm_model": "qwen2.5:7b"
  },
  "data_quality": { "n_tasks": 493, "n_comments": 9, "columns_missing": [], "column_fill": { ... } }
}
```

### 2. Weekly report — Markdown (human-readable deliverable)
A formatted `reports/<Project>_<date>.md` with the RAG badge, reasoning, factor
breakdown table, blockers, sentiment, and a data-quality panel.

### 3. Monthly deck — `.pptx` (executive deliverable)
`output/Monthly_Portfolio_Review.pptx` — six editable slides:
Title · Portfolio at a glance (RAG mix) · Cross-project trends · Emerging risks ·
Project status snapshot · Recommendations & next steps.

---

## Setup & prerequisites

**Prerequisites**
- Python **3.11+**
- [Ollama](https://ollama.com) installed (for the local LLM) — *optional*; the
  agent falls back to deterministic templates if it's absent.

```bash
# 1. Python deps (all open-source)
pip install -r requirements.txt

# 2. Local model (one-time). Install Ollama, then:
ollama pull qwen2.5:7b        # primary  (~4.7 GB)
ollama pull llama3.1:8b       # optional fallback
```

> No GPU or cloud needed — runs on CPU / Apple Silicon.

---

## Usage

```bash
# Weekly report for one project (writes JSON + Markdown to ./reports)
python cli.py run --project "data/S2P Project.xlsx"

# Weekly report for every plan in a folder, as of a specific date
python cli.py run --project data/ --as-of 2026-07-02

# Monthly synthesis + executive deck (reads ./reports, writes ./output)
python cli.py synth

# Interactive UI (upload/pick a plan, see the breakdown, build the deck)
streamlit run app.py
```

### Weekly scheduling (bonus)

The agent is a **stateless, idempotent CLI**, so scheduling is just an external
trigger. Built-in foreground scheduler:

```bash
python cli.py schedule --project data/ --day monday --time 09:00
```

…or delegate to the OS (the production-appropriate choice), e.g. cron:

```cron
0 9 * * MON  cd /path/to/project-health-agent && python cli.py run --project data/ && python cli.py synth
```

In a real deployment this runs under cron / Airflow / GitHub Actions with
alerting — the agent doesn't need to own the timer, which is why the built-in
scheduler is intentionally lightweight.

---

## Sample results

Computed independently from the raw plans (as of 2026-07-02):

| Project | Agent RAG | Confidence | Plan's own Schedule Health | Note |
|---|---|---|---|---|
| **S2P Project** | 🟡 Amber | high (100%) | Green | Ahead on hours, but **2 milestones slipped + 3 blockers** — nuance the single-axis label misses |
| **Project Plan B** | 🟡 Amber | high (85%) | Red | **15% behind plan**; sparse data → blockers factor excluded, lower coverage |

The agent derives its status **independently** from raw signals; where it
diverges from the plan's own single-axis "Schedule Health", the reasoning
explains why (our RAG is holistic across five factors). This independent
derivation — landing close to, but more nuanced than, the plans' own labels — is
the core validation of the methodology.

---

## Testing

```bash
python tests/test_rag.py          # core RAG logic (6 tests)
python tests/test_edge_cases.py   # 47 robustness / edge-case tests
# or: python -m pytest tests/ -v
```

`test_rag.py` covers determinism, both sample files, the missing-data exclusion
rule, the force-Red guardrail, a healthy-project case, and messy-cell resilience.

`test_edge_cases.py` adds a broad robustness sweep across every layer —
empty/garbage files, mixed date formats, variance-string and bool-flag parsing,
divide-by-zero guards, as-of outside the timeline, the Insufficient-Data floor,
malformed-JSON handling, offline fallbacks, trend direction, deck generation
(incl. long strings & `UNKNOWN` projects), the full offline pipeline, 20-run
determinism, and 3000-task performance.

**Current status: 53/53 passing.**

---

## Design decisions & trade-offs

- **Rules decide, AI explains.** The single most important choice. Throwing a
  spreadsheet at an LLM for a colour would be non-deterministic and unauditable.
  Instead the verdict is a deterministic rules engine; the LLM handles only
  unstructured text and prose. It *structurally cannot* change the score.
- **Missing data is excluded, never scored Green**, with an explicit `UNKNOWN`
  status when too little is computable — honest reporting over false comfort.
- **Anti-hallucination in exec output.** The monthly synthesis is instructed to
  stay qualitative and never invent counts; exact figures come only from the
  deterministic snapshot slide. (This caught and fixed a real "2 of 5 vs 2 of 10"
  hallucination during development.)
- **Model choice `qwen2.5:7b`.** Chosen over a 14B model after benchmarking:
  ~40s/project vs ~3min, with no meaningful quality loss on this task, and an
  Apache-2.0 licence suited to commercial use.
- **Graceful degradation.** Every LLM call has a deterministic fallback, so the
  agent produces a complete report even with Ollama offline.
- **Scheduling kept intentionally lightweight** — the valuable work is the clean,
  idempotent CLI; the timer is a swappable external trigger.

---

## Limitations & future work

- **Budget factor.** Add Factor 6 (budget burn vs plan) once cost data is
  available — the scoring model already supports weighted factors.
- **Progress curve.** Replace the linear expected-progress assumption with an
  S-curve or milestone-weighted baseline when baseline effort data exists.
- **Trend history.** The monthly synthesis is strongest with several weekly
  snapshots; a persistent run history would sharpen "direction of travel".
- **Production scheduler.** Swap the in-process `schedule` loop for
  cron/Airflow/GitHub Actions with alerting on RAG transitions.
- **Model options.** A larger local model (or a hosted one) could be offered as
  an opt-in for richer narratives where latency budget allows.
- **Deck depth.** Add per-project appendix slides and simple trend charts.

---

## Repository layout

```
project-health-agent/
├── docs/RAG_Methodology.md         # Phase 1 deliverable (one page)
├── src/                            # agent modules (config, parser, signals, ...)
├── tests/
│   ├── test_rag.py                 # core RAG logic
│   └── test_edge_cases.py          # robustness / edge-case sweep
├── data/                           # the two sample project plans
├── reports/                        # generated weekly outputs (JSON + Markdown)
├── output/                         # generated monthly .pptx
├── cli.py                          # CLI: run / synth / schedule
├── app.py                          # Streamlit UI
└── requirements.txt
```
