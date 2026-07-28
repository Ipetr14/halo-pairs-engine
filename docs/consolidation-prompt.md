# Prompt for Claude Code — consolidate the pairs engine into one notebook

Paste everything below the line into Claude Code from the repository root.

---

## Task

Consolidate this repository's pairs-trading research into a **single runnable notebook** at
`notebooks/halo_pairs_strategy.ipynb`, then delete the notebook and script sprawl it replaces.
The goal is that I can open one file, read every rule of the strategy in order, run it, and see
the results — without opening a `.py` file or a CLI.

Work through the phases below in order. Stop and tell me if any phase can't be completed as
specified rather than working around it.

## Phase 0 — Safety, before deleting anything

1. `git status`. **`notebooks/halo_strategy_2025_2026.ipynb` is untracked** — deleting it is
   unrecoverable. Commit all untracked work first, on a new branch
   `consolidate-notebook`, with a message noting it is a pre-consolidation snapshot.
2. Confirm the working tree is clean before proceeding.
3. Run `pytest` and record the passing baseline. The suite must still pass at the end.

## Phase 1 — Migrate configuration out of the scripts before they are deleted

`scripts/run_halo_books.py` is not a thin wrapper: it holds the frozen experiment
configuration (`MAIN_START = 2021-01-01`, `REPRICING_START = 2025-01-01`,
`PERIOD_END = 2026-07-10`, the `PRIMARY_TASKS` and `SENSITIVITY_TASKS` definitions, the
0.10 / 0.30 gap thresholds, and the cost, leverage and pair-cap defaults). Extract that
configuration verbatim into a single config cell near the top of the new notebook. Cross-check
every value against `docs/experiment-definitions.md`; if the script and the document disagree,
**do not pick one** — surface the conflict to me.

The other four scripts (`fetch_prices.py`, `form_pairs.py`, `generate_signals.py`,
`run_backtest.py`) are thin CLI wrappers over `src/` pipeline functions and carry no unique
logic. Verify that before removing them.

## Phase 2 — Notebook structure

Build `notebooks/halo_pairs_strategy.ipynb` with these sections. Every section opens with a
markdown cell explaining *what the code below does and why*, in plain language — I am reading
this to understand the strategy, not just to run it.

**0. Setup and provenance** — imports, paths, seed, and a printed summary of the data pull
(source, date range, ticker counts) read from `prices_metadata.json`.

**1. HALO score construction** — port the logic from the six `HALO estimation/*.ipynb`
notebooks: the six capital-intensity ratios from `stoxx600_fundamentals_eur.csv`, the capex
sign and positive-EBITDA conventions, percentile ranking, and the equal-weighted composite.
End with an assertion that the recomputed scores reproduce the committed
`HALO estimation/stoxx600_halo_ratios.csv` to within floating-point tolerance. Keep the raw
data-pull steps (Yahoo fundamentals, FX conversion) as clearly-marked optional cells guarded by
a `REFRESH_FUNDAMENTALS = False` flag, so the notebook runs offline by default but the pull is
still documented and runnable.

**2. Price panel** — load `data/derived/prices.parquet`; include an optional refresh cell
guarded by `REFRESH_PRICES = False` that calls `src.data.prices.run_price_pipeline`.

**3. Strategy logic, written inline** — this is the section I care most about. Write the
following as readable, commented functions **in the notebook**, not imported:

- **3a. Pair formation** — overlap requirement, correlation prefilter, Engle–Granger
  cointegration on log prices, formation OLS hedge ratio, half-life from the error-correction
  regression, and the exclusion rules.
- **3b. Spread and signals** — 60-day rolling OLS, rolling z-score, and the entry / convergence
  / stop / time-exit rules as an explicit state machine. Make the next-close execution timing
  obvious in the code, not just in a comment.
- **3c. Portfolio and accounting** — top-20 selection by cointegration p-value then correlation,
  dollar-neutral sizing, 10 bp per leg per side, trade ledger, and daily equity curve.

**4. Verification against `src/`** — after each of 3a–3c, add a cell that runs the corresponding
`src/` function on the same inputs and asserts the inline implementation matches: candidate
pairs, signal series, and the full trade ledger and equity curve. Compare on the numeric
columns with `pandas.testing` and an explicit tolerance. **If they disagree, do not adjust the
tolerance to make it pass** — report the discrepancy to me with a minimal reproducing example.
`src/` stays in the repo as the tested reference implementation.

**5. The three books** — baseline, similar HALO (gap ≤ 0.10), different HALO (gap ≥ 0.30), over
both the main and repricing periods, using the Phase 1 config. Results table with trade counts,
convergence, broken-pair and timeout rates, gross and net return, volatility, Sharpe, and max
drawdown.

**6. Results and charts** — equity curves by book, exit-reason breakdown, convergence and stop
rates by HALO-gap bucket, and the similar-HALO threshold sensitivity grid
(0.05 / 0.10 / 0.15 / 0.20 / 0.30).

**7. Inference** — the pre-registered analysis, computed live: pair-clustered bootstrap at
**1,000 resamples, seed 42** as `docs/experiment-definitions.md` specifies, and the convergence
and stop logistic regressions with pair-clustered standard errors and the pre-registered
controls. Report confidence intervals on the *differences between books*, not only per-book
intervals — overlapping per-book intervals do not establish the absence of a difference.
Reuse `src/analysis/halo.py` here rather than reimplementing the estimators.

**8. Limitations** — port the text from `METHODOLOGY.md`: 2026 score snapshot applied to
historical formations, survivorship bias, public-source data risk, fiscal and FX mismatch,
multiple testing, and simplified execution.

## Phase 3 — Constraints on the notebook

- **No frozen or hardcoded results.** `notebooks/halo_study_reference.ipynb` currently pastes
  bootstrap output in as literal values. Every number in the new notebook must be computed from
  data in that run. This is the single most important constraint.
- **Runs top to bottom from a clean kernel** with no manual steps.
- **Deterministic** — seed 42 everywhere, no unseeded randomness.
- **Fast path available.** The full grid is expensive (67 monthly formations × ~175k candidate
  pairs per formation, across 10 book-period runs). Add a `QUICK_RUN = True` flag at the top
  that restricts to the repricing period and the three primary books, and cache completed runs
  to `data/derived/` so re-execution is cheap. Document the expected runtime of both paths.
- Commit the notebook **with outputs saved**, so the results are readable without running it.

## Phase 4 — Deletion and cleanup

Only after Phase 2 is complete, verified, and committed:

1. Delete `notebooks/halo_gap_analysis.ipynb`, `notebooks/halo_strategy_2025_2026.ipynb`,
   `notebooks/halo_study_reference.ipynb`, `notebooks/pairs_exploration.ipynb`.
2. Delete `scripts/` entirely.
3. Delete the six `HALO estimation/*.ipynb` notebooks, but **keep every CSV in that directory** —
   they are inputs the notebook reads.
4. Keep `src/`, `tests/`, `docs/`, and `papers & references/` untouched.
5. Update `README.md` and `HALO estimation/README.md`: replace all script invocations and
   notebook-order instructions with the single notebook entry point. Leave
   `docs/experiment-definitions.md` and `METHODOLOGY.md` factually intact, but correct any file
   paths that no longer exist.
6. Run `pytest` — it must still pass, since `src/` is unchanged.
7. Final commit on the `consolidate-notebook` branch. Do not merge to main; I will review first.

## What to report back

- Any conflict found in Phase 1 between the script defaults and `docs/experiment-definitions.md`.
- Any mismatch between the inline implementation and `src/` from Phase 4 verification.
- The runtime of the quick path and the full path.
- Anything in the deleted notebooks that contained analysis not carried into the new one.
