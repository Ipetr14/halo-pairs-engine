"""Fast tests for candidate-pair formation."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from src.pairs.formation import form_candidate_pairs, load_halo_scores


class FormationTests(unittest.TestCase):
    def _three_ticker_prices(self) -> pd.DataFrame:
        dates = pd.date_range("2025-01-01", periods=30, freq="B")
        base = np.linspace(100.0, 130.0, len(dates))
        return pd.DataFrame(
            {"AAA": base, "BBB": base * 2, "CCC": base * 3},
            index=dates,
        )

    def _form_with_scores(
        self,
        scores: pd.Series,
        **kwargs: float,
    ) -> tuple[pd.DataFrame, dict[str, int]]:
        coint_result = (-4.0, 0.01, np.array([-3.9, -3.3, -3.0]))
        with patch("src.pairs.formation.coint", return_value=coint_result):
            with patch("src.pairs.formation.estimate_half_life", return_value=5.0):
                return form_candidate_pairs(
                    self._three_ticker_prices(),
                    correlation_threshold=0.5,
                    minimum_price_observations=20,
                    halo_scores=scores,
                    **kwargs,
                )

    def test_load_halo_scores_returns_validated_series(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scores.csv"
            pd.DataFrame(
                {
                    "yahoo_ticker": [" AAA ", "BBB"],
                    "halo_score": ["0.25", 0.8],
                }
            ).to_csv(path, index=False)
            scores = load_halo_scores(path)

        self.assertEqual(scores.index.tolist(), ["AAA", "BBB"])
        self.assertEqual(scores.name, "halo_score")
        self.assertTrue(np.allclose(scores.to_numpy(), [0.25, 0.8]))

    def test_load_halo_scores_preserves_missing_scores(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scores.csv"
            pd.DataFrame(
                {
                    "yahoo_ticker": ["AAA", "BBB"],
                    "halo_score": [0.25, np.nan],
                }
            ).to_csv(path, index=False)
            scores = load_halo_scores(path)

        self.assertAlmostEqual(scores["AAA"], 0.25)
        self.assertTrue(np.isnan(scores["BBB"]))

    def test_load_halo_scores_rejects_invalid_inputs(self) -> None:
        invalid_frames = [
            pd.DataFrame({"yahoo_ticker": ["AAA"]}),
            pd.DataFrame({"yahoo_ticker": [" "], "halo_score": [0.5]}),
            pd.DataFrame(
                {"yahoo_ticker": ["AAA", "AAA"], "halo_score": [0.5, 0.6]}
            ),
            pd.DataFrame({"yahoo_ticker": ["AAA"], "halo_score": ["not-a-number"]}),
            pd.DataFrame({"yahoo_ticker": ["AAA"], "halo_score": [1.1]}),
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scores.csv"
            for frame in invalid_frames:
                with self.subTest(columns=frame.columns.tolist(), values=frame.values.tolist()):
                    frame.to_csv(path, index=False)
                    with self.assertRaises(ValueError):
                        load_halo_scores(path)

    def test_halo_scores_annotate_candidates_without_filtering(self) -> None:
        scores = pd.Series({"AAA": 0.1, "BBB": 0.3})
        pairs, counts = self._form_with_scores(scores)

        self.assertEqual(len(pairs), 3)
        annotated = pairs.loc[
            (pairs["ticker_a"] == "AAA") & (pairs["ticker_b"] == "BBB")
        ].iloc[0]
        self.assertAlmostEqual(annotated["halo_score_a"], 0.1)
        self.assertAlmostEqual(annotated["halo_score_b"], 0.3)
        self.assertAlmostEqual(annotated["halo_gap"], 0.2)
        self.assertEqual(pairs["halo_gap"].isna().sum(), 2)
        self.assertEqual(counts["halo_gap_exclusions"], 0)

    def test_maximum_halo_gap_filters_after_statistical_formation(self) -> None:
        scores = pd.Series({"AAA": 0.1, "BBB": 0.2, "CCC": 0.9})
        pairs, counts = self._form_with_scores(scores, max_halo_gap=0.15)

        self.assertEqual(pairs[["ticker_a", "ticker_b"]].values.tolist(), [["AAA", "BBB"]])
        self.assertEqual(counts["cointegration_tests"], 3)
        self.assertEqual(counts["halo_gap_exclusions"], 2)

    def test_minimum_halo_gap_filters_and_excludes_missing_scores(self) -> None:
        scores = pd.Series({"AAA": 0.1, "BBB": 0.9})
        pairs, counts = self._form_with_scores(scores, min_halo_gap=0.75)

        self.assertEqual(pairs[["ticker_a", "ticker_b"]].values.tolist(), [["AAA", "BBB"]])
        self.assertEqual(counts["cointegration_tests"], 3)
        self.assertEqual(counts["halo_gap_exclusions"], 2)

    def test_halo_gap_bounds_are_mutually_exclusive_and_bounded(self) -> None:
        prices = self._three_ticker_prices()
        for kwargs in (
            {"max_halo_gap": -0.1},
            {"max_halo_gap": 1.1},
            {"min_halo_gap": -0.1},
            {"min_halo_gap": 1.1},
            {"max_halo_gap": 0.2, "min_halo_gap": 0.1},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    form_candidate_pairs(prices, **kwargs)

    def test_prefiltered_pair_records_full_formation_contract(self) -> None:
        dates = pd.date_range("2025-01-01", periods=30, freq="B")
        base = np.linspace(4.0, 4.5, len(dates))
        prices = pd.DataFrame(
            {"AAA": np.exp(0.2 + 1.1 * base), "BBB": np.exp(base)},
            index=dates,
        )

        coint_result = (-4.0, 0.01, np.array([-3.9, -3.3, -3.0]))
        with patch("src.pairs.formation.coint", return_value=coint_result):
            with patch("src.pairs.formation.estimate_half_life", return_value=5.0):
                pairs, counts = form_candidate_pairs(
                    prices,
                    correlation_threshold=0.5,
                    minimum_price_observations=20,
                )

        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs.loc[0, "price_observations"], 30)
        self.assertEqual(pairs.loc[0, "return_observations"], 29)
        self.assertAlmostEqual(pairs.loc[0, "hedge_ratio"], 1.1)
        self.assertEqual(pairs.loc[0, "half_life"], 5.0)
        self.assertEqual(counts["correlation_candidates"], 1)
        self.assertEqual(counts["cointegration_tests"], 1)
        self.assertEqual(counts["halo_gap_exclusions"], 0)

    def test_invalid_half_life_excludes_pair(self) -> None:
        dates = pd.date_range("2025-01-01", periods=30, freq="B")
        prices = pd.DataFrame(
            {"AAA": np.arange(30) + 100.0, "BBB": np.arange(30) + 200.0},
            index=dates,
        )
        coint_result = (-4.0, 0.01, np.array([-3.9, -3.3, -3.0]))
        with patch("src.pairs.formation.coint", return_value=coint_result):
            with patch("src.pairs.formation.estimate_half_life", return_value=np.nan):
                pairs, counts = form_candidate_pairs(
                    prices,
                    correlation_threshold=0.5,
                    minimum_price_observations=20,
                )

        self.assertTrue(pairs.empty)
        self.assertEqual(counts["invalid_half_life_estimates"], 1)


if __name__ == "__main__":
    unittest.main()
