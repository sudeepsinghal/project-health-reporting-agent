# RAG Methodology — Project Health Reporting

**Phase 1 deliverable.** How the agent decides whether a project is 🟢 Green,
🟡 Amber, or 🔴 Red. The guiding principle: **the status is a deterministic,
auditable function of the plan data** — the same plan on the same date always
yields the same colour. AI is used only to read free-text and explain the
result; it never decides the colour.

## The signals

A project's risk is scored across **five weighted factors**, each computed
directly from the project plan and each mapped to Green (0) / Amber (1) /
Red (2):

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

## How signals combine into a colour

1. **Weighted risk score.** Each available factor contributes `weight × score`.
   The total is normalised to a 0–1 risk score:
   `risk = Σ(weightᵢ × scoreᵢ) / Σ(weightᵢ × 2)`.
2. **Bands.** `risk < 0.25` → **Green**, `0.25–0.55` → **Amber**, `> 0.55` → **Red**.
3. **Guardrail overrides** (so one severe signal can't be averaged away):
   - Progress **> 25% behind plan** → **forced Red**.
   - Any **overdue critical milestone** → **cannot be Green** (floored to Amber).

## Handling incomplete / messy data

The two sample plans differ hugely in completeness (one has baselines,
milestones and risk flags; the other barely any). The methodology treats data
honestly:

- **A factor is scored only when its data exists.** Missing data is marked
  *unknown and excluded* — the remaining weights re-normalise. **Absent data is
  never scored Green**, so a sparse plan is never flattered into looking healthy.
- **Confidence** is reported alongside every status = the share of factor weight
  we could actually compute (High ≥85%, Medium ≥60%, else Low).
- **An explicit ⚪ "Insufficient Data" (UNKNOWN) status.** If less than **30% of
  the factor weight** is computable (an empty plan, wrong sheet, missing key
  columns), the agent refuses to assign a colour and says so plainly, rather
  than defaulting to a misleading Green. Reporting "we can't rate this yet" is a
  legitimate, safer answer for executive consumption.
- Sentinel/garbage cells (`#UNPARSEABLE`, bad dates, string variances like
  `"-11d"`) are coerced or dropped, never crash the run.

## Assumptions

- **Budget burn is not scored** — neither plan contains cost/spend columns. It
  is documented as a sixth factor to add the moment budget data is supplied.
- **Stakeholder sentiment and comment-derived blockers are advisory context,
  not score inputs.** They are extracted by the LLM from the Comments tab and
  shown in the narrative, but kept out of the numeric score to preserve
  determinism. (Structured On-Hold/At-Risk flags *do* count, via Factor 4.)
- **Expected progress is linear** across the project timeline — a transparent
  simplification; an S-curve baseline could replace it if available.
- **As-of date** defaults to the plan's own "Today's Date"; overridable so the
  agent can be re-run for any reporting week.

## Why deterministic (not "ask the LLM for a colour")

An executive reporting tool must be **consistent, auditable, and cheap to run**.
A rules engine gives the same answer every time and can always point to the
exact factor and threshold behind a verdict. The LLM is reserved for what rules
are bad at — reading messy human comments and writing clear prose — where its
occasional variability is harmless because it cannot move the number.
