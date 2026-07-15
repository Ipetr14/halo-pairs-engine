"""Statistical analysis helpers for HALO pairs-backtest outputs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np
import pandas as pd
import statsmodels.api as sm
from statsmodels.tools.sm_exceptions import PerfectSeparationError


PAIR_COLUMNS = ("ticker_a", "ticker_b")
REGRESSION_PREDICTORS = (
    "halo_gap",
    "cointegration_pvalue",
    "correlation",
    "half_life",
    "same_country",
)


@dataclass(frozen=True)
class BootstrapResult:
    """Point estimate and pair-clustered percentile confidence interval."""

    point_estimate: float
    lower_ci: float
    upper_ci: float
    n_clusters: int
    n_resamples: int
    n_finite_resamples: int


@dataclass(frozen=True)
class ConvergenceRegressionResult:
    """Fitted logit models and notebook-ready coefficient output."""

    models: dict[str, object]
    coefficients: pd.DataFrame
    analysis_data: pd.DataFrame


def _require_columns(frame: pd.DataFrame, required: set[str], name: str) -> None:
    if not isinstance(frame, pd.DataFrame):
        raise TypeError(f"{name} must be a pandas DataFrame")
    missing = sorted(required.difference(frame.columns))
    if missing:
        raise ValueError(f"{name} is missing required columns: {missing}")


def _metric_value(metric_fn: Callable[[pd.DataFrame], float], data: pd.DataFrame) -> float:
    value = metric_fn(data)
    array = np.asarray(value)
    if array.ndim != 0:
        raise TypeError("metric_fn must return a scalar")
    try:
        return float(array)
    except (TypeError, ValueError) as exc:
        raise TypeError("metric_fn must return a numeric scalar") from exc


def pair_clustered_bootstrap(
    ledger: pd.DataFrame,
    metric_fn: Callable[[pd.DataFrame], float],
    n_boot: int = 1000,
    seed: int = 42,
) -> BootstrapResult:
    """Bootstrap ordered pair clusters and retain every trade in each draw.

    ``(ticker_a, ticker_b)`` defines an ordered cluster. Each resample draws the
    original number of clusters with replacement. A repeatedly drawn cluster
    therefore contributes all of its rows repeatedly. Non-finite bootstrap
    estimates are excluded from the percentile calculation and reported via
    ``n_finite_resamples``; an entirely non-finite distribution is an error.
    """

    _require_columns(ledger, set(PAIR_COLUMNS), "ledger")
    if ledger.empty:
        raise ValueError("ledger must contain at least one row")
    if not callable(metric_fn):
        raise TypeError("metric_fn must be callable")
    if isinstance(n_boot, bool) or not isinstance(n_boot, (int, np.integer)):
        raise TypeError("n_boot must be an integer")
    if n_boot <= 0:
        raise ValueError("n_boot must be positive")
    if ledger.loc[:, list(PAIR_COLUMNS)].isna().any(axis=None):
        raise ValueError("pair columns must not contain missing values")

    point_estimate = _metric_value(metric_fn, ledger)
    if not np.isfinite(point_estimate):
        raise ValueError("metric_fn returned a non-finite point estimate")

    clusters = [
        group.copy()
        for _, group in ledger.groupby(list(PAIR_COLUMNS), sort=False, dropna=False)
    ]
    n_clusters = len(clusters)
    rng = np.random.default_rng(seed)
    estimates = np.empty(int(n_boot), dtype=float)

    for index in range(int(n_boot)):
        selections = rng.integers(0, n_clusters, size=n_clusters)
        sample = pd.concat(
            [clusters[int(selection)] for selection in selections],
        )
        estimates[index] = _metric_value(metric_fn, sample)

    finite = estimates[np.isfinite(estimates)]
    if finite.size == 0:
        raise ValueError("metric_fn returned no finite bootstrap estimates")
    lower, upper = np.percentile(finite, [2.5, 97.5])
    return BootstrapResult(
        point_estimate=point_estimate,
        lower_ci=float(lower),
        upper_ci=float(upper),
        n_clusters=n_clusters,
        n_resamples=int(n_boot),
        n_finite_resamples=int(finite.size),
    )


def _bucket_label(left: float, right: float, first: bool) -> str:
    opening = "[" if first else "("
    return f"{opening}{left:g}, {right:g}]"


def gap_bucket_outcomes(
    ledger: pd.DataFrame,
    edges: list[float] | tuple[float, ...] | np.ndarray,
    *,
    n_boot: int = 1000,
    seed: int = 42,
) -> pd.DataFrame:
    """Summarise outcomes in deterministic HALO-gap intervals.

    The first interval is closed on both sides, ``[edge_0, edge_1]``; all
    subsequent intervals are left-open and right-closed, ``(edge_i, edge_i+1]``.
    Rows outside the supplied range or with non-finite gaps are excluded. Empty
    intervals remain in the result with zero counts and undefined rates/CIs.
    """

    required = {
        *PAIR_COLUMNS,
        "halo_gap",
        "exit_reason",
        "net_return",
    }
    _require_columns(ledger, required, "ledger")
    edge_array = np.asarray(edges, dtype=float)
    if edge_array.ndim != 1 or edge_array.size < 2:
        raise ValueError("edges must be a one-dimensional sequence of at least two values")
    if not np.isfinite(edge_array).all():
        raise ValueError("edges must contain only finite values")
    if np.any(np.diff(edge_array) <= 0):
        raise ValueError("edges must be strictly increasing")
    if isinstance(n_boot, bool) or not isinstance(n_boot, (int, np.integer)):
        raise TypeError("n_boot must be an integer")
    if n_boot <= 0:
        raise ValueError("n_boot must be positive")

    working = ledger.copy()
    working["_halo_gap_numeric"] = pd.to_numeric(
        working["halo_gap"], errors="coerce"
    )
    working["_net_return_numeric"] = pd.to_numeric(
        working["net_return"], errors="coerce"
    )
    rows: list[dict[str, float | int | str]] = []

    for bucket_index, (left, right) in enumerate(
        zip(edge_array[:-1], edge_array[1:])
    ):
        first = bucket_index == 0
        lower_mask = (
            working["_halo_gap_numeric"].ge(left)
            if first
            else working["_halo_gap_numeric"].gt(left)
        )
        bucket = working.loc[lower_mask & working["_halo_gap_numeric"].le(right)]
        trade_count = len(bucket)
        pair_count = (
            int(bucket.loc[:, list(PAIR_COLUMNS)].drop_duplicates().shape[0])
            if trade_count
            else 0
        )
        convergence_rate = (
            float(bucket["exit_reason"].eq("convergence").mean())
            if trade_count
            else np.nan
        )
        stop_rate = (
            float(bucket["exit_reason"].eq("stop").mean())
            if trade_count
            else np.nan
        )
        convergence_ci = None
        stop_ci = None
        if trade_count:
            convergence_ci = pair_clustered_bootstrap(
                bucket,
                lambda sample: float(sample["exit_reason"].eq("convergence").mean()),
                n_boot=n_boot,
                seed=seed + 2 * bucket_index,
            )
            stop_ci = pair_clustered_bootstrap(
                bucket,
                lambda sample: float(sample["exit_reason"].eq("stop").mean()),
                n_boot=n_boot,
                seed=seed + 2 * bucket_index + 1,
            )

        returns = bucket["_net_return_numeric"].replace([np.inf, -np.inf], np.nan)
        rows.append(
            {
                "gap_bucket": _bucket_label(left, right, first),
                "bucket_left": float(left),
                "bucket_right": float(right),
                "trade_count": trade_count,
                "pair_count": pair_count,
                "convergence_rate": convergence_rate,
                "convergence_ci_lower": (
                    convergence_ci.lower_ci if convergence_ci else np.nan
                ),
                "convergence_ci_upper": (
                    convergence_ci.upper_ci if convergence_ci else np.nan
                ),
                "stop_rate": stop_rate,
                "stop_ci_lower": stop_ci.lower_ci if stop_ci else np.nan,
                "stop_ci_upper": stop_ci.upper_ci if stop_ci else np.nan,
                "mean_net_return": float(returns.mean()) if trade_count else np.nan,
                "median_net_return": (
                    float(returns.median()) if trade_count else np.nan
                ),
            }
        )

    return pd.DataFrame(rows)


def _country_lookup(universe: pd.DataFrame) -> pd.DataFrame:
    lookup = universe.loc[:, ["yahoo_ticker", "country"]].copy()
    lookup["_ticker_key"] = lookup["yahoo_ticker"].astype("string").str.strip()
    lookup["country"] = lookup["country"].astype("string").str.strip()
    lookup.loc[lookup["country"].eq(""), "country"] = pd.NA
    lookup = lookup.dropna(subset=["_ticker_key", "country"])
    conflicts = lookup.groupby("_ticker_key", dropna=False)["country"].nunique(
        dropna=True
    )
    conflicting_tickers = conflicts.loc[conflicts > 1].index.tolist()
    if conflicting_tickers:
        raise ValueError(
            "universe maps tickers to multiple countries: "
            f"{conflicting_tickers[:5]}"
        )
    return lookup.drop_duplicates("_ticker_key").set_index("_ticker_key")[["country"]]


def convergence_regression(
    ledger: pd.DataFrame,
    universe: pd.DataFrame,
) -> ConvergenceRegressionResult:
    """Fit pair-cluster-robust logits using the preregistered raw correlation.

    Predictors are ``halo_gap``, ``cointegration_pvalue``, signed ``correlation``
    (not absolute correlation), ``half_life``, and an indicator that both
    tickers have the same country. Rows incomplete after the country joins or
    numeric conversion are dropped.
    """

    ledger_required = {
        *PAIR_COLUMNS,
        "halo_gap",
        "exit_reason",
        "cointegration_pvalue",
        "correlation",
        "half_life",
    }
    _require_columns(ledger, ledger_required, "ledger")
    _require_columns(universe, {"yahoo_ticker", "country"}, "universe")
    if ledger.empty:
        raise ValueError("ledger must contain at least one row")

    lookup = _country_lookup(universe)
    analysis = ledger.loc[:, sorted(ledger_required)].copy()
    analysis["_ticker_a_key"] = analysis["ticker_a"].astype("string").str.strip()
    analysis["_ticker_b_key"] = analysis["ticker_b"].astype("string").str.strip()
    analysis = analysis.join(
        lookup.rename(columns={"country": "country_a"}),
        on="_ticker_a_key",
    )
    analysis = analysis.join(
        lookup.rename(columns={"country": "country_b"}),
        on="_ticker_b_key",
    )
    for predictor in REGRESSION_PREDICTORS[:-1]:
        analysis[predictor] = pd.to_numeric(analysis[predictor], errors="coerce")
    analysis["same_country"] = analysis["country_a"].eq(analysis["country_b"]).astype(
        float
    )
    analysis["convergence"] = analysis["exit_reason"].eq("convergence").astype(int)
    analysis["stop"] = analysis["exit_reason"].eq("stop").astype(int)
    analysis = analysis.replace([np.inf, -np.inf], np.nan).dropna(
        subset=[*REGRESSION_PREDICTORS, "country_a", "country_b"]
    )
    if analysis.empty:
        raise ValueError("no complete rows remain after joining countries and predictors")

    design = sm.add_constant(
        analysis.loc[:, REGRESSION_PREDICTORS].astype(float),
        has_constant="add",
    )
    pair_groups = pd.factorize(
        pd.MultiIndex.from_frame(analysis.loc[:, list(PAIR_COLUMNS)]),
        sort=False,
    )[0]
    models: dict[str, object] = {}
    coefficient_frames: list[pd.DataFrame] = []
    for outcome in ("convergence", "stop"):
        response = analysis[outcome]
        if response.nunique() < 2:
            raise ValueError(
                f"{outcome} outcome is degenerate after dropping incomplete rows"
            )
        try:
            fitted = sm.Logit(response.astype(float), design).fit(
                disp=False,
                cov_type="cluster",
                cov_kwds={"groups": pair_groups},
            )
        except (np.linalg.LinAlgError, PerfectSeparationError, ValueError) as exc:
            raise ValueError(f"{outcome} logit could not be fitted: {exc}") from exc
        models[outcome] = fitted
        confidence = fitted.conf_int(alpha=0.05)
        coefficient_frames.append(
            pd.DataFrame(
                {
                    "outcome": outcome,
                    "term": fitted.params.index,
                    "coefficient": fitted.params.to_numpy(),
                    "std_error": fitted.bse.to_numpy(),
                    "z_value": fitted.tvalues.to_numpy(),
                    "p_value": fitted.pvalues.to_numpy(),
                    "ci_lower": confidence.iloc[:, 0].to_numpy(),
                    "ci_upper": confidence.iloc[:, 1].to_numpy(),
                    "n_obs": int(fitted.nobs),
                }
            )
        )

    columns = [
        "ticker_a",
        "ticker_b",
        "country_a",
        "country_b",
        *REGRESSION_PREDICTORS,
        "exit_reason",
        "convergence",
        "stop",
    ]
    return ConvergenceRegressionResult(
        models=models,
        coefficients=pd.concat(coefficient_frames, ignore_index=True),
        analysis_data=analysis.loc[:, columns].reset_index(drop=True),
    )
