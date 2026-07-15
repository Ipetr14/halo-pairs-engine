# equity-pairs-signal-engine

A research-oriented tool for monitoring and trading stock pairs whose prices temporarily diverge from their historical relationship.

## HALO estimation

The [`HALO estimation/`](HALO%20estimation/) directory contains a full pipeline to compute HALO (capital-intensity) scores for the STOXX Europe 600 universe. See [`HALO estimation/README.md`](HALO%20estimation/README.md) for setup, notebook order, methodology, and output schema.

## Price data pipeline

The pairs engine consumes long-format daily adjusted closes for the committed HALO
universe. After installing the pinned dependencies, run:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python scripts/fetch_prices.py --start 2020-01-01
```

This downloads Yahoo Finance adjusted-close history in batches and writes:

- `data/derived/prices.parquet` — columns: `date`, `yahoo_ticker`,
  `adjusted_close`.
- `data/derived/prices_metadata.json` — requested dates, package versions,
  failures, coverage, and known data limitations.

The command exits non-zero when fewer than 550 tickers have at least 252 daily
observations. Use `--allow-below-minimum` only to inspect an incomplete pull.
Prices are sourced from Yahoo Finance via `yfinance`; they are suitable for the
research prototype but should be validated before any production use.

## Candidate-pair formation

After fetching prices, form a point-in-time candidate-pair snapshot with the
agreed first-pass definitions: 252 trading-day formation window, absolute return
correlation of at least 0.60, then Engle–Granger cointegration p-value at most
0.05.

```bash
python -m pip install -r requirements.txt
python scripts/form_pairs.py
```

The output `data/derived/candidate_pairs.parquet` contains accepted pairs and
their correlation, cointegration statistic and p-value, OLS hedge ratio,
intercept, estimated formation-spread half-life in trading observations, and
formation-window details. Pairs with invalid or non-mean-reverting half-life
estimates are counted in metadata and excluded. Pass `--as-of YYYY-MM-DD` to recreate
a historical formation snapshot. The backtester will later call the same logic
on each monthly formation date; this command is the initial inspection tool.

## Spread model and signals

Generate a monitoring signal series for formed pairs with a 60-day rolling OLS
hedge ratio and z-score. Each signal row carries the pair's formation-period
half-life for downstream evaluation. The default emits only dates *after* each
pair's formation date, while retaining the minimum preceding history needed to
warm the rolling estimates. This prevents a selected-later pair from being
presented as a historical backtest without delaying its first valid live signal.

```bash
python scripts/generate_signals.py
```

The configuration defaults are: entry at absolute z-score 2.0, convergence exit
at 0.5, stop at 3.5, and 60-trading-day maximum holding period. Signals are
observed at a close and are executable at the next available close. Use
`--include-formation-history` only to inspect the calculations; it is not valid
backtest data.

## Baseline backtest

Run the no-HALO baseline book with monthly walk-forward pair formation:

```bash
python scripts/run_backtest.py --start 2025-01-01 --end 2026-07-10
```

For each month, the command forms pairs using only the preceding 252 trading
days, selects up to 20 positive-hedge-ratio candidates by cointegration p-value,
and applies next-close execution with 10 bp per traded leg. New entries stop at
the next monthly reformation, but open positions run to their own convergence,
stop, or time exits rather than being force-closed each month. It writes a
per-trade ledger with formation statistics, costs, half-life, and adverse and
favourable excursions; a daily gross/net marked-to-market equity curve with
exposure; formation history; and reproducibility metadata to
`data/derived/baseline_backtest/`. The summary includes gross and net return,
annualised volatility, Sharpe ratio, drawdown, exposure time, convergence,
broken-pair, timeout, and net-win rates. Trades still open on the requested end
date are closed at the last available close and labelled `end_of_backtest`.

## Pre-registered M3 HALO gap study

The planned `scripts/run_halo_books.py` entry point will run the pre-registered
HALO gap comparison. Its anticipated usage is:

```bash
python scripts/run_halo_books.py \
  --start 2021-01-01 \
  --end 2026-07-10 \
  --repricing-start 2025-01-01 \
  --bootstrap-resamples 1000 \
  --seed 42
```

The run will join `HALO estimation/stoxx600_halo_ratios.csv` to prices on
`yahoo_ticker` and compare the unconstrained Baseline book with Similar HALO
(`halo_gap <= 0.10`) and Different HALO (`halo_gap >= 0.30`) books. All other
trading settings remain identical. The detailed metrics, models, sensitivity
thresholds, and known data limitations are fixed in
[`docs/experiment-definitions.md`](docs/experiment-definitions.md).

Expected derived artifacts under `data/derived/halo_gap_study/` are:

- `book_metrics.csv` — period-by-book primary and supporting metrics;
- `trade_ledger.parquet` and `equity_curves.parquet` — book-labelled trade and
  daily portfolio records;
- `bootstrap_comparisons.csv` — pair-clustered book comparisons;
- `logistic_models.csv` — convergence and stop model estimates;
- `gap_sensitivity.csv` — Similar HALO maximum-gap sensitivity results; and
- `run_metadata.json` — frozen configuration, source details, exclusions, and
  reproducibility metadata.

These paths describe the intended interface for the not-yet-implemented runner;
no M3 performance result is claimed here.
