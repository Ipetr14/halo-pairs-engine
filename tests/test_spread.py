"""Regression tests for spread calculation and trade-state transitions."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

import numpy as np
import pandas as pd

from src.pairs.spread import (
    SignalConfig,
    apply_signal_rules,
    calculate_rolling_spread,
    estimate_half_life,
    run_signal_pipeline,
)


class SpreadTests(unittest.TestCase):
    def test_half_life_recovers_known_error_correction_speed(self) -> None:
        spread = pd.Series([0.8**step for step in range(80)])
        self.assertAlmostEqual(
            estimate_half_life(spread), -np.log(2.0) / -0.2, places=6
        )

    def test_half_life_is_missing_without_mean_reversion(self) -> None:
        divergent_spread = pd.Series([1.1**step for step in range(80)])
        self.assertTrue(np.isnan(estimate_half_life(divergent_spread)))
        self.assertTrue(np.isnan(estimate_half_life(pd.Series([1.0] * 80))))

    def test_half_life_requires_enough_observations(self) -> None:
        self.assertTrue(np.isnan(estimate_half_life(pd.Series([1.0, 0.8, 0.64]))))
        with self.assertRaises(ValueError):
            estimate_half_life(pd.Series([1.0, 0.8, 0.64]), minimum_observations=2)

    def test_rolling_ols_recovers_known_hedge_ratio(self) -> None:
        index = pd.date_range("2025-01-01", periods=140, freq="B")
        log_b = np.linspace(4.0, 4.8, len(index))
        # A deterministic, small oscillation leaves a non-zero spread variance.
        log_a = 0.3 + 1.7 * log_b + 0.01 * np.sin(np.arange(len(index)))
        prices = pd.DataFrame(
            {"price_a": np.exp(log_a), "price_b": np.exp(log_b)}, index=index
        )
        result = calculate_rolling_spread(
            prices, SignalConfig(hedge_window=60, zscore_window=60)
        )
        self.assertAlmostEqual(result["hedge_ratio"].iloc[-1], 1.7, places=2)
        self.assertTrue(np.isfinite(result["zscore"].iloc[-1]))

    def test_signal_pipeline_uses_formation_history_only_for_warmup(self) -> None:
        dates = pd.date_range("2025-01-01", periods=80, freq="B")
        log_b = np.linspace(4.0, 4.8, len(dates))
        log_a = 0.3 + 1.4 * log_b + 0.02 * np.sin(np.arange(len(dates)))
        wide = pd.DataFrame({"AAA": np.exp(log_a), "BBB": np.exp(log_b)}, index=dates)
        prices = (
            wide.rename_axis(index="date", columns="yahoo_ticker")
            .stack()
            .rename("adjusted_close")
            .reset_index()
        )
        formation_end = dates[59]
        pairs = pd.DataFrame(
            {
                "ticker_a": ["AAA"],
                "ticker_b": ["BBB"],
                "formation_end": [formation_end],
                "half_life": [5.0],
            }
        )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            price_path = root / "prices.parquet"
            pair_path = root / "pairs.parquet"
            output_path = root / "signals.parquet"
            metadata_path = root / "signals.json"
            prices.to_parquet(price_path, index=False)
            pairs.to_parquet(pair_path, index=False)
            run_signal_pipeline(
                price_path,
                pair_path,
                output_path,
                metadata_path,
                SignalConfig(hedge_window=20, zscore_window=20),
            )
            output = pd.read_parquet(output_path)

        expected = calculate_rolling_spread(
            wide.rename(columns={"AAA": "price_a", "BBB": "price_b"}),
            SignalConfig(hedge_window=20, zscore_window=20),
        )
        self.assertEqual(output["date"].min(), dates[60])
        self.assertTrue(np.isfinite(output.iloc[0]["hedge_ratio"]))
        self.assertTrue(np.isfinite(output.iloc[0]["zscore"]))
        self.assertAlmostEqual(
            output.iloc[0]["zscore"], expected.loc[dates[60], "zscore"]
        )
        self.assertEqual(output.iloc[0]["position_before"], 0)

    def test_signal_rules_enter_and_exit_on_convergence(self) -> None:
        index = pd.date_range("2025-01-01", periods=4, freq="B")
        spread = pd.DataFrame({"zscore": [np.nan, 2.1, 1.0, 0.4]}, index=index)
        output = apply_signal_rules(spread)
        self.assertEqual(
            output["signal"].tolist(),
            ["hold", "enter_short_spread", "hold", "exit_convergence"],
        )
        self.assertEqual(output["position_after"].tolist(), [0, -1, -1, 0])
        self.assertEqual(output["exit_reason"].iloc[-1], "convergence")

    def test_signal_rules_stop_before_convergence(self) -> None:
        index = pd.date_range("2025-01-01", periods=3, freq="B")
        spread = pd.DataFrame({"zscore": [-2.1, -3.6, 0.0]}, index=index)
        output = apply_signal_rules(spread)
        self.assertEqual(output["signal"].iloc[0], "enter_long_spread")
        self.assertEqual(output["signal"].iloc[1], "exit_stop")
        self.assertEqual(output["position_after"].iloc[1], 0)

    def test_signal_rules_exit_at_maximum_holding_period(self) -> None:
        index = pd.date_range("2025-01-01", periods=4, freq="B")
        spread = pd.DataFrame({"zscore": [2.1, 1.5, 1.4, 1.3]}, index=index)
        config = SignalConfig(max_holding_days=3)
        output = apply_signal_rules(spread, config)
        self.assertEqual(
            output["signal"].tolist(),
            ["enter_short_spread", "hold", "hold", "exit_time"],
        )
        self.assertEqual(output["exit_reason"].iloc[-1], "time")
        self.assertEqual(output["position_after"].iloc[-1], 0)


if __name__ == "__main__":
    unittest.main()
