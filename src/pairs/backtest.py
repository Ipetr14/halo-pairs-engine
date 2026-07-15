"""Walk-forward, no-HALO baseline backtest for the pairs engine."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import json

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
    "formation_date", "formation_end", "ticker_a", "ticker_b", "correlation",
    "cointegration_pvalue", "hedge_ratio", "half_life", "entry_signal_date", "entry_date",
    "exit_signal_date", "exit_date", "direction", "entry_price_a", "entry_price_b",
    "exit_price_a", "exit_price_b", "gross_notional", "entry_cost", "exit_cost",
    "gross_pnl", "net_pnl", "net_return", "holding_days", "exit_reason",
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


def _aligned_pair_prices(matrix: pd.DataFrame, ticker_a: str, ticker_b: str, end: pd.Timestamp) -> pd.DataFrame:
    if ticker_a not in matrix.columns or ticker_b not in matrix.columns:
        return pd.DataFrame(columns=["price_a", "price_b"], index=pd.DatetimeIndex([], name="date"))
    return (
        matrix.loc[matrix.index <= end, [ticker_a, ticker_b]]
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
) -> dict[str, Any]:
    side = 1 if direction == "long_spread" else -1
    # Equal long and short dollar notional keeps the initial position dollar-neutral.
    shares_a = side * (gross_notional / 2) / entry["price_a"]
    shares_b = -side * (gross_notional / 2) / entry["price_b"]
    gross_pnl = shares_a * (exit["price_a"] - entry["price_a"]) + shares_b * (exit["price_b"] - entry["price_b"])
    entry_cost = gross_notional * transaction_cost_per_leg
    exit_cost = gross_notional * transaction_cost_per_leg
    net_pnl = gross_pnl - entry_cost - exit_cost
    return {
        "formation_date": formation_date,
        "formation_end": formation_end,
        "ticker_a": pair["ticker_a"],
        "ticker_b": pair["ticker_b"],
        "correlation": pair["correlation"],
        "cointegration_pvalue": pair["cointegration_pvalue"],
        "hedge_ratio": pair["hedge_ratio"],
        "half_life": pair.get("half_life", np.nan),
        "entry_signal_date": entry_signal.name,
        "entry_date": entry.name,
        "exit_signal_date": exit_signal.name if exit_signal is not None else pd.NaT,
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
        "net_return": net_pnl / gross_notional,
        "holding_days": int((exit.name - entry.name).days),
        "exit_reason": exit_reason,
    }


def _add_trade_mark_to_market(daily_pnl: pd.Series, trade: dict[str, Any], prices: pd.DataFrame) -> None:
    """Add a trade's execution-to-execution P&L and costs to the portfolio series."""
    path = prices.loc[(prices.index >= trade["entry_date"]) & (prices.index <= trade["exit_date"])].copy()
    if path.empty:
        return
    side = 1 if trade["direction"] == "long_spread" else -1
    shares_a = side * (trade["gross_notional"] / 2) / trade["entry_price_a"]
    shares_b = -side * (trade["gross_notional"] / 2) / trade["entry_price_b"]
    changes = shares_a * path["price_a"].diff().fillna(0.0) + shares_b * path["price_b"].diff().fillna(0.0)
    daily_pnl.loc[changes.index] += changes
    daily_pnl.loc[trade["entry_date"]] -= trade["entry_cost"]
    daily_pnl.loc[trade["exit_date"]] -= trade["exit_cost"]


def simulate_pair_window(
    matrix: pd.DataFrame,
    pair: pd.Series,
    formation_date: pd.Timestamp,
    formation_end: pd.Timestamp,
    end_exclusive: pd.Timestamp,
    gross_notional: float,
    config: BacktestConfig,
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
                direction, gross_notional, config.transaction_cost_per_leg, "reformation",
            )
            records.append(record)
            paths.append(aligned.loc[:, ["price_a", "price_b"]])
    return records, paths


def performance_summary(ledger: pd.DataFrame, equity_curve: pd.DataFrame) -> dict[str, Any]:
    if ledger.empty:
        return {"trade_count": 0, "net_pnl": 0.0, "total_return": 0.0, "max_drawdown": 0.0}
    drawdown = equity_curve["equity"] / equity_curve["equity"].cummax() - 1.0
    convergence_rate = float((ledger["exit_reason"] == "convergence").mean())
    broken_rate = float((ledger["exit_reason"] == "stop").mean())
    return {
        "trade_count": len(ledger),
        "pair_count": int(ledger[["ticker_a", "ticker_b"]].drop_duplicates().shape[0]),
        "net_pnl": float(ledger["net_pnl"].sum()),
        "total_return": float(equity_curve["equity"].iloc[-1] - 1.0),
        "max_drawdown": float(drawdown.min()),
        "convergence_rate": convergence_rate,
        "broken_pair_rate": broken_rate,
        "timed_out_rate": float((ledger["exit_reason"] == "time").mean()),
        "reformation_exit_rate": float((ledger["exit_reason"] == "reformation").mean()),
        "median_holding_days": float(ledger["holding_days"].median()),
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
    matrix = load_price_matrix(price_path)
    formation_dates = monthly_formation_dates(matrix.index, start, end)
    daily_pnl = pd.Series(0.0, index=matrix.index[(matrix.index >= pd.Timestamp(start)) & (matrix.index <= pd.Timestamp(end))])
    records: list[dict[str, Any]] = []
    formation_rows: list[dict[str, Any]] = []
    gross_notional = config.gross_leverage / config.max_concurrent_pairs

    for offset, formation_date in enumerate(formation_dates):
        prior_dates = matrix.index[matrix.index < formation_date]
        if len(prior_dates) < config.formation_lookback:
            continue
        formation_end = prior_dates[-1]
        end_exclusive = formation_dates[offset + 1] if offset + 1 < len(formation_dates) else matrix.index[-1] + pd.Timedelta(days=1)
        window = matrix.loc[matrix.index <= formation_end].tail(config.formation_lookback)
        candidates, counts = form_candidate_pairs(
            window,
            correlation_threshold=config.correlation_threshold,
            cointegration_pvalue_threshold=config.cointegration_pvalue_threshold,
            minimum_price_observations=config.minimum_price_observations,
        )
        if config.require_positive_hedge_ratio:
            candidates = candidates.loc[candidates["hedge_ratio"] > 0]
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
                matrix, pair, formation_date, formation_end, end_exclusive, gross_notional, config
            )
            for record, path in zip(pair_records, paths, strict=True):
                records.append(record)
                _add_trade_mark_to_market(daily_pnl, record, path)

    ledger = pd.DataFrame(records, columns=LEDGER_COLUMNS)
    equity_curve = pd.DataFrame({"date": daily_pnl.index, "daily_pnl": daily_pnl.to_numpy()})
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
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "book": "baseline_no_halo_constraint",
            "source_prices": str(price_path),
            "config": {**asdict(config), "signals": asdict(config.signals)},
            "summary": summary,
            "limitations": [
                "Current universe is survivorship-biased.",
                "The benchmark uses a current HALO universe but applies no HALO constraint.",
                "Short borrow, funding, taxes, and market impact are excluded.",
            ],
        }, indent=2) + "\n"
    )
    return summary
