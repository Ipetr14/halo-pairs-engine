# Experiment definitions — HALO-aware pairs engine

## Purpose

This document is the contract for the first research experiment. It fixes the
definitions and assumptions that both workstreams must use, so the baseline and
HALO-aware books differ only where the experiment explicitly says they should.

**Research question:** does restricting a statistical-arbitrage pairs strategy
to companies with similar HALO scores reduce broken pairs and/or improve
risk-adjusted outcomes?

Values marked **provisional** are sensible first-pass defaults. Change them only
through a documented experiment revision; do not change them mid-run. The M3
pre-registration below freezes the stated values for that study.

## Data and universe

- **Equity universe:** the 600 names in `HALO estimation/stoxx600_halo_ratios.csv`,
  joined to daily adjusted-close prices by `yahoo_ticker`.
- **Price source:** Yahoo Finance via `yfinance`. Store raw pull metadata beside
  the derived output: pull time, requested date range, package versions, and
  failed or missing tickers.
- **Price field:** daily adjusted close. This incorporates splits and dividends
  as supplied by Yahoo Finance.
- **Price history:** at least five years, subject to availability.
- **Usable name:** a ticker with sufficient adjusted-close observations for the
  formation window. HALO-score availability is recorded separately. M1 is
  accepted only when at least 550 joined names have both sufficient observations
  and a non-missing HALO score.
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
- **Trading window (provisional):** new entries are allowed from each formation
  date until the next monthly formation date. Open positions are not closed at
  reformation: they run to their own convergence, stop, or time exits. A pair
  re-selected while it still has an open position may not open a second one.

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
- **Time exit:** close after 60 trading days **(provisional)**. Positions are
  not force-closed at the monthly reformation date.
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

- **Transaction cost (provisional):** 10 basis points of each leg's traded
  notional per side. Because each leg carries half the pair's gross notional,
  entering a two-leg pair costs 10 bp of pair gross notional, and a full round
  trip costs 20 bp of pair gross notional.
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
| **Converged trade** | A trade whose first exit is the convergence exit (`abs(z) <= 0.5`) before a stop or time exit. |
| **Broken trade** | A trade whose first exit is the stop exit (`abs(z) >= 3.5`). |
| **Timed-out trade** | A trade closed by the 60-day limit or evaluation end, without first converging or stopping. This is reported separately; it is not silently counted as converged. |
| **Win** | Net P&L after transaction costs is positive. A win is not the same as convergence. |
| **Half-life** | Estimated from the formation-period regression `delta_spread_t = alpha + speed × spread_(t-1)` as `-ln(2) / speed`, in trading observations. A non-negative speed, degenerate spread, or insufficient sample is recorded as missing and does not qualify a pair unless a later configuration explicitly sets a rule. |

## M3 pre-registration — HALO gap study

This section records the M3 design before results are produced. M3 uses
`HALO estimation/stoxx600_halo_ratios.csv` as its score source, joined to prices
on `yahoo_ticker`. For a pair,
`halo_gap = abs(halo_score_A - halo_score_B)`.

### Books and periods

| Book | Pair eligibility |
|---|---|
| **Baseline** | Correlation and cointegration rules only; no HALO-score or HALO-gap constraint. |
| **Similar HALO** | Baseline rules plus `halo_gap <= 0.10`. |
| **Different HALO** | Baseline rules plus `halo_gap >= 0.30`. |

The Similar HALO and Different HALO books exclude pairs for which either score
is missing. The Baseline book does not impose this exclusion. HALO-gap
eligibility is evaluated at formation and must not be changed in response to
later trade performance.

- **Main evaluation period:** 2021-01-01 through 2026-07-10.
- **HALO repricing subperiod:** 2025-01-01 through 2026-07-10.

All three books use identical price data, formation dates, candidate ranking,
trading rules, execution timing, position sizing, costs, and portfolio
accounting. Only the book eligibility rules above differ. The numeric
configuration in this document is frozen for M3 before results are inspected.

### Primary metrics and inference

The pre-registered primary metrics are broken-pair rate, convergence rate, and
net Sharpe ratio, reported for each book in both evaluation periods.
Uncertainty in book comparisons is estimated with a pair-clustered bootstrap
using 1,000 resamples and random seed 42.

Two trade-level logistic models are fitted: one for convergence and one for a
stop exit. Each model uses `halo_gap` as the explanatory variable and controls
for formation-period cointegration p-value, correlation, estimated half-life,
and a same-country indicator.

As a threshold sensitivity analysis, rerun the Similar HALO book with maximum
HALO gaps of 0.05, 0.10, 0.15, 0.20, and 0.30. These are pre-specified
sensitivity runs, not thresholds selected after viewing performance.

### Limitations

The HALO scores are a current snapshot applied to historical periods, creating
look-ahead bias. The 2026 STOXX universe approximation also creates survivorship
bias. M3 results must carry both limitations and must not be described as a
point-in-time investable backtest.

The **HALO-factor veto** is reserved for M4: it adds a veto to the Similar HALO
book when the live spread move is materially explained by the daily high-HALO
minus low-HALO factor. Its regression window and veto threshold must be defined
before that book is run.

## Required evaluation outputs

For each book and each evaluation window, produce:

- trade count, pair count, and exposure time;
- gross and net return, annualised volatility, Sharpe ratio, and maximum drawdown;
- convergence, broken-pair, timed-out, and net-win rates;
- median and distribution of holding period and estimated half-life;
- per-pair ledger and portfolio equity curve;
- comparison tables for Baseline, Similar HALO, and Different HALO outcomes;
- `P(convergence)` by HALO-gap bucket with confidence intervals for the final
  convergence-vs-gap chart.

M3 is accepted when both pre-registered periods include the three primary
metrics, the pair-clustered bootstrap, both logistic models, and the threshold
sensitivity analysis. M4 adds the factor-veto results and confidence bands to
the money chart.

## Reproducibility and decision log

Every run must save a versioned configuration and output metadata containing the
git commit, data pull timestamps, universe size, exclusions, package versions,
and all provisional values above. Record the hypothesis, result, and decision in
the append-only `docs/lab-notebook.md`.

## Open decisions before the first baseline run

1. Document any revision to the remaining provisional thresholds or cost
   assumption before a non-M3 run; M3 uses the frozen values above.
2. Set the portfolio maximum number of concurrent pairs and gross leverage.
3. **Resolved for v1:** invalid half-life estimates exclude a pair, following the outcome definition above.
4. Set the HALO-factor regression window and materiality/veto threshold before M4.
