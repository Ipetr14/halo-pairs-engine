#!/usr/bin/env python3
"""Generate rolling-OLS spread monitoring signals for formed pairs."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
import sys


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from src.pairs.spread import SignalConfig, run_signal_pipeline  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--prices", type=Path, default=REPO_ROOT / "data" / "derived" / "prices.parquet"
    )
    parser.add_argument(
        "--pairs",
        type=Path,
        default=REPO_ROOT / "data" / "derived" / "candidate_pairs.parquet",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=REPO_ROOT / "data" / "derived" / "pair_signals.parquet",
    )
    parser.add_argument(
        "--metadata",
        type=Path,
        default=REPO_ROOT / "data" / "derived" / "pair_signals_metadata.json",
    )
    parser.add_argument("--hedge-window", type=int, default=60)
    parser.add_argument("--zscore-window", type=int, default=60)
    parser.add_argument("--entry-zscore", type=float, default=2.0)
    parser.add_argument("--exit-zscore", type=float, default=0.5)
    parser.add_argument("--stop-zscore", type=float, default=3.5)
    parser.add_argument("--max-holding-days", type=int, default=60)
    parser.add_argument(
        "--include-formation-history",
        action="store_true",
        help="Exploratory only: calculate signals inside the formation window. Not valid for backtest results.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    config = SignalConfig(
        hedge_window=args.hedge_window,
        zscore_window=args.zscore_window,
        entry_zscore=args.entry_zscore,
        exit_zscore=args.exit_zscore,
        stop_zscore=args.stop_zscore,
        max_holding_days=args.max_holding_days,
    )
    summary = run_signal_pipeline(
        price_path=args.prices,
        pairs_path=args.pairs,
        output_path=args.output,
        metadata_path=args.metadata,
        config=config,
        include_formation_history=args.include_formation_history,
    )
    logging.info(
        "Generated %s signal rows for %s pairs (%s entries, %s exits).",
        summary["signal_rows"],
        summary["pairs_with_signal_history"],
        summary["entry_events"],
        summary["exit_events"],
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
