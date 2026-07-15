"""Rolling-OLS spread estimation and stateful mean-reversion trade signals."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.data.frames import aligned_pair_prices, long_prices_to_matrix
from src.utils import package_versions, write_json


REQUIRED_PRICE_COLUMNS = {"date", "yahoo_ticker", "adjusted_close"}
REQUIRED_PAIR_COLUMNS = {"ticker_a", "ticker_b"}
SIGNAL_OUTPUT_COLUMNS = [
    "date",
    "ticker_a",
    "ticker_b",
    "half_life",
    "price_a",
    "price_b",
    "log_price_a",
    "log_price_b",
    "hedge_ratio",
    "intercept",
    "spread",
    "spread_mean",
    "spread_std",
    "zscore",
    "position_before",
    "position_after",
    "holding_days",
    "signal",
    "exit_reason",
]


def estimate_half_life(spread: pd.Series, minimum_observations: int = 20) -> float:
    """Estimate a spread's mean-reversion half-life in trading observations.

    The first-pass estimator fits the discrete error-correction regression
    ``delta_spread_t = alpha + speed * spread_(t-1)`` and returns
    ``-log(2) / speed``. A non-negative speed does not imply mean reversion, so
    it is represented as missing, as required by the experiment contract.
    """
    if minimum_observations < 3:
        raise ValueError("minimum_observations must be at least 3")

    values = pd.to_numeric(pd.Series(spread), errors="coerce").to_numpy(dtype=float)
    values = values[np.isfinite(values)]
    if len(values) < minimum_observations:
        return float("nan")

    lagged = values[:-1]
    if np.isclose(np.var(lagged), 0.0):
        return float("nan")

    changes = np.diff(values)
    design = np.column_stack((np.ones(len(lagged)), lagged))
    _, speed = np.linalg.lstsq(design, changes, rcond=None)[0]
    if not np.isfinite(speed) or speed >= 0:
        return float("nan")

    half_life = -np.log(2.0) / speed
    return (
        float(half_life) if np.isfinite(half_life) and half_life > 0 else float("nan")
    )


@dataclass(frozen=True)
class SignalConfig:
    """First-pass rules agreed in docs/experiment-definitions.md."""

    hedge_window: int = 60
    zscore_window: int = 60
    entry_zscore: float = 2.0
    exit_zscore: float = 0.5
    stop_zscore: float = 3.5
    max_holding_days: int = 60

    @property
    def warmup_observations(self) -> int:
        """Rows needed before the first fully formed rolling z-score."""
        return self.hedge_window + self.zscore_window - 2

    def validate(self) -> None:
        if self.hedge_window < 2 or self.zscore_window < 2:
            raise ValueError("hedge_window and zscore_window must each be at least 2")
        if not 0 <= self.exit_zscore < self.entry_zscore < self.stop_zscore:
            raise ValueError("Require exit_zscore < entry_zscore < stop_zscore")
        if self.max_holding_days < 1:
            raise ValueError("max_holding_days must be positive")


def pair_price_frame(
    prices: pd.DataFrame, ticker_a: str, ticker_b: str
) -> pd.DataFrame:
    """Return aligned positive closes for one pair, without filling holidays."""
    missing = REQUIRED_PRICE_COLUMNS.difference(prices.columns)
    if missing:
        raise ValueError(f"Price data is missing columns: {sorted(missing)}")
    pair = prices.loc[prices["yahoo_ticker"].isin([ticker_a, ticker_b])]
    return aligned_pair_prices(long_prices_to_matrix(pair), ticker_a, ticker_b)


def calculate_rolling_spread(
    aligned_prices: pd.DataFrame,
    config: SignalConfig = SignalConfig(),
) -> pd.DataFrame:
    """Estimate rolling OLS alpha/beta, then calculate spread and z-score.

    Every value on date *t* uses observations available through that close only.
    The caller executes any resulting signal on the next tradable close.
    """
    config.validate()
    required = {"price_a", "price_b"}
    if not required.issubset(aligned_prices.columns):
        raise ValueError("aligned_prices must contain price_a and price_b")
    frame = aligned_prices.loc[:, ["price_a", "price_b"]].copy().dropna()
    frame = frame.loc[(frame["price_a"] > 0) & (frame["price_b"] > 0)]
    frame["log_price_a"] = np.log(frame["price_a"])
    frame["log_price_b"] = np.log(frame["price_b"])

    min_periods = config.hedge_window
    rolling_a = frame["log_price_a"].rolling(
        config.hedge_window, min_periods=min_periods
    )
    rolling_b = frame["log_price_b"].rolling(
        config.hedge_window, min_periods=min_periods
    )
    mean_a = rolling_a.mean()
    mean_b = rolling_b.mean()
    covariance = rolling_a.cov(frame["log_price_b"])
    variance_b = rolling_b.var(ddof=1)
    frame["hedge_ratio"] = covariance / variance_b.replace(0, np.nan)
    frame["intercept"] = mean_a - frame["hedge_ratio"] * mean_b
    frame["spread"] = (
        frame["log_price_a"]
        - frame["intercept"]
        - frame["hedge_ratio"] * frame["log_price_b"]
    )
    rolling_spread = frame["spread"].rolling(
        config.zscore_window, min_periods=config.zscore_window
    )
    frame["spread_mean"] = rolling_spread.mean()
    frame["spread_std"] = rolling_spread.std(ddof=1)
    frame["zscore"] = (frame["spread"] - frame["spread_mean"]) / frame[
        "spread_std"
    ].replace(0, np.nan)
    return frame


def apply_signal_rules(
    spread_frame: pd.DataFrame, config: SignalConfig = SignalConfig()
) -> pd.DataFrame:
    """Apply entry, exit, stop, and maximum-holding rules to z-scores.

    `position_after` is +1 for long spread (long A / short B) and -1 for short
    spread (short A / long B). An event observed at close *t* is executable at
    the next available close, not at the close used to calculate it.
    """
    config.validate()
    signals = spread_frame.copy()
    position = 0
    holding_days = 0
    positions_before: list[int] = []
    positions_after: list[int] = []
    holding_days_history: list[int] = []
    signal_history: list[str] = []
    exit_reasons: list[str | None] = []
    for zscore in signals["zscore"].to_numpy():
        position_before = position
        signal = "hold"
        exit_reason: str | None = None

        if not np.isfinite(zscore):
            pass
        elif position == 0:
            if zscore >= config.entry_zscore:
                position = -1
                holding_days = 0
                signal = "enter_short_spread"
            elif zscore <= -config.entry_zscore:
                position = 1
                holding_days = 0
                signal = "enter_long_spread"
        else:
            holding_days += 1
            if abs(zscore) >= config.stop_zscore:
                position = 0
                signal = "exit_stop"
                exit_reason = "stop"
                holding_days = 0
            elif abs(zscore) <= config.exit_zscore:
                position = 0
                signal = "exit_convergence"
                exit_reason = "convergence"
                holding_days = 0
            elif holding_days >= config.max_holding_days:
                position = 0
                signal = "exit_time"
                exit_reason = "time"
                holding_days = 0

        positions_before.append(position_before)
        positions_after.append(position)
        holding_days_history.append(holding_days)
        signal_history.append(signal)
        exit_reasons.append(exit_reason)

    signals["position_before"] = pd.Series(
        positions_before, index=signals.index, dtype="int8"
    )
    signals["position_after"] = pd.Series(
        positions_after, index=signals.index, dtype="int8"
    )
    signals["holding_days"] = pd.Series(
        holding_days_history, index=signals.index, dtype="int16"
    )
    signals["signal"] = pd.Series(signal_history, index=signals.index, dtype="string")
    signals["exit_reason"] = pd.Series(
        exit_reasons, index=signals.index, dtype="string"
    )
    return signals


def generate_pair_signals(
    prices: pd.DataFrame,
    ticker_a: str,
    ticker_b: str,
    config: SignalConfig = SignalConfig(),
) -> pd.DataFrame:
    """Generate the full observable spread/signal history for one fixed pair."""
    aligned = pair_price_frame(prices, ticker_a, ticker_b)
    return _generate_aligned_signals(aligned, ticker_a, ticker_b, config)


def _generate_aligned_signals(
    aligned: pd.DataFrame,
    ticker_a: str,
    ticker_b: str,
    config: SignalConfig,
    signal_start_exclusive: pd.Timestamp | None = None,
) -> pd.DataFrame:
    """Generate signals from an already aligned pair price frame."""
    if aligned.empty:
        return pd.DataFrame()
    spread = calculate_rolling_spread(aligned, config)
    if signal_start_exclusive is not None:
        spread = spread.loc[spread.index > signal_start_exclusive]
    if spread.empty:
        return pd.DataFrame()
    signals = apply_signal_rules(spread, config)
    signals.insert(0, "ticker_b", ticker_b)
    signals.insert(0, "ticker_a", ticker_a)
    return signals.reset_index(names="date")


def _signal_price_window(
    aligned: pd.DataFrame,
    formation_end: pd.Timestamp,
    config: SignalConfig,
) -> pd.DataFrame:
    """Keep only the pre-formation rows needed to warm rolling statistics."""
    future = aligned.loc[aligned.index > formation_end]
    if future.empty:
        return future
    warmup = aligned.loc[aligned.index <= formation_end].tail(
        config.warmup_observations
    )
    return pd.concat([warmup, future])


def run_signal_pipeline(
    price_path: Path,
    pairs_path: Path,
    output_path: Path,
    metadata_path: Path,
    config: SignalConfig = SignalConfig(),
    include_formation_history: bool = False,
) -> dict[str, Any]:
    """Generate monitoring signals for a formed set of pairs.

    Default behaviour uses only observations strictly after each pair's
    `formation_end`, avoiding the false appearance of a historical backtest with
    pairs selected using later information. A4 will call the same functions
    inside its monthly walk-forward loop.
    """
    config.validate()
    price_matrix = long_prices_to_matrix(pd.read_parquet(price_path))
    pairs = pd.read_parquet(pairs_path)
    missing = REQUIRED_PAIR_COLUMNS.difference(pairs.columns)
    if missing:
        raise ValueError(f"Candidate pairs are missing columns: {sorted(missing)}")

    generated: list[pd.DataFrame] = []
    for pair in pairs.itertuples(index=False):
        ticker_a, ticker_b = pair.ticker_a, pair.ticker_b
        aligned = aligned_pair_prices(price_matrix, ticker_a, ticker_b)
        formation_end = getattr(pair, "formation_end", None)
        signal_start = (
            pd.Timestamp(formation_end)
            if not include_formation_history and formation_end is not None
            else None
        )
        if signal_start is not None:
            aligned = _signal_price_window(aligned, signal_start, config)
        pair_signals = _generate_aligned_signals(
            aligned,
            ticker_a,
            ticker_b,
            config,
            signal_start_exclusive=signal_start,
        )
        if not pair_signals.empty:
            pair_signals.insert(3, "half_life", getattr(pair, "half_life", np.nan))
            generated.append(pair_signals)

    output = (
        pd.concat(generated, ignore_index=True)
        if generated
        else pd.DataFrame(columns=SIGNAL_OUTPUT_COLUMNS)
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output.to_parquet(output_path, index=False)
    summary = {
        "pairs_requested": len(pairs),
        "pairs_with_valid_half_life": (
            int(pairs["half_life"].notna().sum()) if "half_life" in pairs else 0
        ),
        "pairs_with_signal_history": (
            int(output[["ticker_a", "ticker_b"]].drop_duplicates().shape[0])
            if not output.empty
            else 0
        ),
        "signal_rows": len(output),
        "entry_events": int(output["signal"].str.startswith("enter_").sum())
        if not output.empty
        else 0,
        "exit_events": int(output["signal"].str.startswith("exit_").sum())
        if not output.empty
        else 0,
    }
    metadata = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_prices": str(price_path),
        "source_pairs": str(pairs_path),
        "include_formation_history": include_formation_history,
        "config": asdict(config),
        "package_versions": package_versions("numpy", "pandas"),
        "summary": summary,
        "execution_timing": "Signals observed at a close are executable at the next available close.",
    }
    write_json(metadata_path, metadata)
    return summary
