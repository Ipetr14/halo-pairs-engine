"""Fast tests for candidate-pair formation."""

from __future__ import annotations

import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from src.pairs.formation import form_candidate_pairs


class FormationTests(unittest.TestCase):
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
