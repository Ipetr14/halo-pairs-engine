#!/usr/bin/env python3
"""Run the walk-forward baseline pairs backtest with no HALO constraint."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
import sys


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from src.pairs.backtest import BacktestConfig, run_backtest  # noqa: E402
from src.pairs.spread import SignalConfig  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--prices", type=Path, default=REPO_ROOT / "data" / "derived" / "prices.parquet"
    )
    parser.add_argument("--start", default="2025-01-01")
    parser.add_argument("--end", default="2026-07-10")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=REPO_ROOT / "data" / "derived" / "baseline_backtest",
    )
    parser.add_argument("--max-concurrent-pairs", type=int, default=20)
    parser.add_argument("--gross-leverage", type=float, default=1.0)
    parser.add_argument("--transaction-cost-bps", type=float, default=10.0)
    parser.add_argument("--formation-lookback", type=int, default=252)
    parser.add_argument("--correlation-threshold", type=float, default=0.60)
    parser.add_argument("--cointegration-pvalue-threshold", type=float, default=0.05)
    parser.add_argument("--minimum-price-observations", type=int, default=220)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    config = BacktestConfig(
        formation_lookback=args.formation_lookback,
        correlation_threshold=args.correlation_threshold,
        cointegration_pvalue_threshold=args.cointegration_pvalue_threshold,
        minimum_price_observations=args.minimum_price_observations,
        max_concurrent_pairs=args.max_concurrent_pairs,
        gross_leverage=args.gross_leverage,
        transaction_cost_per_leg=args.transaction_cost_bps / 10_000,
        signals=SignalConfig(),
    )
    summary = run_backtest(args.prices, args.output_dir, args.start, args.end, config)
    logging.info(
        "Completed %s trades; total return %.2f%%; max drawdown %.2f%%.",
        summary["trade_count"],
        summary["total_return"] * 100,
        summary["max_drawdown"] * 100,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
