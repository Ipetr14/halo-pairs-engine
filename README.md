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
