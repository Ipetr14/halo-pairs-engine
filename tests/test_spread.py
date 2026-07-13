"""Regression tests for spread calculation and trade-state transitions."""

from __future__ import annotations

import unittest

import numpy as np
import pandas as pd

from src.pairs.spread import SignalConfig, apply_signal_rules, calculate_rolling_spread


class SpreadTests(unittest.TestCase):
    def test_rolling_ols_recovers_known_hedge_ratio(self) -> None:
        index = pd.date_range("2025-01-01", periods=140, freq="B")
        log_b = np.linspace(4.0, 4.8, len(index))
        # A deterministic, small oscillation leaves a non-zero spread variance.
        log_a = 0.3 + 1.7 * log_b + 0.01 * np.sin(np.arange(len(index)))
        prices = pd.DataFrame({"price_a": np.exp(log_a), "price_b": np.exp(log_b)}, index=index)
        result = calculate_rolling_spread(prices, SignalConfig(hedge_window=60, zscore_window=60))
        self.assertAlmostEqual(result["hedge_ratio"].iloc[-1], 1.7, places=2)
        self.assertTrue(np.isfinite(result["zscore"].iloc[-1]))

    def test_signal_rules_enter_and_exit_on_convergence(self) -> None:
        index = pd.date_range("2025-01-01", periods=4, freq="B")
        spread = pd.DataFrame({"zscore": [np.nan, 2.1, 1.0, 0.4]}, index=index)
        output = apply_signal_rules(spread)
        self.assertEqual(output["signal"].tolist(), ["hold", "enter_short_spread", "hold", "exit_convergence"])
        self.assertEqual(output["position_after"].tolist(), [0, -1, -1, 0])
        self.assertEqual(output["exit_reason"].iloc[-1], "convergence")

    def test_signal_rules_stop_before_convergence(self) -> None:
        index = pd.date_range("2025-01-01", periods=3, freq="B")
        spread = pd.DataFrame({"zscore": [-2.1, -3.6, 0.0]}, index=index)
        output = apply_signal_rules(spread)
        self.assertEqual(output["signal"].iloc[0], "enter_long_spread")
        self.assertEqual(output["signal"].iloc[1], "exit_stop")
        self.assertEqual(output["position_after"].iloc[1], 0)


if __name__ == "__main__":
    unittest.main()
