# Team plan — HALO-aware pairs engine

Two-person working agreement: who builds what, and the rules that keep the repo sane.
Principle: **vertical ownership with a data contract in the middle** — each person owns a
workstream end-to-end; the two halves meet at agreed file schemas, and nothing merges
without the other person's review.

---

## 1. Task division

Assign A/B between yourselves by interest — the split is designed so the two streams can
be built in parallel and only touch at the data contract.

### Workstream A — Pairs engine core

| # | Task | Deliverable |
|---|------|-------------|
| A1 | Price data pipeline: daily adjusted closes for the STOXX 600 universe (yfinance), ≥5 years of history, survivorship noted | `data/derived/prices.parquet` |
| A2 | Candidate pair generation: correlation prefilter → cointegration test (Engle–Granger to start), configurable universe/lookback | `src/pairs/formation.py` |
| A3 | Spread model + signals: hedge ratio (rolling OLS first, Kalman later if needed), z-score entry/exit, stop rules, half-life estimation | `src/pairs/spread.py` |
| A4 | Backtester: transaction costs, per-pair ledger, portfolio aggregation, equity curve. Baseline book = **no** HALO constraint | `src/pairs/backtest.py` |

### Workstream B — HALO layer + evaluation

| # | Task | Deliverable |
|---|------|-------------|
| B1 | HALO gap module: pair → percentile gap; formation-time constraint (configurable threshold, default ±10 pctiles) | `src/halo/gap.py` |
| B2 | HALO factor series: daily return of top-quintile minus bottom-quintile HALO baskets; sanity-check that the 2025 re-rating is visible in it | `data/derived/halo_factor.parquet` |
| B3 | Divergence attribution: regress a live spread's move on the HALO factor; veto rule ("don't fade factor-driven divergence") | `src/halo/attribution.py` |
| B4 | Evaluation harness: broken-pair definition, convergence stats, half-life and drawdown comparisons between books | `src/eval/metrics.py` |
| B5 | The money chart: P(convergence) as a function of pair HALO gap | `notebooks/reports/convergence_vs_gap.ipynb` |
| B6 | Score maintenance: quarterly HALO refresh; (stretch) annual historical scores for point-in-time work | existing pipeline |

### Joint (pair-work, not split)

- **Experiment definitions doc before any coding**: what counts as "converged" / "broken",
  test windows (must include the 2025–26 repricing), cost assumptions. One page,
  `docs/experiment-definitions.md`. Prevents definition drift mid-project.
- Final analysis and writeup.
- Review of every PR (see hygiene rules).

### Milestones

| Milestone | Content | Acceptance |
|-----------|---------|------------|
| M0 | Hygiene setup: A does pre-commit + nbstripout + requirements pinning; B does pytest skeleton + data-validation gate | clean checkout runs end-to-end |
| M1 | Data ready: prices + scores aligned on one universe | join produces ≥550 usable names |
| M2 | Baseline unconstrained book backtested | equity curve + per-pair ledger reproducible |
| M3 | HALO-constrained book + side-by-side comparison | broken-pair rate & drawdown table |
| M4 | Factor veto live + convergence-vs-gap chart | the money chart, with confidence bands |
| M5 | Writeup (also the interview artifact) | `docs/results.md` |

---

## 2. Repo hygiene rules

Grounded in problems this repo has actually hit (wrong-company data silently filling a row,
2,000-line notebook diffs, duplicated fetch code, hand-patched CSVs).

1. **Notebooks are for exploration; shared logic lives in `src/`.**
   Any function used by two notebooks, or run more than twice, gets moved to a module and
   imported. (Current example: the Yahoo fetch maps are copy-pasted between
   `datafetching.ipynb` and `data quality.ipynb` — first refactor candidate.)

2. **Notebook diffs must be reviewable.**
   `nbstripout` as a pre-commit hook for all dev notebooks; executed outputs are committed
   only in `notebooks/reports/` (deliverable notebooks). Fix serializer noise once: everyone
   writes notebooks through the same tooling so indentation doesn't churn diffs.

3. **Branch + review flow (lightweight, but non-negotiable).**
   `main` is always runnable. Short-lived branches (`feat/…`, `fix/…`, `data/…`), PR with the
   other person's review, squash merge, no self-merges. Two people = the reviewer is always
   obvious.

4. **Derived data is reproducible, never hand-edited.**
   Raw inputs are immutable and date-stamped (`slpublic_sxxp_YYYYMMDD.csv` style — keep it).
   Every derived CSV/parquet must be regenerable by running the pipeline from a clean
   checkout. Emergency manual patches (the Siemens and GEL episodes) are allowed only if
   coded in the pipeline or disclosed in the README, and removed at the next full run.

5. **Every Yahoo pull is stamped and pinned.**
   Record pull timestamp metadata alongside outputs (sidecar JSON or a `pulled_at` column).
   Pin `yfinance` and `pandas` versions in `requirements.txt` — Yahoo scraping breaks
   silently and version drift is the usual suspect.

6. **Sanity gate at the end of every pipeline run.**
   A small script/test that asserts: 600 rows; no duplicate tickers (the Siemens bug, encoded
   forever as a test); `capex_load` NaN wherever EBITDA ≤ 0; scores in [0,1] with median
   ≈ 0.5; coverage above agreed thresholds. Red gate = don't commit the CSVs.

7. **Regression tests encode past bugs.**
   pytest for core math (`safe_div`, ranking, spread z-score, hedge ratio). Each bug found
   from now on gets a test that would have caught it.

8. **Research log or it didn't happen.**
   `docs/lab-notebook.md`, append-only: date, hypothesis, config + commit hash, result,
   decision. This is also the interview script writing itself.

9. **Commit style.**
   Imperative mood with scope prefix (`engine:`, `halo:`, `data:`, `docs:`). PRs small enough
   to actually review (≲400 lines of real diff; report notebooks exempt).

10. **No spaces in new paths.**
    `snake_case` directories and files from here on (`HALO estimation/` and
    `papers & references/` are grandfathered until a convenient rename) — spaces break
    shell one-liners, imports, and CI globs.

11. **Definition of done.**
    Behavior change and its README/doc update land in the same PR. A result is "done" when
    the other person can reproduce it from a clean checkout with the documented commands.
