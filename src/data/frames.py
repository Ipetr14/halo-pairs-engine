"""Validation and reshaping helpers for the shared price-data contract."""

from __future__ import annotations

from pathlib import Path

import pandas as pd


PRICE_COLUMNS = ("date", "yahoo_ticker", "adjusted_close")


def clean_long_prices(prices: pd.DataFrame) -> pd.DataFrame:
    """Validate and clean long-format adjusted closes without filling gaps."""
    missing = set(PRICE_COLUMNS).difference(prices.columns)
    if missing:
        raise ValueError(f"Price data is missing columns: {sorted(missing)}")

    clean = prices.loc[:, PRICE_COLUMNS].copy()
    clean["date"] = pd.to_datetime(clean["date"], errors="coerce")
    clean["adjusted_close"] = pd.to_numeric(clean["adjusted_close"], errors="coerce")
    clean = clean.dropna(subset=list(PRICE_COLUMNS))
    if clean.duplicated(["date", "yahoo_ticker"]).any():
        raise ValueError("Price data contains duplicate (date, yahoo_ticker) rows")
    return clean.loc[clean["adjusted_close"] > 0]


def long_prices_to_matrix(prices: pd.DataFrame) -> pd.DataFrame:
    """Return a sorted date-by-ticker adjusted-close matrix."""
    clean = clean_long_prices(prices)
    if clean.empty:
        return pd.DataFrame(index=pd.DatetimeIndex([], name="date"))
    return clean.pivot(
        index="date", columns="yahoo_ticker", values="adjusted_close"
    ).sort_index()


def load_price_matrix(
    price_path: Path,
    as_of: str | None = None,
    lookback: int | None = None,
) -> pd.DataFrame:
    """Load the price contract with optional point-in-time and lookback filters."""
    if lookback is not None and lookback < 1:
        raise ValueError("lookback must be positive")

    prices = pd.read_parquet(price_path)
    if as_of is not None:
        if "date" not in prices:
            raise ValueError("Price data is missing columns: ['date']")
        dates = pd.to_datetime(prices["date"], errors="coerce")
        prices = prices.loc[dates <= pd.Timestamp(as_of)]

    return trim_price_matrix(
        long_prices_to_matrix(prices),
        lookback=lookback,
    )


def trim_price_matrix(
    matrix: pd.DataFrame,
    *,
    lookback: int | None = None,
) -> pd.DataFrame:
    """Validate a price matrix and retain its trailing lookback window."""
    if matrix.empty:
        raise ValueError("No valid price observations exist for the requested period")
    if lookback is not None:
        if len(matrix) < lookback:
            raise ValueError(
                f"Only {len(matrix)} price dates are available; "
                f"lookback={lookback} requires more data"
            )
        matrix = matrix.tail(lookback)
    return matrix


def aligned_pair_prices(
    matrix: pd.DataFrame,
    ticker_a: str,
    ticker_b: str,
    *,
    start_exclusive: pd.Timestamp | None = None,
    end_exclusive: pd.Timestamp | None = None,
) -> pd.DataFrame:
    """Return aligned pair prices within optional exclusive date bounds."""
    if ticker_a not in matrix.columns or ticker_b not in matrix.columns:
        return pd.DataFrame(
            columns=["price_a", "price_b"],
            index=pd.DatetimeIndex([], name="date"),
        )

    pair = matrix.loc[:, [ticker_a, ticker_b]]
    if start_exclusive is not None:
        pair = pair.loc[pair.index > start_exclusive]
    if end_exclusive is not None:
        pair = pair.loc[pair.index < end_exclusive]
    return pair.dropna().rename(columns={ticker_a: "price_a", ticker_b: "price_b"})
