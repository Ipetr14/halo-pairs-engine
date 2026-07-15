"""Walk-forward candidate-pair formation using correlation and cointegration."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any
import json
import logging

import numpy as np
import pandas as pd
from statsmodels.tsa.stattools import coint

from src.pairs.spread import estimate_half_life


LOGGER = logging.getLogger(__name__)
REQUIRED_PRICE_COLUMNS = {"date", "yahoo_ticker", "adjusted_close"}


@dataclass(frozen=True)
class FormationSummary:
    """Counts and thresholds from a candidate-pair formation run."""

    input_rows: int
    input_tickers: int
    eligible_tickers: int
    formation_start: str
    formation_end: str
    formation_observations: int
    correlation_candidates: int
    cointegration_tests: int
    cointegration_errors: int
    invalid_half_life_estimates: int
    accepted_pairs: int
    correlation_threshold: float
    cointegration_pvalue_threshold: float
    minimum_price_observations: int


def load_price_matrix(price_path: Path, as_of: str | None, lookback: int) -> pd.DataFrame:
    """Load adjusted closes and return the trailing formation-period matrix.

    The matrix is intentionally not globally forward-filled: holidays and
    suspensions remain missing and are handled pairwise in the statistical tests.
    """
    prices = pd.read_parquet(price_path)
    missing = REQUIRED_PRICE_COLUMNS.difference(prices.columns)
    if missing:
        raise ValueError(f"Price data is missing columns: {sorted(missing)}")
    if prices.duplicated(["date", "yahoo_ticker"]).any():
        raise ValueError("Price data contains duplicate (date, yahoo_ticker) rows")

    prices = prices.loc[:, ["date", "yahoo_ticker", "adjusted_close"]].copy()
    prices["date"] = pd.to_datetime(prices["date"])
    prices["adjusted_close"] = pd.to_numeric(prices["adjusted_close"], errors="coerce")
    prices = prices.loc[prices["adjusted_close"] > 0].dropna()
    if as_of is not None:
        prices = prices.loc[prices["date"] <= pd.Timestamp(as_of)]
    if prices.empty:
        raise ValueError("No price observations exist on or before the requested as-of date")

    matrix = prices.pivot(index="date", columns="yahoo_ticker", values="adjusted_close").sort_index()
    if len(matrix) < lookback:
        raise ValueError(f"Only {len(matrix)} price dates are available; lookback={lookback} requires more data")
    return matrix.tail(lookback)


def _ols_hedge_ratio(left_log_prices: pd.Series, right_log_prices: pd.Series) -> tuple[float, float]:
    """Estimate log(left) = intercept + hedge_ratio * log(right)."""
    design = np.column_stack((np.ones(len(right_log_prices)), right_log_prices.to_numpy()))
    intercept, hedge_ratio = np.linalg.lstsq(design, left_log_prices.to_numpy(), rcond=None)[0]
    return float(intercept), float(hedge_ratio)


def form_candidate_pairs(
    prices: pd.DataFrame,
    correlation_threshold: float = 0.60,
    cointegration_pvalue_threshold: float = 0.05,
    minimum_price_observations: int = 220,
) -> tuple[pd.DataFrame, dict[str, int]]:
    """Apply the correlation prefilter then Engle–Granger test to one window.

    Returns accepted pairs only. A pair must have enough overlapping positive
    price observations for both its return correlation and cointegration test.
    """
    if not 0 <= correlation_threshold <= 1:
        raise ValueError("correlation_threshold must be in [0, 1]")
    if not 0 < cointegration_pvalue_threshold <= 1:
        raise ValueError("cointegration_pvalue_threshold must be in (0, 1]")
    if minimum_price_observations < 3:
        raise ValueError("minimum_price_observations must be at least 3")

    eligible = prices.columns[prices.notna().sum() >= minimum_price_observations].tolist()
    eligible_prices = prices.loc[:, eligible]
    returns = eligible_prices.pct_change(fill_method=None).iloc[1:]
    correlations = returns.corr(min_periods=minimum_price_observations - 1)

    candidate_indices = np.transpose(
        np.where(np.triu(np.abs(correlations.to_numpy()) >= correlation_threshold, k=1))
    )
    records: list[dict[str, Any]] = []
    tested = 0
    errors = 0
    invalid_half_lives = 0
    for left_index, right_index in candidate_indices:
        left_ticker = str(correlations.index[left_index])
        right_ticker = str(correlations.columns[right_index])
        pair_prices = eligible_prices.loc[:, [left_ticker, right_ticker]].dropna()
        if len(pair_prices) < minimum_price_observations:
            continue

        left_log = np.log(pair_prices[left_ticker])
        right_log = np.log(pair_prices[right_ticker])
        try:
            statistic, pvalue, critical_values = coint(left_log, right_log, trend="c", autolag="aic")
            intercept, hedge_ratio = _ols_hedge_ratio(left_log, right_log)
        except (FloatingPointError, np.linalg.LinAlgError, ValueError) as error:
            LOGGER.warning("Cointegration failed for %s/%s: %s", left_ticker, right_ticker, error)
            errors += 1
            continue

        tested += 1
        if not np.isfinite(pvalue) or pvalue > cointegration_pvalue_threshold:
            continue
        spread = left_log - intercept - hedge_ratio * right_log
        half_life = estimate_half_life(spread)
        if not np.isfinite(half_life):
            invalid_half_lives += 1
            continue
        records.append(
            {
                "ticker_a": left_ticker,
                "ticker_b": right_ticker,
                "correlation": float(correlations.iat[left_index, right_index]),
                "return_observations": int(pair_prices.pct_change(fill_method=None).dropna().shape[0]),
                "price_observations": int(len(pair_prices)),
                "cointegration_statistic": float(statistic),
                "cointegration_pvalue": float(pvalue),
                "critical_value_1pct": float(critical_values[0]),
                "critical_value_5pct": float(critical_values[1]),
                "critical_value_10pct": float(critical_values[2]),
                "hedge_ratio": hedge_ratio,
                "intercept": intercept,
                "half_life": half_life,
            }
        )

    columns = [
        "ticker_a", "ticker_b", "correlation", "return_observations", "price_observations",
        "cointegration_statistic", "cointegration_pvalue", "critical_value_1pct",
        "critical_value_5pct", "critical_value_10pct", "hedge_ratio", "intercept", "half_life",
    ]
    candidates = pd.DataFrame(records, columns=columns)
    if not candidates.empty:
        candidates = candidates.sort_values(
            ["cointegration_pvalue", "correlation"], ascending=[True, False], ignore_index=True
        )
    return candidates, {
        "eligible_tickers": len(eligible),
        "correlation_candidates": int(len(candidate_indices)),
        "cointegration_tests": tested,
        "cointegration_errors": errors,
        "invalid_half_life_estimates": invalid_half_lives,
    }


def _package_version(package: str) -> str | None:
    try:
        return version(package)
    except PackageNotFoundError:
        return None


def run_formation_pipeline(
    price_path: Path,
    output_path: Path,
    metadata_path: Path,
    as_of: str | None = None,
    lookback: int = 252,
    correlation_threshold: float = 0.60,
    cointegration_pvalue_threshold: float = 0.05,
    minimum_price_observations: int = 220,
) -> FormationSummary:
    """Form and persist a single, point-in-time candidate-pair snapshot."""
    all_prices = pd.read_parquet(price_path, columns=["date", "yahoo_ticker", "adjusted_close"])
    window = load_price_matrix(price_path, as_of=as_of, lookback=lookback)
    candidates, counts = form_candidate_pairs(
        window,
        correlation_threshold=correlation_threshold,
        cointegration_pvalue_threshold=cointegration_pvalue_threshold,
        minimum_price_observations=minimum_price_observations,
    )
    formation_start = str(window.index.min().date())
    formation_end = str(window.index.max().date())
    candidates.insert(0, "formation_end", formation_end)
    candidates.insert(0, "formation_start", formation_start)

    summary = FormationSummary(
        input_rows=len(all_prices),
        input_tickers=all_prices["yahoo_ticker"].nunique(),
        eligible_tickers=counts["eligible_tickers"],
        formation_start=formation_start,
        formation_end=formation_end,
        formation_observations=len(window),
        correlation_candidates=counts["correlation_candidates"],
        cointegration_tests=counts["cointegration_tests"],
        cointegration_errors=counts["cointegration_errors"],
        invalid_half_life_estimates=counts["invalid_half_life_estimates"],
        accepted_pairs=len(candidates),
        correlation_threshold=correlation_threshold,
        cointegration_pvalue_threshold=cointegration_pvalue_threshold,
        minimum_price_observations=minimum_price_observations,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    candidates.to_parquet(output_path, index=False)
    metadata_path.parent.mkdir(parents=True, exist_ok=True)
    metadata = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_prices": str(price_path),
        "as_of_requested": as_of,
        "method": "absolute-return-correlation prefilter followed by Engle-Granger cointegration on log prices",
        "package_versions": {
            "numpy": _package_version("numpy"),
            "pandas": _package_version("pandas"),
            "statsmodels": _package_version("statsmodels"),
        },
        "summary": asdict(summary),
        "limitations": [
            "This is one formation snapshot. The backtester must reform pairs monthly using only information available on each formation date.",
            "The 0.05 cointegration cutoff is an initial screen and does not correct for multiple testing.",
            "The price universe is survivorship-biased and current HALO scores are not point-in-time historical scores.",
        ],
    }
    metadata_path.write_text(json.dumps(metadata, indent=2) + "\n")
    return summary
