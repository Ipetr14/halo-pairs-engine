"""Walk-forward, no-HALO baseline backtest for the pairs engine."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import json

import numpy as np
import pandas as pd

from src.data.frames import aligned_pair_prices, load_price_matrix
from src.pairs.formation import form_candidate_pairs, load_halo_scores
from src.pairs.spread import SignalConfig, apply_signal_rules, calculate_rolling_spread
from src.utils import git_state, package_versions, write_json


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
    halo_scores_path: Path | None = None
    max_halo_gap: float | None = None
    min_halo_gap: float | None = None
    signals: SignalConfig = SignalConfig()

    def validate(self) -> None:
        if self.formation_lookback < self.minimum_price_observations:
            raise ValueError(
                "formation_lookback must be at least minimum_price_observations"
            )
        if self.max_concurrent_pairs < 1:
            raise ValueError("max_concurrent_pairs must be positive")
        if self.gross_leverage <= 0:
            raise ValueError("gross_leverage must be positive")
        if not 0 <= self.transaction_cost_per_leg < 1:
            raise ValueError("transaction_cost_per_leg must be in [0, 1)")
        if self.max_halo_gap is not None and not 0 <= self.max_halo_gap <= 1:
            raise ValueError("max_halo_gap must be in [0, 1]")
        if self.min_halo_gap is not None and not 0 <= self.min_halo_gap <= 1:
            raise ValueError("min_halo_gap must be in [0, 1]")
        if self.max_halo_gap is not None and self.min_halo_gap is not None:
            raise ValueError("max_halo_gap and min_halo_gap cannot both be configured")
        if (
            self.max_halo_gap is not None or self.min_halo_gap is not None
        ) and self.halo_scores_path is None:
            raise ValueError(
                "halo_scores_path is required when a HALO gap bound is configured"
            )
        self.signals.validate()


LEDGER_COLUMNS = [
    "formation_date",
    "formation_start",
    "formation_end",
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
    "hedge_ratio",
    "intercept",
    "half_life",
    "entry_signal_date",
    "entry_signal_zscore",
    "entry_hedge_ratio",
    "entry_date",
    "exit_signal_date",
    "exit_signal_zscore",
    "exit_date",
    "direction",
    "entry_price_a",
    "entry_price_b",
    "exit_price_a",
    "exit_price_b",
    "gross_notional",
    "entry_cost",
    "exit_cost",
    "gross_pnl",
    "net_pnl",
    "gross_return",
    "net_return",
    "maximum_adverse_excursion",
    "maximum_favourable_excursion",
    "holding_days",
    "exit_reason",
]
TIMED_OUT_REASONS = {"time", "reformation", "end_of_backtest"}


@dataclass(frozen=True)
class SimulatedTrade:
    """One ledger record and its entry-to-exit price path."""

    record: dict[str, Any]
    prices: pd.DataFrame


def monthly_formation_dates(
    index: pd.DatetimeIndex, start: str, end: str
) -> list[pd.Timestamp]:
    """Choose the first available price date in each evaluation month."""
    dates = index[(index >= pd.Timestamp(start)) & (index <= pd.Timestamp(end))]
    if dates.empty:
        raise ValueError("No price dates fall inside the requested backtest period")
    return dates.to_series().groupby(dates.to_period("M")).min().tolist()


def _event_execution_row(
    signals: pd.DataFrame,
    event_date: pd.Timestamp,
    end_exclusive: pd.Timestamp,
) -> pd.Series | None:
    position = signals.index.get_loc(event_date)
    if isinstance(position, slice):
        position = position.start
    if position + 1 >= len(signals):
        return None
    execution = signals.iloc[position + 1]
    return execution if execution.name < end_exclusive else None


def _position_shares(
    direction: str,
    gross_notional: float,
    price_a: float,
    price_b: float,
) -> tuple[float, float]:
    """Return equal-dollar long/short shares for a pair position."""
    side = 1 if direction == "long_spread" else -1
    leg_notional = gross_notional / 2
    return side * leg_notional / price_a, -side * leg_notional / price_b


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
    shares_a, shares_b = _position_shares(
        direction, gross_notional, entry["price_a"], entry["price_b"]
    )
    gross_pnl = shares_a * (exit["price_a"] - entry["price_a"]) + shares_b * (
        exit["price_b"] - entry["price_b"]
    )
    # Each leg carries gross_notional / 2, so charging the per-leg rate on both
    # legs costs gross_notional * rate per side, not double that.
    entry_cost = gross_notional * transaction_cost_per_leg
    exit_cost = gross_notional * transaction_cost_per_leg
    net_pnl = gross_pnl - entry_cost - exit_cost
    path = prices.loc[entry.name : exit.name]
    path_pnl = shares_a * (path["price_a"] - entry["price_a"]) + shares_b * (
        path["price_b"] - entry["price_b"]
    )
    path_returns = path_pnl / gross_notional
    return {
        "formation_date": formation_date,
        "formation_start": pair.get("formation_start", pd.NaT),
        "formation_end": formation_end,
        "ticker_a": pair["ticker_a"],
        "ticker_b": pair["ticker_b"],
        "halo_score_a": pair.get("halo_score_a", np.nan),
        "halo_score_b": pair.get("halo_score_b", np.nan),
        "halo_gap": pair.get("halo_gap", np.nan),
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
        "exit_signal_zscore": (
            exit_signal.get("zscore", np.nan) if exit_signal is not None else np.nan
        ),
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
    path = prices.loc[trade["entry_date"] : trade["exit_date"]]
    if path.empty:
        return
    shares_a, shares_b = _position_shares(
        trade["direction"],
        trade["gross_notional"],
        trade["entry_price_a"],
        trade["entry_price_b"],
    )
    changes = shares_a * path["price_a"].diff().fillna(0.0) + shares_b * path[
        "price_b"
    ].diff().fillna(0.0)
    daily_gross_pnl.loc[changes.index] += changes
    daily_costs.loc[trade["entry_date"]] += trade["entry_cost"]
    daily_costs.loc[trade["exit_date"]] += trade["exit_cost"]
    daily_gross_exposure.loc[path.index] += trade["gross_notional"]


def simulate_pair_window(
    matrix: pd.DataFrame,
    pair: pd.Series,
    formation_date: pd.Timestamp,
    formation_end: pd.Timestamp,
    entry_end_exclusive: pd.Timestamp,
    hard_end_exclusive: pd.Timestamp,
    gross_notional: float,
    config: BacktestConfig,
    open_until: pd.Timestamp | None = None,
) -> list[SimulatedTrade]:
    """Trade one formed pair, entering only before the next monthly reformation.

    Entries must execute before ``entry_end_exclusive`` (the next formation
    date), but open positions run to their natural convergence, stop, or time
    exits; only ``hard_end_exclusive`` (the backtest end) force-closes them.
    Entries executing on or before ``open_until`` are skipped so a pair
    re-selected while an earlier trade is still open cannot double up.
    """
    aligned = aligned_pair_prices(
        matrix,
        pair["ticker_a"],
        pair["ticker_b"],
        end_exclusive=hard_end_exclusive,
    )
    if aligned.empty:
        return []
    future = aligned.loc[aligned.index >= formation_date]
    warmup = aligned.loc[aligned.index < formation_date].tail(
        config.signals.warmup_observations
    )
    aligned = pd.concat([warmup, future])
    spread = calculate_rolling_spread(aligned, config.signals)
    trade_period = spread.loc[
        (spread.index >= formation_date) & (spread.index < hard_end_exclusive)
    ]
    signals = apply_signal_rules(trade_period, config.signals)
    trades: list[SimulatedTrade] = []
    open_trade: tuple[pd.Series, pd.Series, str] | None = None

    for event_date, event in signals.loc[signals["signal"].ne("hold")].iterrows():
        execution = _event_execution_row(signals, event_date, hard_end_exclusive)
        if execution is None:
            continue
        if event["signal"].startswith("enter_") and open_trade is None:
            if execution.name >= entry_end_exclusive:
                continue
            if open_until is not None and execution.name <= open_until:
                continue
            direction = (
                "long_spread"
                if event["signal"] == "enter_long_spread"
                else "short_spread"
            )
            open_trade = (event, execution, direction)
        elif event["signal"].startswith("exit_") and open_trade is not None:
            entry_signal, entry, direction = open_trade
            path = aligned.loc[entry.name : execution.name, ["price_a", "price_b"]]
            record = _trade_record(
                formation_date,
                formation_end,
                pair,
                entry_signal,
                entry,
                event,
                execution,
                direction,
                gross_notional,
                config.transaction_cost_per_leg,
                str(event["exit_reason"]),
                path,
            )
            trades.append(SimulatedTrade(record, path))
            open_trade = None

    if open_trade is not None:
        entry_signal, entry, direction = open_trade
        closeable = aligned.loc[
            (aligned.index >= entry.name) & (aligned.index < hard_end_exclusive)
        ]
        if len(closeable) >= 1:
            forced_exit = closeable.iloc[-1]
            path = aligned.loc[entry.name : forced_exit.name, ["price_a", "price_b"]]
            record = _trade_record(
                formation_date,
                formation_end,
                pair,
                entry_signal,
                entry,
                None,
                forced_exit,
                direction,
                gross_notional,
                config.transaction_cost_per_leg,
                "end_of_backtest",
                path,
            )
            trades.append(SimulatedTrade(record, path))
    return trades


def performance_summary(
    ledger: pd.DataFrame, equity_curve: pd.DataFrame
) -> dict[str, Any]:
    daily_returns = equity_curve["daily_pnl"] / equity_curve["equity"].shift(1).fillna(
        1.0
    )
    daily_volatility = (
        float(daily_returns.std(ddof=1)) if len(daily_returns) > 1 else 0.0
    )
    annualised_volatility = daily_volatility * np.sqrt(252)
    sharpe_ratio = (
        float(daily_returns.mean() / daily_volatility * np.sqrt(252))
        if daily_volatility > 0
        else 0.0
    )
    drawdown = equity_curve["equity"] / equity_curve["equity"].cummax() - 1.0
    common = {
        "trade_count": len(ledger),
        "pair_count": (
            int(ledger[["ticker_a", "ticker_b"]].drop_duplicates().shape[0])
            if not ledger.empty
            else 0
        ),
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
        "timed_out_rate": float(ledger["exit_reason"].isin(TIMED_OUT_REASONS).mean()),
        "reformation_exit_rate": float((ledger["exit_reason"] == "reformation").mean()),
        "end_of_backtest_exit_rate": float(
            (ledger["exit_reason"] == "end_of_backtest").mean()
        ),
        "net_win_rate": float(ledger["net_pnl"].gt(0).mean()),
        "median_holding_days": float(ledger["holding_days"].median()),
        "median_half_life": float(ledger["half_life"].median()),
    }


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
    *,
    book: str = "baseline_no_halo_constraint",
) -> dict[str, Any]:
    """Run a monthly walk-forward pairs backtest."""
    config.validate()
    if pd.Timestamp(start) > pd.Timestamp(end):
        raise ValueError("start must be on or before end")
    matrix = load_price_matrix(price_path)
    halo_scores = (
        load_halo_scores(config.halo_scores_path)
        if config.halo_scores_path is not None
        else None
    )
    formation_dates = monthly_formation_dates(matrix.index, start, end)
    evaluation_index = matrix.index[
        (matrix.index >= pd.Timestamp(start)) & (matrix.index <= pd.Timestamp(end))
    ]
    daily_gross_pnl = pd.Series(0.0, index=evaluation_index)
    daily_costs = pd.Series(0.0, index=evaluation_index)
    daily_gross_exposure = pd.Series(0.0, index=evaluation_index)
    records: list[dict[str, Any]] = []
    formation_rows: list[dict[str, Any]] = []
    gross_notional = config.gross_leverage / config.max_concurrent_pairs
    hard_end_exclusive = pd.Timestamp(end) + pd.Timedelta(days=1)
    pair_open_until: dict[tuple[str, str], pd.Timestamp] = {}

    for offset, formation_date in enumerate(formation_dates):
        prior_dates = matrix.index[matrix.index < formation_date]
        if len(prior_dates) < config.formation_lookback:
            continue
        formation_end = prior_dates[-1]
        entry_end_exclusive = (
            formation_dates[offset + 1]
            if offset + 1 < len(formation_dates)
            else hard_end_exclusive
        )
        window = matrix.loc[matrix.index <= formation_end].tail(
            config.formation_lookback
        )
        candidates, counts = form_candidate_pairs(
            window,
            correlation_threshold=config.correlation_threshold,
            cointegration_pvalue_threshold=config.cointegration_pvalue_threshold,
            minimum_price_observations=config.minimum_price_observations,
            halo_scores=halo_scores,
            max_halo_gap=config.max_halo_gap,
            min_halo_gap=config.min_halo_gap,
        )
        if config.require_positive_hedge_ratio:
            candidates = candidates.loc[candidates["hedge_ratio"] > 0]
        candidates = candidates.copy()
        candidates["formation_start"] = window.index.min()
        selected = candidates.head(config.max_concurrent_pairs)
        formation_rows.append(
            {
                "formation_date": formation_date,
                "formation_end": formation_end,
                **counts,
                "cointegrated_pairs": len(candidates),
                "selected_pairs": len(selected),
            }
        )
        for _, pair in selected.iterrows():
            pair_key = (str(pair["ticker_a"]), str(pair["ticker_b"]))
            trades = simulate_pair_window(
                matrix,
                pair,
                formation_date,
                formation_end,
                entry_end_exclusive,
                hard_end_exclusive,
                gross_notional,
                config,
                open_until=pair_open_until.get(pair_key),
            )
            for trade in trades:
                records.append(trade.record)
                exit_date = trade.record["exit_date"]
                if (
                    pair_key not in pair_open_until
                    or exit_date > pair_open_until[pair_key]
                ):
                    pair_open_until[pair_key] = exit_date
                _add_trade_mark_to_market(
                    daily_gross_pnl,
                    daily_costs,
                    daily_gross_exposure,
                    trade.record,
                    trade.prices,
                )

    ledger = pd.DataFrame(records, columns=LEDGER_COLUMNS)
    daily_pnl = daily_gross_pnl - daily_costs
    equity_curve = pd.DataFrame(
        {
            "date": evaluation_index,
            "daily_gross_pnl": daily_gross_pnl.to_numpy(),
            "daily_costs": daily_costs.to_numpy(),
            "daily_pnl": daily_pnl.to_numpy(),
            "gross_exposure": daily_gross_exposure.to_numpy(),
        }
    )
    equity_curve["gross_equity"] = 1.0 + equity_curve["daily_gross_pnl"].cumsum()
    equity_curve["equity"] = 1.0 + equity_curve["daily_pnl"].cumsum()
    equity_curve["drawdown"] = (
        equity_curve["equity"] / equity_curve["equity"].cummax() - 1.0
    )
    formations = pd.DataFrame(formation_rows)
    summary = performance_summary(ledger, equity_curve)
    summary.update({"formation_count": len(formations), "start": start, "end": end})
    serialised_config = asdict(config)
    serialised_config["halo_scores_path"] = (
        str(config.halo_scores_path) if config.halo_scores_path is not None else None
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    ledger.to_parquet(output_dir / "trade_ledger.parquet", index=False)
    equity_curve.to_parquet(output_dir / "equity_curve.parquet", index=False)
    formations.to_parquet(output_dir / "formation_history.parquet", index=False)
    write_json(
        output_dir / "backtest_metadata.json",
        {
            "schema_version": 1,
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "book": book,
            "source_prices": str(price_path),
            "source_price_metadata": _source_price_metadata(price_path),
            **git_state(Path(__file__).resolve().parents[2]),
            "package_versions": package_versions(
                "numpy", "pandas", "pyarrow", "statsmodels"
            ),
            "universe": {
                "price_tickers": len(matrix.columns),
                "evaluation_price_dates": len(evaluation_index),
            },
            "config": serialised_config,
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
                "Positions carried past monthly reformation can push gross exposure above the configured leverage; see maximum_gross_exposure.",
            ],
        },
    )
    return summary
