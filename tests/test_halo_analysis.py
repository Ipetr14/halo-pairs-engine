"""Unit tests for HALO outcome analysis."""

from __future__ import annotations

import unittest

import numpy as np
import pandas as pd

from src.analysis.halo import (
    convergence_regression,
    gap_bucket_outcomes,
    pair_clustered_bootstrap,
)


class PairClusteredBootstrapTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ledger = pd.DataFrame(
            {
                "ticker_a": ["AAA", "AAA", "CCC", "CCC", "CCC"],
                "ticker_b": ["BBB", "BBB", "DDD", "DDD", "DDD"],
                "row_id": ["a1", "a2", "c1", "c2", "c3"],
                "value": [1.0, 3.0, 10.0, 20.0, 30.0],
            }
        )

    def test_resamples_whole_clusters_and_is_reproducible(self) -> None:
        observed_sample_sizes: list[int] = []

        def checked_mean(sample: pd.DataFrame) -> float:
            counts = sample.groupby(["ticker_a", "ticker_b"]).size().to_dict()
            self.assertEqual(counts.get(("AAA", "BBB"), 0) % 2, 0)
            self.assertEqual(counts.get(("CCC", "DDD"), 0) % 3, 0)
            for ticker, expected_ids in (
                ("AAA", {"a1", "a2"}),
                ("CCC", {"c1", "c2", "c3"}),
            ):
                selected = sample.loc[sample["ticker_a"].eq(ticker), "row_id"]
                if not selected.empty:
                    self.assertEqual(set(selected), expected_ids)
                    self.assertEqual(selected.value_counts().nunique(), 1)
            observed_sample_sizes.append(len(sample))
            return float(sample["value"].mean())

        first = pair_clustered_bootstrap(
            self.ledger, checked_mean, n_boot=100, seed=7
        )
        second = pair_clustered_bootstrap(
            self.ledger,
            lambda sample: float(sample["value"].mean()),
            n_boot=100,
            seed=7,
        )

        self.assertEqual(first, second)
        self.assertEqual(first.n_clusters, 2)
        self.assertEqual(first.n_resamples, 100)
        self.assertEqual(first.n_finite_resamples, 100)
        self.assertAlmostEqual(first.point_estimate, 12.8)
        self.assertTrue({4, 6}.intersection(observed_sample_sizes))

    def test_discards_and_reports_nonfinite_resamples(self) -> None:
        def sometimes_nonfinite(sample: pd.DataFrame) -> float:
            if sample["ticker_a"].eq("CCC").all():
                return np.nan
            return float(sample["value"].mean())

        result = pair_clustered_bootstrap(
            self.ledger, sometimes_nonfinite, n_boot=100, seed=3
        )
        self.assertGreater(result.n_finite_resamples, 0)
        self.assertLess(result.n_finite_resamples, result.n_resamples)
        self.assertTrue(np.isfinite(result.lower_ci))

    def test_rejects_invalid_inputs(self) -> None:
        with self.assertRaisesRegex(ValueError, "at least one row"):
            pair_clustered_bootstrap(
                pd.DataFrame(columns=["ticker_a", "ticker_b"]),
                len,
            )
        with self.assertRaisesRegex(ValueError, "positive"):
            pair_clustered_bootstrap(self.ledger, len, n_boot=0)


class GapBucketOutcomeTests(unittest.TestCase):
    def test_bucket_boundaries_counts_metrics_and_intervals(self) -> None:
        ledger = pd.DataFrame(
            {
                "ticker_a": ["AAA", "AAA", "CCC", "EEE", "GGG"],
                "ticker_b": ["BBB", "BBB", "DDD", "FFF", "HHH"],
                "halo_gap": [0.0, 0.05, 0.1, 0.10001, 0.2],
                "exit_reason": [
                    "convergence",
                    "convergence",
                    "stop",
                    "stop",
                    "time",
                ],
                "net_return": [0.02, 0.04, -0.03, -0.05, 0.01],
            }
        )

        outcomes = gap_bucket_outcomes(
            ledger, [0.0, 0.1, 0.2, 0.3], n_boot=100, seed=11
        )

        self.assertEqual(outcomes["gap_bucket"].tolist(), [
            "[0, 0.1]",
            "(0.1, 0.2]",
            "(0.2, 0.3]",
        ])
        first = outcomes.iloc[0]
        self.assertEqual(first["trade_count"], 3)
        self.assertEqual(first["pair_count"], 2)
        self.assertAlmostEqual(first["convergence_rate"], 2 / 3)
        self.assertAlmostEqual(first["stop_rate"], 1 / 3)
        self.assertAlmostEqual(first["mean_net_return"], 0.01)
        second = outcomes.iloc[1]
        self.assertEqual(second["trade_count"], 2)
        self.assertAlmostEqual(second["stop_rate"], 0.5)
        empty = outcomes.iloc[2]
        self.assertEqual(empty["trade_count"], 0)
        self.assertTrue(np.isnan(empty["convergence_ci_lower"]))

        repeated = gap_bucket_outcomes(
            ledger, [0.0, 0.1, 0.2, 0.3], n_boot=100, seed=11
        )
        pd.testing.assert_frame_equal(outcomes, repeated)


class ConvergenceRegressionTests(unittest.TestCase):
    def _synthetic_inputs(self) -> tuple[pd.DataFrame, pd.DataFrame]:
        rng = np.random.default_rng(19)
        n_rows = 240
        pair_pattern = [
            ("AAA", "BBB"),
            ("AAA", "CCC"),
            ("CCC", "DDD"),
            ("AAA", "AAA"),
        ]
        pairs = [pair_pattern[index % len(pair_pattern)] for index in range(n_rows)]
        outcome_draw = rng.choice(
            ["convergence", "stop", "time"],
            size=n_rows,
            p=[0.45, 0.30, 0.25],
        )
        ledger = pd.DataFrame(
            {
                "ticker_a": [pair[0] for pair in pairs],
                "ticker_b": [pair[1] for pair in pairs],
                "halo_gap": rng.uniform(0.0, 0.5, n_rows),
                "cointegration_pvalue": rng.uniform(0.001, 0.05, n_rows),
                "correlation": rng.uniform(-0.95, 0.95, n_rows),
                "half_life": rng.uniform(2.0, 30.0, n_rows),
                "exit_reason": outcome_draw,
            }
        )
        universe = pd.DataFrame(
            {
                "yahoo_ticker": ["AAA", "BBB", "CCC", "DDD"],
                "country": ["US", "US", "GB", "DE"],
            }
        )
        return ledger, universe

    def test_country_join_raw_correlation_and_tidy_results(self) -> None:
        ledger, universe = self._synthetic_inputs()
        result = convergence_regression(ledger, universe)

        self.assertEqual(set(result.models), {"convergence", "stop"})
        self.assertTrue(
            all(model.cov_type == "cluster" for model in result.models.values())
        )
        self.assertEqual(
            result.analysis_data["same_country"].iloc[:4].tolist(),
            [1.0, 0.0, 0.0, 1.0],
        )
        self.assertAlmostEqual(
            result.analysis_data.loc[0, "correlation"],
            ledger.loc[0, "correlation"],
        )
        self.assertEqual(
            set(result.coefficients["outcome"]), {"convergence", "stop"}
        )
        self.assertEqual(
            set(result.coefficients["term"]),
            {
                "const",
                "halo_gap",
                "cointegration_pvalue",
                "correlation",
                "half_life",
                "same_country",
            },
        )
        self.assertEqual(result.coefficients["n_obs"].nunique(), 1)
        self.assertEqual(int(result.coefficients["n_obs"].iloc[0]), len(ledger))

    def test_rejects_degenerate_outcome(self) -> None:
        ledger, universe = self._synthetic_inputs()
        ledger["exit_reason"] = "convergence"
        with self.assertRaisesRegex(ValueError, "convergence outcome is degenerate"):
            convergence_regression(ledger, universe)


if __name__ == "__main__":
    unittest.main()
