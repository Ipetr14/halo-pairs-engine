#!/usr/bin/env python3
"""Fetch five years of daily adjusted-close data for the HALO universe."""

from __future__ import annotations

import argparse
from datetime import date, timedelta
import logging
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from src.data.prices import run_price_pipeline  # noqa: E402


def parse_args() -> argparse.Namespace:
    today = date.today()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--universe",
        type=Path,
        default=REPO_ROOT / "HALO estimation" / "stoxx600_halo_ratios.csv",
        help="HALO-score CSV containing yahoo_ticker and halo_score.",
    )
    parser.add_argument(
        "--start",
        default=str(today - timedelta(days=365 * 6)),
        help="Inclusive YYYY-MM-DD.",
    )
    parser.add_argument(
        "--end", default=str(today + timedelta(days=1)), help="Exclusive YYYY-MM-DD."
    )
    parser.add_argument(
        "--output", type=Path, default=REPO_ROOT / "data" / "derived" / "prices.parquet"
    )
    parser.add_argument(
        "--metadata",
        type=Path,
        default=REPO_ROOT / "data" / "derived" / "prices_metadata.json",
    )
    parser.add_argument("--batch-size", type=int, default=100)
    parser.add_argument("--pause-seconds", type=float, default=0.25)
    parser.add_argument("--min-usable-tickers", type=int, default=550)
    parser.add_argument("--min-observations", type=int, default=252)
    parser.add_argument("--no-retry-missing", action="store_true")
    parser.add_argument(
        "--allow-below-minimum",
        action="store_true",
        help="Write outputs but return success even if fewer than --min-usable-tickers are usable.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    summary = run_price_pipeline(
        universe_path=args.universe,
        output_path=args.output,
        metadata_path=args.metadata,
        start=args.start,
        end=args.end,
        min_usable_tickers=args.min_usable_tickers,
        min_observations=args.min_observations,
        batch_size=args.batch_size,
        pause_seconds=args.pause_seconds,
        retry_missing=not args.no_retry_missing,
    )
    logging.info(
        "Wrote %s rows; %s/%s tickers have at least %s observations.",
        summary.rows_written,
        summary.usable_tickers,
        summary.requested_tickers,
        summary.min_observations,
    )
    if (
        summary.usable_tickers < summary.minimum_required_tickers
        and not args.allow_below_minimum
    ):
        logging.error(
            "M1 gate failed: %s usable tickers, expected at least %s. See %s.",
            summary.usable_tickers,
            summary.minimum_required_tickers,
            args.metadata,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
