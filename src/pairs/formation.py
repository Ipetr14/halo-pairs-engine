"""Walk-forward candidate-pair formation using correlation and cointegration."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import logging

import numpy as np
import pandas as pd
from statsmodels.tsa.stattools import coint

from src.data.frames import long_prices_to_matrix, trim_price_matrix
from src.pairs.spread import estimate_half_life
from src.utils import package_versions, write_json


LOGGER = logging.getLogger(__name__)
CANDIDATE_COLUMNS = [
    "ticker_a",
    "ticker_b",
    "halo_score_a",
    "halo_score_b",
    "halo_gap",
    "correlation",
    "return_observations",
    "price_observations",
    "cointegration_statistic",
    "cointegration_pvalue",
    "critical_value_1pct",
    "critical_value_5pct",
    "critical_value_10pct",
    "hedge_ratio",
    "intercept",
    "half_life",
]


def load_halo_scores(path: Path) -> pd.Series:
    """Load and validate HALO scores indexed by Yahoo ticker."""
    scores = pd.read_csv(path)
    required = {"yahoo_ticker", "halo_score"}
    missing = required.difference(scores.columns)
    if missing:
        raise ValueError(f"HALO scores are missing columns: {sorted(missing)}")

    tickers = scores["yahoo_ticker"].astype("string").str.strip()
    if tickers.isna().any() or tickers.eq("").any():
        raise ValueError("HALO scores contain blank Yahoo tickers")
    duplicated = tickers[tickers.duplicated()]
    if not duplicated.empty:
        raise ValueError(
            "HALO scores contain duplicate Yahoo tickers: "
            + ", ".join(duplicated.head(10).tolist())
        )

    raw_scores = scores["halo_score"]
    numeric_scores = pd.to_numeric(raw_scores, errors="coerce")
    nonblank = raw_scores.notna() & raw_scores.astype("string").str.strip().ne("")
    if (nonblank & numeric_scores.isna()).any():
        raise ValueError("Non-missing HALO scores must be numeric")
    valid_scores = numeric_scores.dropna()
    if not valid_scores.between(0, 1, inclusive="both").all():
        raise ValueError("HALO scores must be in [0, 1]")

    return pd.Series(
        numeric_scores.to_numpy(dtype=float),
        index=pd.Index(tickers.astype(str), name="yahoo_ticker"),
        name="halo_score",
    )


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


def _ols_hedge_ratio(
    left_log_prices: pd.Series, right_log_prices: pd.Series
) -> tuple[float, float]:
    """Estimate log(left) = intercept + hedge_ratio * log(right)."""
    design = np.column_stack(
        (np.ones(len(right_log_prices)), right_log_prices.to_numpy())
    )
    intercept, hedge_ratio = np.linalg.lstsq(
        design, left_log_prices.to_numpy(), rcond=None
    )[0]
    return float(intercept), float(hedge_ratio)


def form_candidate_pairs(
    prices: pd.DataFrame,
    correlation_threshold: float = 0.60,
    cointegration_pvalue_threshold: float = 0.05,
    minimum_price_observations: int = 220,
    halo_scores: pd.Series | None = None,
    max_halo_gap: float | None = None,
    min_halo_gap: float | None = None,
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
    if max_halo_gap is not None and not 0 <= max_halo_gap <= 1:
        raise ValueError("max_halo_gap must be in [0, 1]")
    if min_halo_gap is not None and not 0 <= min_halo_gap <= 1:
        raise ValueError("min_halo_gap must be in [0, 1]")
    if max_halo_gap is not None and min_halo_gap is not None:
        raise ValueError("max_halo_gap and min_halo_gap cannot both be configured")

    numeric_prices = prices.apply(pd.to_numeric, errors="coerce")
    numeric_prices = numeric_prices.where(numeric_prices > 0)
    eligible = numeric_prices.columns[
        numeric_prices.notna().sum() >= minimum_price_observations
    ].tolist()
    eligible_prices = numeric_prices.loc[:, eligible]
    returns = eligible_prices.pct_change(fill_method=None).iloc[1:]
    correlations = returns.corr(min_periods=minimum_price_observations - 1)

    candidate_indices = np.transpose(
        np.where(
            np.triu(
                np.abs(correlations.to_numpy(copy=False)) >= correlation_threshold,
                k=1,
            )
        )
    )
    records: list[dict[str, Any]] = []
    tested = 0
    errors = 0
    invalid_half_lives = 0
    halo_gap_exclusions = 0
    for left_index, right_index in candidate_indices:
        left_ticker = str(correlations.index[left_index])
        right_ticker = str(correlations.columns[right_index])
        pair_prices = eligible_prices.loc[:, [left_ticker, right_ticker]].dropna()
        if len(pair_prices) < minimum_price_observations:
            continue

        left_log = np.log(pair_prices[left_ticker])
        right_log = np.log(pair_prices[right_ticker])
        try:
            statistic, pvalue, critical_values = coint(
                left_log, right_log, trend="c", autolag="aic"
            )
            intercept, hedge_ratio = _ols_hedge_ratio(left_log, right_log)
        except (FloatingPointError, np.linalg.LinAlgError, ValueError) as error:
            LOGGER.warning(
                "Cointegration failed for %s/%s: %s", left_ticker, right_ticker, error
            )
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
        halo_score_a = (
            float(halo_scores.get(left_ticker, np.nan))
            if halo_scores is not None
            else np.nan
        )
        halo_score_b = (
            float(halo_scores.get(right_ticker, np.nan))
            if halo_scores is not None
            else np.nan
        )
        halo_gap = (
            abs(halo_score_a - halo_score_b)
            if np.isfinite(halo_score_a) and np.isfinite(halo_score_b)
            else np.nan
        )
        if max_halo_gap is not None and (
            not np.isfinite(halo_gap) or halo_gap > max_halo_gap
        ):
            halo_gap_exclusions += 1
            continue
        if min_halo_gap is not None and (
            not np.isfinite(halo_gap) or halo_gap < min_halo_gap
        ):
            halo_gap_exclusions += 1
            continue
        records.append(
            {
                "ticker_a": left_ticker,
                "ticker_b": right_ticker,
                "halo_score_a": halo_score_a,
                "halo_score_b": halo_score_b,
                "halo_gap": halo_gap,
                "correlation": float(correlations.iat[left_index, right_index]),
                "return_observations": len(pair_prices) - 1,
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

    candidates = pd.DataFrame(records, columns=CANDIDATE_COLUMNS)
    if not candidates.empty:
        candidates = candidates.sort_values(
            ["cointegration_pvalue", "correlation"],
            ascending=[True, False],
            ignore_index=True,
        )
    return candidates, {
        "eligible_tickers": len(eligible),
        "correlation_candidates": int(len(candidate_indices)),
        "cointegration_tests": tested,
        "cointegration_errors": errors,
        "invalid_half_life_estimates": invalid_half_lives,
        "halo_gap_exclusions": halo_gap_exclusions,
    }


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
    all_prices = pd.read_parquet(price_path)
    period_prices = all_prices
    if as_of is not None:
        dates = pd.to_datetime(all_prices["date"], errors="coerce")
        period_prices = all_prices.loc[dates <= pd.Timestamp(as_of)]
    window = trim_price_matrix(
        long_prices_to_matrix(period_prices),
        lookback=lookback,
    )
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
        "package_versions": package_versions("numpy", "pandas", "statsmodels"),
        "summary": asdict(summary),
        "limitations": [
            "This is one formation snapshot. The backtester must reform pairs monthly using only information available on each formation date.",
            "The 0.05 cointegration cutoff is an initial screen and does not correct for multiple testing.",
            "The price universe is survivorship-biased and current HALO scores are not point-in-time historical scores.",
        ],
    }
    write_json(metadata_path, metadata)
    return summary
