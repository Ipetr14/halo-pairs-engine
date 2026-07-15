"""Fast tests for the shared universe and price-data contracts."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

import numpy as np
import pandas as pd

from src.data.frames import (
    aligned_pair_prices,
    clean_long_prices,
    load_price_matrix,
    long_prices_to_matrix,
)
from src.data.prices import load_halo_universe, to_long_prices


class PriceFrameTests(unittest.TestCase):
    def test_long_prices_round_trip_to_matrix(self) -> None:
        dates = pd.date_range("2025-01-01", periods=3, freq="B")
        wide = pd.DataFrame(
            {"AAA": [10.0, 11.0, np.nan], "BBB": [20.0, 21.0, 22.0]},
            index=dates,
        )
        long = to_long_prices(wide)
        restored = long_prices_to_matrix(long)

        self.assertEqual(list(long.columns), ["date", "yahoo_ticker", "adjusted_close"])
        self.assertTrue(
            restored.loc[dates[:2], "AAA"].equals(wide.loc[dates[:2], "AAA"])
        )
        self.assertEqual(restored.loc[dates[-1], "BBB"], 22.0)

    def test_clean_prices_rejects_normalized_duplicates(self) -> None:
        prices = pd.DataFrame(
            {
                "date": ["2025-01-01", pd.Timestamp("2025-01-01")],
                "yahoo_ticker": ["AAA", "AAA"],
                "adjusted_close": [10.0, 11.0],
            }
        )
        with self.assertRaisesRegex(ValueError, "duplicate"):
            clean_long_prices(prices)

    def test_load_matrix_applies_as_of_and_lookback(self) -> None:
        dates = pd.date_range("2025-01-01", periods=6, freq="B")
        prices = to_long_prices(
            pd.DataFrame({"AAA": np.arange(6) + 10.0, "BBB": 20.0}, index=dates)
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "prices.parquet"
            prices.to_parquet(path, index=False)
            matrix = load_price_matrix(
                path,
                as_of=str(dates[-2].date()),
                lookback=3,
            )

        self.assertEqual(list(matrix.index), list(dates[2:5]))

    def test_aligned_pair_prices_applies_bounds_and_drops_gaps(self) -> None:
        dates = pd.date_range("2025-01-01", periods=4, freq="B")
        matrix = pd.DataFrame(
            {"AAA": [10.0, 11.0, 12.0, 13.0], "BBB": [20.0, np.nan, 22.0, 23.0]},
            index=dates,
        )
        aligned = aligned_pair_prices(
            matrix,
            "AAA",
            "BBB",
            start_exclusive=dates[0],
            end_exclusive=dates[-1] + pd.Timedelta(days=1),
        )
        self.assertEqual(list(aligned.index), [dates[2], dates[3]])
        self.assertEqual(list(aligned.columns), ["price_a", "price_b"])


class UniverseTests(unittest.TestCase):
    def test_universe_strips_tickers_and_drops_missing_scores(self) -> None:
        universe = pd.DataFrame(
            {
                "yahoo_ticker": [" AAA ", "BBB"],
                "halo_score": [0.4, np.nan],
            }
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "universe.csv"
            universe.to_csv(path, index=False)
            loaded = load_halo_universe(path)
        self.assertEqual(loaded["yahoo_ticker"].tolist(), ["AAA"])

    def test_universe_rejects_duplicate_tickers(self) -> None:
        universe = pd.DataFrame(
            {"yahoo_ticker": ["AAA", "AAA"], "halo_score": [0.4, 0.5]}
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "universe.csv"
            universe.to_csv(path, index=False)
            with self.assertRaisesRegex(ValueError, "duplicate"):
                load_halo_universe(path)


if __name__ == "__main__":
    unittest.main()
