"""Walk-forward, no-HALO baseline backtest for the pairs engine."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any
import json
import subprocess

import numpy as np
import pandas as pd

from src.pairs.formation import form_candidate_pairs
from src.pairs.spread import SignalConfig, apply_signal_rules, calculate_rolling_spread


@dataclass(frozen=True)
class BacktestConfig:
    formation_lookback: int = 252
    correlation_threshold: float = 0.60
    cointegration_pvalue_threshold: float = 0.05
    minimum_price_observations: int = 220
    max_concurrent_pairs: int = 20
    gross_leverage: float = 1.0
    transaction_cost_per_leg: float = 0.001
    require_positive_hedge_ratio: bool = True
    signals: SignalConfig = SignalConfig()

    def validate(self) -> None:
        if self.formation_lookback < self.minimum_price_observations:
            raise ValueError("formation_lookback must be at least minimum_price_observations")
        if self.max_concurrent_pairs < 1:
            raise ValueError("max_concurrent_pairs must be positive")
        if self.gross_leverage <= 0:
            raise ValueError("gross_leverage must be positive")
        if not 0 <= self.transaction_cost_per_leg < 1:
            raise ValueError("transaction_cost_per_leg must be in [0, 1)")
        self.signals.validate()


LEDGER_COLUMNS = [
    "formation_date", "formation_start", "formation_end", "ticker_a", "ticker_b",
    "correlation", "return_observations", "price_observations",
    "cointegration_statistic", "cointegration_pvalue", "hedge_ratio", "intercept",
    "half_life", "entry_signal_date", "entry_signal_zscore", "entry_hedge_ratio",
    "entry_date", "exit_signal_date", "exit_signal_zscore", "exit_date",
    "direction", "entry_price_a", "entry_price_b",
    "exit_price_a", "exit_price_b", "gross_notional", "entry_cost", "exit_cost",
    "gross_pnl", "net_pnl", "gross_return", "net_return",
    "maximum_adverse_excursion", "maximum_favourable_excursion",
    "holding_days", "exit_reason",
]


def load_price_matrix(price_path: Path) -> pd.DataFrame:
    prices = pd.read_parquet(price_path, columns=["date", "yahoo_ticker", "adjusted_close"])
    required = {"date", "yahoo_ticker", "adjusted_close"}
    if missing := required.difference(prices.columns):
        raise ValueError(f"Price data is missing columns: {sorted(missing)}")
    prices["date"] = pd.to_datetime(prices["date"])
    prices = prices.loc[pd.to_numeric(prices["adjusted_close"], errors="coerce") > 0]
    matrix = prices.pivot(index="date", columns="yahoo_ticker", values="adjusted_close").sort_index()
    if matrix.index.has_duplicates:
        raise ValueError("Price matrix has duplicate dates")
    return matrix


def monthly_formation_dates(index: pd.DatetimeIndex, start: str, end: str) -> list[pd.Timestamp]:
    """Choose the first available price date in each evaluation month."""
    dates = index[(index >= pd.Timestamp(start)) & (index <= pd.Timestamp(end))]
    if dates.empty:
        raise ValueError("No price dates fall inside the requested backtest period")
    return list(pd.Series(dates, index=dates).groupby(dates.to_period("M")).min())


def _aligned_pair_prices(
    matrix: pd.DataFrame,
    ticker_a: str,
    ticker_b: str,
    end_exclusive: pd.Timestamp,
) -> pd.DataFrame:
    if ticker_a not in matrix.columns or ticker_b not in matrix.columns:
        return pd.DataFrame(columns=["price_a", "price_b"], index=pd.DatetimeIndex([], name="date"))
    return (
        matrix.loc[matrix.index < end_exclusive, [ticker_a, ticker_b]]
        .dropna()
        .rename(columns={ticker_a: "price_a", ticker_b: "price_b"})
    )


def _event_execution_row(signals: pd.DataFrame, event_date: pd.Timestamp, end_exclusive: pd.Timestamp) -> pd.Series | None:
    position = signals.index.get_loc(event_date)
    if isinstance(position, slice):
        position = position.start
    if position + 1 >= len(signals):
        return None
    execution = signals.iloc[position + 1]
    return execution if execution.name < end_exclusive else None


def _trade_record(
    formation_date: pd.Timestamp,
    formation_end: pd.Timestamp,
    pair: pd.Series,
    entry_signal: pd.Series,
    entry: pd.Series,
    exit_signal: pd.Series | None,
    exit: pd.Series,
    direction: str,
    gross_notional: float,
    transaction_cost_per_leg: float,
    exit_reason: str,
    prices: pd.DataFrame,
) -> dict[str, Any]:
    side = 1 if direction == "long_spread" else -1
    # Equal long and short dollar notional keeps the initial position dollar-neutral.
    shares_a = side * (gross_notional / 2) / entry["price_a"]
    shares_b = -side * (gross_notional / 2) / entry["price_b"]
    gross_pnl = shares_a * (exit["price_a"] - entry["price_a"]) + shares_b * (exit["price_b"] - entry["price_b"])
    # The experiment contract charges the configured rate to each of two legs.
    entry_cost = gross_notional * transaction_cost_per_leg * 2
    exit_cost = gross_notional * transaction_cost_per_leg * 2
    net_pnl = gross_pnl - entry_cost - exit_cost
    path = prices.loc[(prices.index >= entry.name) & (prices.index <= exit.name)]
    path_pnl = (
        shares_a * (path["price_a"] - entry["price_a"])
        + shares_b * (path["price_b"] - entry["price_b"])
    )
    path_returns = path_pnl / gross_notional
    return {
        "formation_date": formation_date,
        "formation_start": pair.get("formation_start", pd.NaT),
        "formation_end": formation_end,
        "ticker_a": pair["ticker_a"],
        "ticker_b": pair["ticker_b"],
        "correlation": pair["correlation"],
        "return_observations": pair.get("return_observations", np.nan),
        "price_observations": pair.get("price_observations", np.nan),
        "cointegration_statistic": pair.get("cointegration_statistic", np.nan),
        "cointegration_pvalue": pair["cointegration_pvalue"],
        "hedge_ratio": pair["hedge_ratio"],
        "intercept": pair.get("intercept", np.nan),
        "half_life": pair.get("half_life", np.nan),
        "entry_signal_date": entry_signal.name,
        "entry_signal_zscore": entry_signal.get("zscore", np.nan),
        "entry_hedge_ratio": entry_signal.get("hedge_ratio", np.nan),
        "entry_date": entry.name,
        "exit_signal_date": exit_signal.name if exit_signal is not None else pd.NaT,
        "exit_signal_zscore": exit_signal.get("zscore", np.nan) if exit_signal is not None else np.nan,
        "exit_date": exit.name,
        "direction": direction,
        "entry_price_a": entry["price_a"],
        "entry_price_b": entry["price_b"],
        "exit_price_a": exit["price_a"],
        "exit_price_b": exit["price_b"],
        "gross_notional": gross_notional,
        "entry_cost": entry_cost,
        "exit_cost": exit_cost,
        "gross_pnl": gross_pnl,
        "net_pnl": net_pnl,
        "gross_return": gross_pnl / gross_notional,
        "net_return": net_pnl / gross_notional,
        "maximum_adverse_excursion": float(min(0.0, path_returns.min())),
        "maximum_favourable_excursion": float(max(0.0, path_returns.max())),
        "holding_days": max(0, len(path) - 1),
        "exit_reason": exit_reason,
    }


def _add_trade_mark_to_market(
    daily_gross_pnl: pd.Series,
    daily_costs: pd.Series,
    daily_gross_exposure: pd.Series,
    trade: dict[str, Any],
    prices: pd.DataFrame,
) -> None:
    """Add one trade's P&L, costs, and exposure to the portfolio series."""
    path = prices.loc[(prices.index >= trade["entry_date"]) & (prices.index <= trade["exit_date"])].copy()
    if path.empty:
        return
    side = 1 if trade["direction"] == "long_spread" else -1
    shares_a = side * (trade["gross_notional"] / 2) / trade["entry_price_a"]
    shares_b = -side * (trade["gross_notional"] / 2) / trade["entry_price_b"]
    changes = shares_a * path["price_a"].diff().fillna(0.0) + shares_b * path["price_b"].diff().fillna(0.0)
    daily_gross_pnl.loc[changes.index] += changes
    daily_costs.loc[trade["entry_date"]] += trade["entry_cost"]
    daily_costs.loc[trade["exit_date"]] += trade["exit_cost"]
    daily_gross_exposure.loc[path.index] += trade["gross_notional"]


def simulate_pair_window(
    matrix: pd.DataFrame,
    pair: pd.Series,
    formation_date: pd.Timestamp,
    formation_end: pd.Timestamp,
    end_exclusive: pd.Timestamp,
    gross_notional: float,
    config: BacktestConfig,
    forced_exit_reason: str = "reformation",
) -> tuple[list[dict[str, Any]], list[pd.DataFrame]]:
    """Trade one formed pair from the next session until monthly reformation."""
    aligned = _aligned_pair_prices(matrix, pair["ticker_a"], pair["ticker_b"], end_exclusive)
    if aligned.empty:
        return [], []
    spread = calculate_rolling_spread(aligned, config.signals)
    trade_period = spread.loc[(spread.index >= formation_date) & (spread.index < end_exclusive)]
    signals = apply_signal_rules(trade_period, config.signals)
    records: list[dict[str, Any]] = []
    paths: list[pd.DataFrame] = []
    open_trade: tuple[pd.Series, pd.Series, str] | None = None

    for event_date, event in signals.loc[signals["signal"].ne("hold")].iterrows():
        execution = _event_execution_row(signals, event_date, end_exclusive)
        if execution is None:
            continue
        if event["signal"] == "enter_long_spread" and open_trade is None:
            open_trade = (event, execution, "long_spread")
        elif event["signal"] == "enter_short_spread" and open_trade is None:
            open_trade = (event, execution, "short_spread")
        elif event["signal"].startswith("exit_") and open_trade is not None:
            entry_signal, entry, direction = open_trade
            record = _trade_record(
                formation_date, formation_end, pair, entry_signal, entry, event, execution,
                direction, gross_notional, config.transaction_cost_per_leg, str(event["exit_reason"]),
                aligned,
            )
            records.append(record)
            paths.append(aligned.loc[:, ["price_a", "price_b"]])
            open_trade = None

    if open_trade is not None:
        entry_signal, entry, direction = open_trade
        closeable = aligned.loc[(aligned.index >= entry.name) & (aligned.index < end_exclusive)]
        if len(closeable) >= 1:
            forced_exit = closeable.iloc[-1]
            record = _trade_record(
                formation_date, formation_end, pair, entry_signal, entry, None, forced_exit,
                direction, gross_notional, config.transaction_cost_per_leg, forced_exit_reason,
                aligned,
            )
            records.append(record)
            paths.append(aligned.loc[:, ["price_a", "price_b"]])
    return records, paths


def performance_summary(ledger: pd.DataFrame, equity_curve: pd.DataFrame) -> dict[str, Any]:
    daily_returns = equity_curve["daily_pnl"] / equity_curve["equity"].shift(1).fillna(1.0)
    annualised_volatility = float(daily_returns.std(ddof=1) * np.sqrt(252)) if len(daily_returns) > 1 else 0.0
    sharpe_ratio = (
        float(daily_returns.mean() / daily_returns.std(ddof=1) * np.sqrt(252))
        if len(daily_returns) > 1 and daily_returns.std(ddof=1) > 0
        else 0.0
    )
    drawdown = equity_curve["equity"] / equity_curve["equity"].cummax() - 1.0
    common = {
        "trade_count": len(ledger),
        "pair_count": int(ledger[["ticker_a", "ticker_b"]].drop_duplicates().shape[0]) if not ledger.empty else 0,
        "gross_pnl": float(ledger["gross_pnl"].sum()) if not ledger.empty else 0.0,
        "net_pnl": float(ledger["net_pnl"].sum()) if not ledger.empty else 0.0,
        "gross_return": float(equity_curve["gross_equity"].iloc[-1] - 1.0),
        "total_return": float(equity_curve["equity"].iloc[-1] - 1.0),
        "annualised_volatility": annualised_volatility,
        "sharpe_ratio": sharpe_ratio,
        "max_drawdown": float(drawdown.min()),
        "exposure_time": float(equity_curve["gross_exposure"].gt(0).mean()),
        "average_gross_exposure": float(equity_curve["gross_exposure"].mean()),
        "maximum_gross_exposure": float(equity_curve["gross_exposure"].max()),
    }
    if ledger.empty:
        return {
            **common,
            "convergence_rate": 0.0,
            "broken_pair_rate": 0.0,
            "timed_out_rate": 0.0,
            "reformation_exit_rate": 0.0,
            "end_of_backtest_exit_rate": 0.0,
            "net_win_rate": 0.0,
            "median_holding_days": None,
            "median_half_life": None,
        }
    convergence_rate = float((ledger["exit_reason"] == "convergence").mean())
    broken_rate = float((ledger["exit_reason"] == "stop").mean())
    return {
        **common,
        "convergence_rate": convergence_rate,
        "broken_pair_rate": broken_rate,
        "timed_out_rate": float(
            ledger["exit_reason"].isin(["time", "reformation", "end_of_backtest"]).mean()
        ),
        "reformation_exit_rate": float((ledger["exit_reason"] == "reformation").mean()),
        "end_of_backtest_exit_rate": float((ledger["exit_reason"] == "end_of_backtest").mean()),
        "net_win_rate": float(ledger["net_pnl"].gt(0).mean()),
        "median_holding_days": float(ledger["holding_days"].median()),
        "median_half_life": float(ledger["half_life"].median()),
    }


def _package_version(package: str) -> str | None:
    try:
        return version(package)
    except PackageNotFoundError:
        return None


def _git_state() -> dict[str, Any]:
    repo_root = Path(__file__).resolve().parents[2]
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=repo_root, check=True,
            capture_output=True, text=True,
        ).stdout.strip()
        dirty = bool(subprocess.run(
            ["git", "status", "--porcelain"], cwd=repo_root, check=True,
            capture_output=True, text=True,
        ).stdout.strip())
        return {"git_commit": commit, "git_dirty": dirty}
    except (OSError, subprocess.CalledProcessError):
        return {"git_commit": None, "git_dirty": None}


def _source_price_metadata(price_path: Path) -> dict[str, Any] | None:
    metadata_path = price_path.with_name("prices_metadata.json")
    if not metadata_path.exists():
        return None
    try:
        metadata = json.loads(metadata_path.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    return {
        "metadata_path": str(metadata_path),
        "pulled_at_utc": metadata.get("pulled_at_utc"),
        "requested_start": metadata.get("requested_start"),
        "requested_end_exclusive": metadata.get("requested_end_exclusive"),
        "package_versions": metadata.get("package_versions"),
    }


def run_backtest(
    price_path: Path,
    output_dir: Path,
    start: str,
    end: str,
    config: BacktestConfig = BacktestConfig(),
) -> dict[str, Any]:
    """Run the baseline no-HALO monthly walk-forward pairs backtest."""
    config.validate()
    if pd.Timestamp(start) > pd.Timestamp(end):
        raise ValueError("start must be on or before end")
    matrix = load_price_matrix(price_path)
    formation_dates = monthly_formation_dates(matrix.index, start, end)
    evaluation_index = matrix.index[(matrix.index >= pd.Timestamp(start)) & (matrix.index <= pd.Timestamp(end))]
    daily_gross_pnl = pd.Series(0.0, index=evaluation_index)
    daily_costs = pd.Series(0.0, index=evaluation_index)
    daily_gross_exposure = pd.Series(0.0, index=evaluation_index)
    records: list[dict[str, Any]] = []
    formation_rows: list[dict[str, Any]] = []
    gross_notional = config.gross_leverage / config.max_concurrent_pairs

    for offset, formation_date in enumerate(formation_dates):
        prior_dates = matrix.index[matrix.index < formation_date]
        if len(prior_dates) < config.formation_lookback:
            continue
        formation_end = prior_dates[-1]
        end_exclusive = (
            formation_dates[offset + 1]
            if offset + 1 < len(formation_dates)
            else pd.Timestamp(end) + pd.Timedelta(days=1)
        )
        window = matrix.loc[matrix.index <= formation_end].tail(config.formation_lookback)
        candidates, counts = form_candidate_pairs(
            window,
            correlation_threshold=config.correlation_threshold,
            cointegration_pvalue_threshold=config.cointegration_pvalue_threshold,
            minimum_price_observations=config.minimum_price_observations,
        )
        if config.require_positive_hedge_ratio:
            candidates = candidates.loc[candidates["hedge_ratio"] > 0]
        candidates = candidates.copy()
        candidates["formation_start"] = window.index.min()
        selected = candidates.head(config.max_concurrent_pairs)
        formation_rows.append({
            "formation_date": formation_date,
            "formation_end": formation_end,
            **counts,
            "cointegrated_pairs": len(candidates),
            "selected_pairs": len(selected),
        })
        for _, pair in selected.iterrows():
            pair_records, paths = simulate_pair_window(
                matrix, pair, formation_date, formation_end, end_exclusive, gross_notional, config,
                forced_exit_reason=(
                    "end_of_backtest" if offset == len(formation_dates) - 1 else "reformation"
                ),
            )
            for record, path in zip(pair_records, paths, strict=True):
                records.append(record)
                _add_trade_mark_to_market(
                    daily_gross_pnl, daily_costs, daily_gross_exposure, record, path
                )

    ledger = pd.DataFrame(records, columns=LEDGER_COLUMNS)
    daily_pnl = daily_gross_pnl - daily_costs
    equity_curve = pd.DataFrame({
        "date": evaluation_index,
        "daily_gross_pnl": daily_gross_pnl.to_numpy(),
        "daily_costs": daily_costs.to_numpy(),
        "daily_pnl": daily_pnl.to_numpy(),
        "gross_exposure": daily_gross_exposure.to_numpy(),
    })
    equity_curve["gross_equity"] = 1.0 + equity_curve["daily_gross_pnl"].cumsum()
    equity_curve["equity"] = 1.0 + equity_curve["daily_pnl"].cumsum()
    equity_curve["drawdown"] = equity_curve["equity"] / equity_curve["equity"].cummax() - 1.0
    formations = pd.DataFrame(formation_rows)
    summary = performance_summary(ledger, equity_curve)
    summary.update({"formation_count": len(formations), "start": start, "end": end})

    output_dir.mkdir(parents=True, exist_ok=True)
    ledger.to_parquet(output_dir / "trade_ledger.parquet", index=False)
    equity_curve.to_parquet(output_dir / "equity_curve.parquet", index=False)
    formations.to_parquet(output_dir / "formation_history.parquet", index=False)
    (output_dir / "backtest_metadata.json").write_text(
        json.dumps({
            "schema_version": 1,
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "book": "baseline_no_halo_constraint",
            "source_prices": str(price_path),
            "source_price_metadata": _source_price_metadata(price_path),
            **_git_state(),
            "package_versions": {
                "numpy": _package_version("numpy"),
                "pandas": _package_version("pandas"),
                "pyarrow": _package_version("pyarrow"),
                "statsmodels": _package_version("statsmodels"),
            },
            "universe": {
                "price_tickers": len(matrix.columns),
                "evaluation_price_dates": len(evaluation_index),
            },
            "config": {**asdict(config), "signals": asdict(config.signals)},
            "summary": summary,
            "metric_definitions": {
                "returns": "Cumulative P&L divided by initial portfolio equity of 1.0.",
                "annualised_volatility": "Standard deviation of daily net returns multiplied by sqrt(252).",
                "sharpe_ratio": "Mean daily net return divided by daily standard deviation, multiplied by sqrt(252); zero risk-free rate.",
                "exposure_time": "Fraction of evaluation price dates with positive gross exposure.",
                "maximum_adverse_excursion": "Minimum gross marked-to-market trade return from entry through exit, floored at zero.",
                "maximum_favourable_excursion": "Maximum gross marked-to-market trade return from entry through exit, capped below at zero.",
                "holding_days": "Number of aligned trading-price transitions from entry through exit.",
            },
            "cost_exclusions": ["short_borrow", "funding", "taxes", "market_impact"],
            "limitations": [
                "Current universe is survivorship-biased.",
                "The benchmark uses a current HALO universe but applies no HALO constraint.",
                "Short borrow, funding, taxes, and market impact are excluded.",
            ],
        }, indent=2) + "\n"
    )
    return summary
