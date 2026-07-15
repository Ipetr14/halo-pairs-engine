"""Regression tests for baseline backtest accounting and date boundaries."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from src.pairs.backtest import (
    BacktestConfig,
    _add_trade_mark_to_market,
    _event_execution_row,
    _trade_record,
    performance_summary,
    run_backtest,
    simulate_pair_window,
)
from src.pairs.spread import SignalConfig


class BacktestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dates = pd.to_datetime(["2025-01-03", "2025-01-06", "2025-01-07"])
        self.prices = pd.DataFrame(
            {"price_a": [100.0, 90.0, 120.0], "price_b": [100.0, 100.0, 100.0]},
            index=self.dates,
        )
        self.pair = pd.Series(
            {
                "ticker_a": "AAA",
                "ticker_b": "BBB",
                "formation_start": pd.Timestamp("2024-01-01"),
                "correlation": 0.8,
                "return_observations": 251,
                "price_observations": 252,
                "cointegration_statistic": -4.0,
                "cointegration_pvalue": 0.01,
                "hedge_ratio": 1.0,
                "intercept": 0.2,
                "half_life": 5.0,
            }
        )

    def _record(self) -> dict[str, object]:
        entry_signal = pd.Series(name=pd.Timestamp("2025-01-02"), dtype=float)
        exit_signal = pd.Series(name=pd.Timestamp("2025-01-06"), dtype=float)
        return _trade_record(
            formation_date=pd.Timestamp("2025-01-02"),
            formation_end=pd.Timestamp("2024-12-31"),
            pair=self.pair,
            entry_signal=entry_signal,
            entry=self.prices.iloc[0],
            exit_signal=exit_signal,
            exit=self.prices.iloc[-1],
            direction="long_spread",
            gross_notional=1.0,
            transaction_cost_per_leg=0.001,
            exit_reason="convergence",
            prices=self.prices,
        )

    def test_trade_record_costs_excursions_and_trading_days(self) -> None:
        record = self._record()
        self.assertAlmostEqual(record["entry_cost"], 0.002)
        self.assertAlmostEqual(record["exit_cost"], 0.002)
        self.assertAlmostEqual(record["gross_pnl"], 0.1)
        self.assertAlmostEqual(record["net_pnl"], 0.096)
        self.assertAlmostEqual(record["maximum_adverse_excursion"], -0.05)
        self.assertAlmostEqual(record["maximum_favourable_excursion"], 0.1)
        self.assertEqual(record["holding_days"], 2)
        self.assertEqual(record["price_observations"], 252)
        self.assertEqual(record["intercept"], 0.2)

    def test_portfolio_mark_to_market_reconciles_to_ledger(self) -> None:
        record = self._record()
        gross = pd.Series(0.0, index=self.dates)
        costs = pd.Series(0.0, index=self.dates)
        exposure = pd.Series(0.0, index=self.dates)
        _add_trade_mark_to_market(gross, costs, exposure, record, self.prices)
        self.assertAlmostEqual(gross.sum(), record["gross_pnl"])
        self.assertAlmostEqual((gross - costs).sum(), record["net_pnl"])
        self.assertTrue(np.allclose(exposure, 1.0))

    def test_event_executes_on_next_available_close(self) -> None:
        signals = pd.DataFrame({"zscore": [2.1, 1.8, 0.4]}, index=self.dates)
        execution = _event_execution_row(
            signals, self.dates[0], pd.Timestamp("2025-02-01")
        )
        self.assertEqual(execution.name, self.dates[1])

    def test_timeout_rate_includes_forced_non_convergence_exits(self) -> None:
        ledger = pd.DataFrame(
            {
                "ticker_a": ["AAA", "AAA", "CCC"],
                "ticker_b": ["BBB", "BBB", "DDD"],
                "gross_pnl": [0.01, -0.01, 0.0],
                "net_pnl": [0.008, -0.012, -0.002],
                "exit_reason": ["convergence", "reformation", "end_of_backtest"],
                "holding_days": [3, 10, 5],
                "half_life": [4.0, 4.0, 6.0],
            }
        )
        curve = pd.DataFrame(
            {
                "daily_pnl": [0.0, -0.006],
                "gross_equity": [1.0, 1.0],
                "equity": [1.0, 0.994],
                "gross_exposure": [0.0, 1.0],
            }
        )
        summary = performance_summary(ledger, curve)
        self.assertAlmostEqual(summary["timed_out_rate"], 2 / 3)
        self.assertAlmostEqual(
            summary["convergence_rate"]
            + summary["broken_pair_rate"]
            + summary["timed_out_rate"],
            1.0,
        )

    def test_pair_simulation_uses_compact_trade_paths(self) -> None:
        dates = pd.date_range("2024-01-01", periods=120, freq="B")
        log_b = np.linspace(4.0, 4.8, len(dates))
        log_a = 0.2 + 1.2 * log_b + 0.03 * np.sin(np.arange(len(dates)) * 0.7)
        matrix = pd.DataFrame({"AAA": np.exp(log_a), "BBB": np.exp(log_b)}, index=dates)
        config = BacktestConfig(
            formation_lookback=40,
            minimum_price_observations=20,
            max_concurrent_pairs=1,
            signals=SignalConfig(
                hedge_window=20,
                zscore_window=20,
                entry_zscore=0.8,
                exit_zscore=0.2,
                stop_zscore=5.0,
                max_holding_days=20,
            ),
        )
        trades = simulate_pair_window(
            matrix,
            self.pair,
            formation_date=dates[80],
            formation_end=dates[79],
            end_exclusive=dates[110],
            gross_notional=1.0,
            config=config,
        )

        self.assertGreater(len(trades), 0)
        for trade in trades:
            self.assertEqual(trade.prices.index.min(), trade.record["entry_date"])
            self.assertEqual(trade.prices.index.max(), trade.record["exit_date"])
            self.assertGreaterEqual(trade.record["entry_signal_date"], dates[80])

    def test_requested_end_caps_final_formation_window(self) -> None:
        dates = pd.date_range("2024-12-20", "2025-02-14", freq="B")
        long_prices = pd.DataFrame(
            {
                "date": np.repeat(dates, 2),
                "yahoo_ticker": ["AAA", "BBB"] * len(dates),
                "adjusted_close": np.tile([100.0, 100.0], len(dates)),
            }
        )
        candidate = self.pair.to_frame().T
        captured_end_dates: list[pd.Timestamp] = []

        def fake_simulation(
            matrix: pd.DataFrame,
            pair: pd.Series,
            formation_date: pd.Timestamp,
            formation_end: pd.Timestamp,
            end_exclusive: pd.Timestamp,
            gross_notional: float,
            config: BacktestConfig,
            forced_exit_reason: str = "reformation",
        ) -> list[object]:
            captured_end_dates.append(end_exclusive)
            self.assertEqual(forced_exit_reason, "end_of_backtest")
            return []

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            price_path = root / "prices.parquet"
            output_dir = root / "output"
            long_prices.to_parquet(price_path, index=False)
            config = BacktestConfig(
                formation_lookback=3,
                minimum_price_observations=3,
                max_concurrent_pairs=1,
                signals=SignalConfig(hedge_window=2, zscore_window=2),
            )
            counts = {
                "eligible_tickers": 2,
                "correlation_candidates": 1,
                "cointegration_tests": 1,
                "cointegration_errors": 0,
                "invalid_half_life_estimates": 0,
            }
            with patch(
                "src.pairs.backtest.form_candidate_pairs",
                return_value=(candidate, counts),
            ):
                with patch(
                    "src.pairs.backtest.simulate_pair_window",
                    side_effect=fake_simulation,
                ):
                    run_backtest(
                        price_path, output_dir, "2025-01-02", "2025-01-31", config
                    )

            curve = pd.read_parquet(output_dir / "equity_curve.parquet")
            metadata = json.loads((output_dir / "backtest_metadata.json").read_text())

        self.assertEqual(captured_end_dates, [pd.Timestamp("2025-02-01")])
        self.assertEqual(
            pd.to_datetime(curve["date"]).max(), pd.Timestamp("2025-01-31")
        )
        self.assertIn("git_commit", metadata)
        self.assertEqual(metadata["universe"]["price_tickers"], 2)
        self.assertEqual(
            metadata["cost_exclusions"],
            ["short_borrow", "funding", "taxes", "market_impact"],
        )


if __name__ == "__main__":
    unittest.main()
