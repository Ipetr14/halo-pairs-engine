# Experiment definitions — HALO-aware pairs engine

## Purpose

This document is the contract for the first research experiment. It fixes the
definitions and assumptions that both workstreams must use, so the baseline and
HALO-aware books differ only where the experiment explicitly says they should.

**Research question:** does restricting a statistical-arbitrage pairs strategy
to companies with similar HALO scores reduce broken pairs and/or improve
risk-adjusted outcomes?

Values marked **provisional** are sensible first-pass defaults. Change them only
through a documented experiment revision; do not change them mid-run.

## Data and universe

- **Equity universe:** the 600 names in `HALO estimation/stoxx600_halo_ratios.csv`,
  joined to daily adjusted-close prices by `yahoo_ticker`.
- **Price source:** Yahoo Finance via `yfinance`. Store raw pull metadata beside
  the derived output: pull time, requested date range, package versions, and
  failed or missing tickers.
- **Price field:** daily adjusted close. This incorporates splits and dividends
  as supplied by Yahoo Finance.
- **Price history:** at least five years, subject to availability.
- **Usable name:** a ticker with a non-missing HALO score and sufficient adjusted
  close observations for the formation window. M1 is accepted only when the
  joined universe has at least 550 usable names.
- **Survivorship limitation:** the current universe is a 2026 STOXX selection-list
  approximation, not historical membership. Results must be labelled
  *survivorship-biased* until point-in-time universes are added.
- **HALO score:** `halo_score` in [0, 1], calculated from six capital-intensity
  percentile ranks. Higher means more capital-intensive. The current file is a
  2026 snapshot, so historical tests use a current-score proxy until B6 provides
  historical point-in-time scores. This is a material look-ahead limitation and
  must be disclosed in every report.

## Dates and walk-forward schedule

- **Required evaluation period:** includes 2025-01-01 through the latest
  available date, including the 2025–26 HALO repricing episode.
- **Recommended initial pull:** 2020-01-01 through the latest available date.
- **Formation window (provisional):** trailing 252 trading days.
- **Reformation cadence (provisional):** monthly, on the first trading day of
  each month. Pair selection uses only observations available before that date.
- **Trading window (provisional):** from each formation date until the next
  monthly formation date. Open positions are closed and eligibility is refreshed
  at reformation.

No future price, score, or constituent information may be used when forming a
pair or generating a signal for a date.

## Pair formation

Formation is identical for the baseline and HALO-aware books, except for the
HALO constraint below.

1. Calculate daily log returns over the formation window.
2. Apply a correlation prefilter: absolute Pearson correlation at least **0.60
   (provisional)**, using at least **220 overlapping price observations
   (provisional)**.
3. Test surviving pairs with the Engle–Granger cointegration test on log prices.
4. A pair is eligible when its cointegration p-value is at most **0.05
   (provisional)**.
5. Estimate the initial hedge ratio by OLS over the same formation window. The
   spread is `log(price_A) - hedge_ratio × log(price_B)`.
6. Record all formation inputs and outputs per pair: window dates, observations,
   correlation, p-value, hedge ratio, HALO scores, and HALO gap.

The first implementation may cap the selected pairs to avoid accidental
concentration; if so, the cap and selection order must be recorded in the run
configuration before execution.

## Trading rules

- **Hedge ratio:** rolling OLS using the trailing 60 trading days
  **(provisional)**; do not use a Kalman filter in the first experiment.
- **Z-score:** current spread minus its trailing-60-day mean, divided by its
  trailing-60-day standard deviation **(provisional)**.
- **Entry:** open a dollar-neutral position when `abs(z-score) >= 2.0`
  **(provisional)**. For a positive z-score, short A and buy B; reverse for a
  negative z-score.
- **Convergence exit:** close when `abs(z-score) <= 0.5` **(provisional)**.
- **Stop exit:** close when `abs(z-score) >= 3.5` **(provisional)**.
- **Time exit:** close after 60 trading days **(provisional)**, or at the monthly
  reformation date, whichever comes first.
- **Evaluation-end exit:** a position still open on the requested final date is
  closed at that date's last available pair close and labelled `end_of_backtest`.
- **Position sizing:** equal gross exposure per active pair, dollar-neutral at
  entry. **Initial provisional configuration:** maximum 20 concurrent pairs and
  1.0× gross portfolio exposure; each selected pair receives one twentieth of
  gross exposure. Both values are recorded in the run configuration.
- **No overlap:** only one position may be open for a given pair at once.

Signals are executed at the next available adjusted close after they are
observed. This deliberately avoids same-close look-ahead.

## Costs and accounting

- **Transaction cost (provisional):** 10 basis points per traded leg per side
  (20 bp to enter a two-leg pair and 20 bp to exit it; 40 bp round trip).
- **Short borrow, funding, taxes, and market impact:** excluded from the initial
  experiment and explicitly reported as exclusions.
- **Ledger:** each trade records entry/exit dates and prices, direction, hedge
  ratio, gross and net P&L, costs, holding days, maximum adverse excursion,
  maximum favourable excursion, exit reason, and formation statistics. Holding
  days count aligned trading-price transitions. Excursions are gross
  marked-to-market returns relative to the pair's allocated gross notional.

## Definitions of outcomes

| Outcome | Definition |
|---|---|
| **Converged trade** | A trade whose first exit is the convergence exit (`abs(z) <= 0.5`) before a stop, time exit, or reformation exit. |
| **Broken trade** | A trade whose first exit is the stop exit (`abs(z) >= 3.5`). |
| **Timed-out trade** | A trade closed by the 60-day limit, reformation, or evaluation end, without first converging or stopping. This is reported separately; it is not silently counted as converged. |
| **Win** | Net P&L after transaction costs is positive. A win is not the same as convergence. |
| **Half-life** | Estimated from the formation-period regression `delta_spread_t = alpha + speed × spread_(t-1)` as `-ln(2) / speed`, in trading observations. A non-negative speed, degenerate spread, or insufficient sample is recorded as missing and does not qualify a pair unless a later configuration explicitly sets a rule. |

## Books to compare

All parameters, price data, formation dates, sizing, and costs are the same in
both books.

| Book | Pair eligibility |
|---|---|
| **Baseline** | Correlation and cointegration rules only. No HALO constraint. |
| **HALO-constrained** | Baseline rules plus `abs(halo_score_A - halo_score_B) <= 0.10` (10 percentile points; provisional default). |
| **HALO-factor veto** *(M4)* | HALO-constrained rules plus a veto when the live spread move is materially explained by the daily high-HALO minus low-HALO factor. The regression window and veto threshold must be defined before this book is run. |

The HALO-gap threshold is a formation-time rule: it must not be changed because
of how a particular later trade performed.

## Required evaluation outputs

For each book and each evaluation window, produce:

- trade count, pair count, and exposure time;
- gross and net return, annualised volatility, Sharpe ratio, and maximum drawdown;
- convergence, broken-pair, timed-out, and net-win rates;
- median and distribution of holding period and estimated half-life;
- per-pair ledger and portfolio equity curve;
- comparison table: baseline minus HALO-constrained outcomes;
- `P(convergence)` by HALO-gap bucket with confidence intervals for the final
  convergence-vs-gap chart.

M3 is accepted when the comparison includes at least broken-pair rate and
drawdown. M4 adds the factor-veto results and confidence bands to the money
chart.

## Reproducibility and decision log

Every run must save a versioned configuration and output metadata containing the
git commit, data pull timestamps, universe size, exclusions, package versions,
and all provisional values above. Record the hypothesis, result, and decision in
the append-only `docs/lab-notebook.md`.

## Open decisions before the first baseline run

1. Confirm the provisional thresholds and cost assumption with both owners.
2. Set the portfolio maximum number of concurrent pairs and gross leverage.
3. **Resolved for v1:** invalid half-life estimates exclude a pair, following the outcome definition above.
4. Set the HALO-factor regression window and materiality/veto threshold before M4.
