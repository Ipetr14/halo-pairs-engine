## A1 — Price data pipeline

  - Built the Yahoo Finance adjusted-close pipeline in src/data/prices.py.
  - Used the HALO STOXX 600 universe and its yahoo_ticker identifiers.
  - Added batched Yahoo downloads to reduce request failures.
  - Added one-ticker retries for missing or failed batch results.
  - Normalized yfinance’s single-ticker and multi-ticker response formats.
  - Produced the agreed long-format price contract:
      - date
      - yahoo_ticker
      - adjusted_close

  - Added validation for:
      - Missing universe columns.
      - Empty universes.
      - Blank tickers.
      - Missing HALO scores.
      - Duplicate Yahoo tickers.
      - Invalid date ranges.
      - Invalid batch sizes and pause values.
      - Minimum ticker and observation thresholds.

  - Added the M1 coverage gate requiring at least 550 usable names.
  - Recorded failed and insufficient-history tickers.
  - Added price-pull metadata containing:
      - Pull timestamp.
      - Requested date range.
      - Source universe.
      - Package versions.
      - Coverage statistics.
      - Known limitations.

  - Explicitly documented survivorship bias and the current-score look-ahead limitation.
  - Generated more than six years of history, from 2020-01-01 through 2026-07-10.
  - Achieved 592 usable tickers, passing the ≥550 M1 requirement.
  - Created shared price validation and reshaping utilities in src/data/frames.py.

  ## A2 — Candidate-pair formation

  - Implemented candidate generation in src/pairs/formation.py.
  - Added configurable:
      - Formation lookback.
      - Correlation threshold.
      - Cointegration p-value threshold.
      - Minimum overlapping observations.
      - Point-in-time as_of date.

  - Used daily returns for the correlation prefilter.
  - Used absolute Pearson correlation with the default 0.60 threshold.
  - Restricted calculations to the upper triangle so each pair is tested once.
  - Applied pairwise missing-data alignment without forward-filling prices.
  - Applied the Engle–Granger cointegration test to log prices.
  - Estimated the formation-period OLS intercept and hedge ratio.
  - Recorded:
      - Formation dates.
      - Return and price observation counts.
      - Correlation.
      - Cointegration statistic and p-value.
      - Cointegration critical values.
      - Hedge ratio.
      - Intercept.
      - Half-life.

  - Excluded pairs with invalid half-life estimates.
  - Added counts for:
      - Eligible tickers.
      - Correlation candidates.
      - Cointegration tests.
      - Cointegration errors.
      - Invalid half-life exclusions.
      - Accepted pairs.

  - Sorted accepted pairs by cointegration p-value and correlation.
  - Produced 102 candidates in the current formation snapshot.
  - Removed a second unnecessary read of the full price parquet.
  - Removed a repeated return calculation inside each pair test.

  ## A3 — Spread model and trading signals

  - Implemented the rolling spread model in src/pairs/spread.py.
  - Added configurable rolling OLS estimation.
  - Used log prices for hedge-ratio estimation.
  - Calculated:
      - Rolling hedge ratio.
      - Rolling intercept.
      - Spread.
      - Spread mean.
      - Spread standard deviation.
      - Spread z-score.

  - Implemented the agreed signal rules:
      - Entry when abs(z) >= 2.0.
      - Convergence exit when abs(z) <= 0.5.
      - Stop when abs(z) >= 3.5.
      - Time exit after 60 trading observations.
      - No overlapping position in the same pair.

  - Supported both long-spread and short-spread positions.
  - Added explicit state columns:
      - position_before
      - position_after
      - holding_days
      - signal
      - exit_reason

  - Enforced next-available-close execution semantics.
  - Added formation-spread half-life estimation using:

    delta_spread_t = alpha + speed × spread_(t-1)

    with:

    half_life = -ln(2) / speed

  - Treated insufficient, degenerate, divergent, and non-mean-reverting estimates as invalid.
  - Carried half-life into candidate, signal, and ledger outputs.
  - Corrected the standalone signal pipeline so it:
      - Uses formation history only to warm rolling estimates.
      - Starts its trading state flat after formation.
      - Emits only post-formation signal rows.
      - Does not delay live signals by discarding required warm-up history.

  - Optimized signal generation by pivoting the full price dataset once rather than scanning approximately one million long-format
    rows separately for every pair.

  - Limited rolling calculations to the minimum required warm-up history.
  - Reduced the current real signal-pipeline runtime to approximately 1.7 seconds.

  ## A4 — Baseline backtester

  - Implemented the no-HALO baseline book in src/pairs/backtest.py.
  - Added monthly walk-forward formation.
  - Ensured every formation window uses only prices available before its formation date.
  - Used a default 252-trading-day formation lookback.
  - Selected up to 20 candidates per formation period.
  - Applied the positive-hedge-ratio rule.
  - Assigned equal gross exposure to selected pairs.
  - Used 1.0× configured portfolio gross leverage.
  - Executed signals at the next available close.
  - Closed positions at:
      - Convergence.
      - Stop.
      - Maximum holding period.
      - Monthly reformation.
      - End of the requested evaluation window.

  - Fixed the bug that allowed the final formation window to trade beyond the requested backtest end date.
  - Distinguished end_of_backtest exits from monthly reformation exits.
  - Correctly classified time, reformation, and end-of-backtest exits as timed out.
  - Applied the agreed 10 bp cost to each leg on entry and exit.
  - Excluded short borrow, funding, taxes, and market impact as documented.

  ### Trade ledger

  The ledger now records:

  - Formation start, end, and trading date.
  - Pair tickers.
  - Formation correlation.
  - Return and price observations.
  - Cointegration statistic and p-value.
  - Formation hedge ratio and intercept.
  - Half-life.
  - Entry and exit signal dates.
  - Entry and exit execution dates.
  - Entry and exit z-scores.
  - Entry rolling hedge ratio.
  - Entry and exit prices for both legs.
  - Trade direction.
  - Gross notional.
  - Entry and exit costs.
  - Gross and net P&L.
  - Gross and net return.
  - Maximum adverse excursion.
  - Maximum favourable excursion.
  - Holding period in aligned trading observations.
  - Exit reason.

  ### Portfolio accounting

  - Added daily gross P&L.
  - Added daily costs.
  - Added daily net P&L.
  - Added daily gross exposure.
  - Added gross and net equity curves.
  - Added drawdown series.
  - Ensured ledger gross P&L reconciles exactly with portfolio gross P&L.
  - Ensured ledger costs reconcile exactly with daily portfolio costs.
  - Ensured ledger net P&L reconciles exactly with the equity curve.
  - Reduced memory use by retaining only entry-to-exit price paths for simulated trades.

  ### Performance summary

  Added:

  - Trade count.
  - Unique pair count.
  - Gross P&L and return.
  - Net P&L and return.
  - Annualized volatility.
  - Sharpe ratio.
  - Maximum drawdown.
  - Exposure time.
  - Average gross exposure.
  - Maximum gross exposure.
  - Convergence rate.
  - Broken-pair rate.
  - Timed-out rate.
  - Reformation-exit rate.
  - End-of-backtest-exit rate.
  - Net-win rate.
  - Median holding period.
  - Median half-life.

  ### Reproducibility metadata

  The backtest metadata now records:

  - Schema version.
  - Creation timestamp.
  - Book name.
  - Source price path.
  - Price-pull timestamp and range.
  - Git commit.
  - Dirty-worktree status.
  - Package versions.
  - Universe size.
  - Evaluation-date count.
  - Complete backtest and signal configuration.
  - Summary results.
  - Metric definitions.
  - Cost exclusions.
  - Known limitations.

  ## Testing and regression protection

  - Expanded the suite from 3 to 22 fast tests.
  - Added price-contract tests for:
      - Long-to-wide round trips.
      - Duplicate date/ticker detection.
      - Point-in-time filtering.
      - Lookback filtering.
      - Pair alignment.
      - Missing observations.

  - Added universe tests for:
      - Ticker trimming.
      - Missing-score removal.
      - Duplicate ticker rejection.

  - Added formation tests for:
      - Complete candidate output.
      - OLS hedge-ratio recovery.
      - Observation counts.
      - Invalid half-life exclusion.

  - Added spread tests for:
      - Known hedge-ratio recovery.
      - Known half-life recovery.
      - Invalid and insufficient half-life cases.
      - Convergence exits.
      - Stop exits.
      - Time exits.
      - Formation-history warm-up without pre-formation trading state.

  - Added backtest tests for:
      - Next-close execution.
      - Two-leg costs.
      - MAE and MFE.
      - Trading-day holding periods.
      - Ledger/equity reconciliation.
      - Timeout classification.
      - Requested end-date enforcement.
      - Compact entry-to-exit trade paths.

  - All 22 tests currently pass in roughly 0.4 seconds.
  - Ruff linting passes.
  - Byte-compilation passes.
  - All four command-line scripts load and expose working help output.

  ## General cleanup

  - Added shared metadata helpers in src/utils.py.
  - Removed repeated package-version and JSON-writing implementations.
  - Removed repeated price cleaning, pivoting, and pair-alignment implementations.
  - Applied consistent formatting across source files, scripts, and tests.
  - Improved names, docstrings, constants, line lengths, and function boundaries.
  - Preserved the established parquet and metadata contracts.
  - Updated README.md and docs/experiment-definitions.md alongside behavior changes.