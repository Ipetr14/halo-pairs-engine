"""Download and validate daily adjusted-close data for the HALO universe."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
import logging
import time

import pandas as pd
import yfinance as yf

from src.utils import package_versions, write_json


LOGGER = logging.getLogger(__name__)
REQUIRED_UNIVERSE_COLUMNS = {"yahoo_ticker", "halo_score"}


@dataclass(frozen=True)
class DownloadSummary:
    """Machine-readable result of a price-pipeline run."""

    requested_tickers: int
    returned_tickers: int
    usable_tickers: int
    minimum_required_tickers: int
    min_observations: int
    rows_written: int
    failed_tickers: list[str]
    insufficient_history_tickers: list[str]
    first_price_date: str | None
    last_price_date: str | None


def load_halo_universe(path: Path) -> pd.DataFrame:
    """Load a unique, non-empty Yahoo ticker universe from the HALO output."""
    universe = pd.read_csv(path)
    missing = REQUIRED_UNIVERSE_COLUMNS.difference(universe.columns)
    if missing:
        raise ValueError(f"HALO universe is missing columns: {sorted(missing)}")

    universe = universe.loc[:, ["yahoo_ticker", "halo_score"]].copy()
    universe["yahoo_ticker"] = universe["yahoo_ticker"].astype("string").str.strip()
    universe = universe.dropna(subset=["yahoo_ticker", "halo_score"])
    universe = universe.loc[universe["yahoo_ticker"].ne("")]

    duplicated = universe.loc[universe["yahoo_ticker"].duplicated(), "yahoo_ticker"]
    if not duplicated.empty:
        raise ValueError(
            "HALO universe has duplicate Yahoo tickers: "
            + ", ".join(duplicated.head(10).tolist())
        )
    if universe.empty:
        raise ValueError("HALO universe has no tickers with non-missing scores")
    return universe


def _download_batch(tickers: list[str], start: str, end: str) -> pd.DataFrame:
    """Fetch one batch and normalise yfinance's varying column shapes."""
    raw = yf.download(
        tickers=tickers,
        start=start,
        end=end,
        interval="1d",
        auto_adjust=False,
        actions=False,
        group_by="column",
        progress=False,
        threads=True,
    )
    if raw.empty:
        return pd.DataFrame(index=pd.DatetimeIndex([], name="date"), columns=tickers)

    if isinstance(raw.columns, pd.MultiIndex):
        if "Adj Close" not in raw.columns.get_level_values(0):
            raise ValueError("Yahoo response did not include the 'Adj Close' field")
        prices = raw["Adj Close"]
    elif "Adj Close" in raw.columns:
        # yfinance returns a flat frame for a single requested ticker.
        prices = raw[["Adj Close"]].rename(columns={"Adj Close": tickers[0]})
    else:
        raise ValueError("Yahoo response did not include the 'Adj Close' field")

    prices.index = pd.to_datetime(prices.index, utc=True).tz_localize(None)
    prices.index.name = "date"
    return prices.reindex(columns=tickers)


def download_adjusted_closes(
    tickers: list[str],
    start: str,
    end: str,
    batch_size: int = 100,
    pause_seconds: float = 0.25,
    retry_missing: bool = True,
) -> tuple[pd.DataFrame, list[str]]:
    """Return a wide adjusted-close frame and the tickers with no observations.

    Batching avoids one failed Yahoo request discarding the whole universe. Any
    ticker with no data after batch download is retried individually once.
    """
    if batch_size < 1:
        raise ValueError("batch_size must be positive")
    if pause_seconds < 0:
        raise ValueError("pause_seconds cannot be negative")
    if not tickers:
        return pd.DataFrame(index=pd.DatetimeIndex([], name="date")), []

    batches: list[pd.DataFrame] = []
    for offset in range(0, len(tickers), batch_size):
        batch = tickers[offset : offset + batch_size]
        LOGGER.info(
            "Downloading batch %s–%s of %s",
            offset + 1,
            offset + len(batch),
            len(tickers),
        )
        try:
            batches.append(_download_batch(batch, start, end))
        except Exception as error:
            # Individual retries below produce a useful ticker-level failure report.
            LOGGER.warning(
                "Batch failed (%s); retrying its tickers individually", error
            )
            batches.append(
                pd.DataFrame(columns=batch, index=pd.DatetimeIndex([], name="date"))
            )
        if pause_seconds:
            time.sleep(pause_seconds)

    prices = pd.concat(batches, axis=1).reindex(columns=tickers)
    prices = prices.sort_index()
    missing = prices.columns[prices.notna().sum(axis=0).eq(0)].tolist()

    if retry_missing and missing:
        LOGGER.info("Retrying %s tickers with no returned prices", len(missing))
        retries: list[pd.DataFrame] = []
        for ticker in missing:
            try:
                retries.append(_download_batch([ticker], start, end))
            except Exception as error:
                LOGGER.warning("Ticker %s failed on retry: %s", ticker, error)
            if pause_seconds:
                time.sleep(pause_seconds)
        if retries:
            retry_prices = pd.concat(retries, axis=1)
            prices = (
                prices.combine_first(retry_prices).reindex(columns=tickers).sort_index()
            )

    failed = prices.columns[prices.notna().sum(axis=0).eq(0)].tolist()
    return prices, failed


def to_long_prices(prices: pd.DataFrame) -> pd.DataFrame:
    """Convert a date-by-ticker frame to the engine's long-format data contract."""
    long_prices = (
        prices.rename_axis(index="date", columns="yahoo_ticker")
        # pandas 3's stack no longer accepts dropna=True. Missing values are
        # removed explicitly below to keep the long-format contract unchanged.
        .stack()
        .rename("adjusted_close")
        .reset_index()
    )
    long_prices = long_prices.dropna(subset=["adjusted_close"])
    long_prices["date"] = pd.to_datetime(long_prices["date"]).dt.normalize()
    long_prices["adjusted_close"] = long_prices["adjusted_close"].astype(float)
    return long_prices.sort_values(["date", "yahoo_ticker"], ignore_index=True)


def build_metadata(
    summary: DownloadSummary,
    source_universe: Path,
    start: str,
    end: str,
    batch_size: int,
) -> dict[str, Any]:
    """Create the sidecar metadata required to reproduce a Yahoo pull."""
    return {
        "pulled_at_utc": datetime.now(timezone.utc).isoformat(),
        "source": "Yahoo Finance via yfinance",
        "price_field": "adjusted_close",
        "requested_start": start,
        "requested_end_exclusive": end,
        "source_universe": str(source_universe),
        "batch_size": batch_size,
        "package_versions": package_versions("pandas", "pyarrow", "yfinance"),
        "summary": asdict(summary),
        "limitations": [
            "The universe is a 2026 STOXX selection-list approximation and is survivorship-biased.",
            "HALO scores are a 2026 snapshot; historical use is a current-score proxy until point-in-time scores exist.",
            "Yahoo Finance coverage and adjusted-price history can change or be unavailable for individual tickers.",
        ],
    }


def run_price_pipeline(
    universe_path: Path,
    output_path: Path,
    metadata_path: Path,
    start: str,
    end: str,
    min_usable_tickers: int = 550,
    min_observations: int = 252,
    batch_size: int = 100,
    pause_seconds: float = 0.25,
    retry_missing: bool = True,
) -> DownloadSummary:
    """Fetch, validate, and persist the daily adjusted-close price dataset."""
    if date.fromisoformat(start) >= date.fromisoformat(end):
        raise ValueError("start must be earlier than end")
    if min_usable_tickers < 1 or min_observations < 1:
        raise ValueError("minimum ticker and observation thresholds must be positive")

    universe = load_halo_universe(universe_path)
    tickers = universe["yahoo_ticker"].tolist()
    prices, failed = download_adjusted_closes(
        tickers=tickers,
        start=start,
        end=end,
        batch_size=batch_size,
        pause_seconds=pause_seconds,
        retry_missing=retry_missing,
    )
    observations = prices.notna().sum(axis=0)
    insufficient = observations.loc[
        (observations > 0) & (observations < min_observations)
    ].index.tolist()
    usable = observations.loc[observations >= min_observations].index.tolist()
    long_prices = to_long_prices(prices)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    long_prices.to_parquet(output_path, index=False)
    summary = DownloadSummary(
        requested_tickers=len(tickers),
        returned_tickers=len(tickers) - len(failed),
        usable_tickers=len(usable),
        minimum_required_tickers=min_usable_tickers,
        min_observations=min_observations,
        rows_written=len(long_prices),
        failed_tickers=failed,
        insufficient_history_tickers=insufficient,
        first_price_date=(
            str(long_prices["date"].min().date()) if not long_prices.empty else None
        ),
        last_price_date=(
            str(long_prices["date"].max().date()) if not long_prices.empty else None
        ),
    )
    write_json(
        metadata_path,
        build_metadata(summary, universe_path, start, end, batch_size),
    )
    return summary
