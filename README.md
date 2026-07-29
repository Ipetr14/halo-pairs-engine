# equity-pairs-signal-engine

A research-oriented tool for monitoring and trading stock pairs whose prices temporarily diverge from their historical relationship.

## Entry point: the notebook

Everything in this repository — the HALO score, the price panel, the pair-formation
and spread/signal strategy logic, the three pre-registered books, the results,
and the pre-registered inference — runs from a single notebook:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
jupyter notebook notebooks/halo_pairs_strategy.ipynb
```

Run it top to bottom from a clean kernel. It is deterministic (seed 42
throughout) and runs fully offline by default, reading the committed data
snapshots in `HALO estimation/*.csv` and `data/derived/prices.parquet`. Two
flags at the top of the notebook control cost and scope:

- `QUICK_RUN` (default `True`): restricts the walk-forward backtests to the
  HALO-repricing period (2025-01-01 onward) and the three primary books. Set to
  `False` for the full 2021–2026 grid plus the five-point HALO-gap sensitivity
  sweep — expensive (tens of minutes from a cold cache; near-instant once
  `data/derived/halo_books/` is populated, since completed runs are cached
  there and reused automatically whenever the configuration matches).
- `REFRESH_FUNDAMENTALS` / `REFRESH_PRICES` (default `False`): pull fresh data
  from Yahoo Finance instead of reading the committed snapshots. Needs network
  access; not required to reproduce the notebook's results.

The notebook is committed with its outputs saved, so the results are readable
without running anything.

## HALO estimation

The [`HALO estimation/`](HALO%20estimation/) directory holds the committed
fundamentals and score CSVs that the notebook reads (`stoxx600_universe.csv`,
`stoxx600_fundamentals_eur.csv`, `stoxx600_halo_ratios.csv`, and related
intermediate files). Section 1 of `notebooks/halo_pairs_strategy.ipynb` computes
the HALO score from these files and is the current documentation of that
pipeline; see [`HALO estimation/README.md`](HALO%20estimation/README.md) for
the data-file schema and provenance notes.

## Strategy summary

Formation, trading rules, costs, and the three-book HALO-gap design are frozen
in [`docs/experiment-definitions.md`](docs/experiment-definitions.md); the
underlying research motivation and known limitations are in
[`METHODOLOGY.md`](METHODOLOGY.md). Briefly: the strategy re-forms candidate
pairs monthly from a 252-day lookback (correlation prefilter, then
Engle–Granger cointegration on log prices), trades a 60-day rolling-OLS spread
with entry/exit/stop/time rules, sizes positions dollar-neutral across up to 20
concurrent pairs, and charges 10 bp per leg per side. The Baseline book applies
no HALO constraint; Similar HALO requires `halo_gap <= 0.10`; Different HALO
requires `halo_gap >= 0.30`.

## Tested reference implementation

`src/` holds the tested implementation that the notebook verifies its inline
strategy logic against on every run (Section 4), and that its pre-registered
inference reuses directly (Section 7):

- `src/data/prices.py` — Yahoo Finance price pipeline.
- `src/pairs/formation.py` — candidate-pair formation.
- `src/pairs/spread.py` — rolling spread and signal state machine.
- `src/pairs/backtest.py` — walk-forward portfolio simulation and accounting.
- `src/analysis/halo.py` — pair-clustered bootstrap and the convergence/stop
  logistic regressions.

Run its unit tests with:

```bash
python -m pytest
```
