#!/usr/bin/env python3
"""Create a candidate-pair snapshot from daily adjusted-close prices."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
import sys


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from src.pairs.formation import run_formation_pipeline  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--prices", type=Path, default=REPO_ROOT / "data" / "derived" / "prices.parquet"
    )
    parser.add_argument(
        "--as-of",
        help="Formation end date (inclusive, YYYY-MM-DD). Defaults to latest price date.",
    )
    parser.add_argument("--lookback", type=int, default=252)
    parser.add_argument("--correlation-threshold", type=float, default=0.60)
    parser.add_argument("--cointegration-pvalue-threshold", type=float, default=0.05)
    parser.add_argument("--minimum-price-observations", type=int, default=220)
    parser.add_argument(
        "--output",
        type=Path,
        default=REPO_ROOT / "data" / "derived" / "candidate_pairs.parquet",
    )
    parser.add_argument(
        "--metadata",
        type=Path,
        default=REPO_ROOT / "data" / "derived" / "candidate_pairs_metadata.json",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    summary = run_formation_pipeline(
        price_path=args.prices,
        output_path=args.output,
        metadata_path=args.metadata,
        as_of=args.as_of,
        lookback=args.lookback,
        correlation_threshold=args.correlation_threshold,
        cointegration_pvalue_threshold=args.cointegration_pvalue_threshold,
        minimum_price_observations=args.minimum_price_observations,
    )
    logging.info(
        "Accepted %s pairs after %s correlation candidates and %s cointegration tests.",
        summary.accepted_pairs,
        summary.correlation_candidates,
        summary.cointegration_tests,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
