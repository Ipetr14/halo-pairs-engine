#!/usr/bin/env python3
"""Run the baseline and HALO-constrained walk-forward backtest books."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import logging
from pathlib import Path
import shutil
import sys
from typing import Any, Sequence


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

DEFAULT_PRICES_PATH = REPO_ROOT / "data" / "derived" / "prices.parquet"
DEFAULT_HALO_RATIOS_PATH = (
    REPO_ROOT / "HALO estimation" / "stoxx600_halo_ratios.csv"
)
DEFAULT_OUTPUT_ROOT = REPO_ROOT / "data" / "derived" / "halo_books"


@dataclass(frozen=True)
class BacktestTask:
    """One deterministic book/period/threshold run."""

    name: str
    book: str
    period: str
    start: str
    end: str
    output_parts: tuple[str, ...]
    max_halo_gap: float | None = None
    min_halo_gap: float | None = None

    def output_dir(self, output_root: Path) -> Path:
        return output_root.joinpath(*self.output_parts)


MAIN_START = "2021-01-01"
REPRICING_START = "2025-01-01"
PERIOD_END = "2026-07-10"

PRIMARY_TASKS = (
    BacktestTask(
        "baseline_main",
        "baseline",
        "main",
        MAIN_START,
        PERIOD_END,
        ("baseline_main",),
    ),
    BacktestTask(
        "similar_halo_main",
        "similar_halo",
        "main",
        MAIN_START,
        PERIOD_END,
        ("similar_halo_main",),
        max_halo_gap=0.10,
    ),
    BacktestTask(
        "different_halo_main",
        "different_halo",
        "main",
        MAIN_START,
        PERIOD_END,
        ("different_halo_main",),
        min_halo_gap=0.30,
    ),
    BacktestTask(
        "baseline_repricing",
        "baseline",
        "repricing",
        REPRICING_START,
        PERIOD_END,
        ("baseline_repricing",),
    ),
    BacktestTask(
        "similar_halo_repricing",
        "similar_halo",
        "repricing",
        REPRICING_START,
        PERIOD_END,
        ("similar_halo_repricing",),
        max_halo_gap=0.10,
    ),
    BacktestTask(
        "different_halo_repricing",
        "different_halo",
        "repricing",
        REPRICING_START,
        PERIOD_END,
        ("different_halo_repricing",),
        min_halo_gap=0.30,
    ),
)

SENSITIVITY_TASKS = tuple(
    BacktestTask(
        name=f"sensitivity_gap_{label}",
        book="similar_halo",
        period="main",
        start=MAIN_START,
        end=PERIOD_END,
        output_parts=("sensitivity", f"gap_{label}"),
        max_halo_gap=gap,
    )
    for label, gap in (
        ("0.05", 0.05),
        ("0.15", 0.15),
        ("0.20", 0.20),
        ("0.30", 0.30),
    )
)

TASKS = PRIMARY_TASKS + SENSITIVITY_TASKS
TASK_BY_NAME = {task.name: task for task in TASKS}
PRIMARY_SENSITIVITY_REFERENCE = "similar_halo_main"
TASK_ALIASES = {"sensitivity_gap_0.10": PRIMARY_SENSITIVITY_REFERENCE}
ALLOWED_SELECTORS = tuple(TASK_BY_NAME) + tuple(TASK_ALIASES)


def _task_listing() -> str:
    lines = []
    for task in TASKS:
        constraint = "unconstrained"
        if task.max_halo_gap is not None:
            constraint = f"max HALO gap {task.max_halo_gap:.2f}"
        elif task.min_halo_gap is not None:
            constraint = f"min HALO gap {task.min_halo_gap:.2f}"
        output = "/".join(task.output_parts)
        lines.append(
            f"  {task.name:<27} {task.start}..{task.end}; "
            f"{constraint}; output {output}"
        )
    lines.append(
        "  sensitivity_gap_0.10        maps to similar_halo_main "
        "(the primary 0.10 run; no duplicate task)"
    )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=f"Available tasks:\n{_task_listing()}",
    )
    parser.add_argument("--prices", type=Path, default=DEFAULT_PRICES_PATH)
    parser.add_argument(
        "--halo-ratios",
        type=Path,
        default=DEFAULT_HALO_RATIOS_PATH,
        help="HALO score/ratio CSV used by constrained books.",
    )
    parser.add_argument(
        "--output-root",
        type=Path,
        default=DEFAULT_OUTPUT_ROOT,
        help="Root for the fixed per-task output directories.",
    )
    parser.add_argument(
        "--only",
        nargs="+",
        choices=ALLOWED_SELECTORS,
        metavar="TASK",
        help=(
            "Run only the named tasks. Multiple names may be supplied; execution "
            "always follows the canonical order shown below. The 0.10 sensitivity "
            "selector aliases the primary similar-HALO main task."
        ),
    )
    parser.add_argument(
        "--list-tasks",
        action="store_true",
        help="Print task definitions and exit without importing backtest code.",
    )
    parser.add_argument("--max-concurrent-pairs", type=int, default=20)
    parser.add_argument("--gross-leverage", type=float, default=1.0)
    parser.add_argument("--transaction-cost-bps", type=float, default=10.0)
    parser.add_argument("--formation-lookback", type=int, default=252)
    parser.add_argument("--correlation-threshold", type=float, default=0.60)
    parser.add_argument("--cointegration-pvalue-threshold", type=float, default=0.05)
    parser.add_argument("--minimum-price-observations", type=int, default=220)
    return parser


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    return build_parser().parse_args(argv)


def selected_tasks(only: Sequence[str] | None) -> tuple[BacktestTask, ...]:
    """Select tasks in canonical order, independent of selector order."""
    if not only:
        return TASKS
    selected_names = {TASK_ALIASES.get(name, name) for name in only}
    return tuple(task for task in TASKS if task.name in selected_names)


def _load_backtest_interface() -> tuple[Any, Any, Any]:
    """Import the evolving core interface only when an actual run starts."""
    from src.pairs.backtest import BacktestConfig, run_backtest
    from src.pairs.spread import SignalConfig

    return BacktestConfig, run_backtest, SignalConfig


def _build_config(
    args: argparse.Namespace,
    task: BacktestTask,
    backtest_config_type: Any,
    signal_config_type: Any,
) -> Any:
    return backtest_config_type(
        formation_lookback=args.formation_lookback,
        correlation_threshold=args.correlation_threshold,
        cointegration_pvalue_threshold=args.cointegration_pvalue_threshold,
        minimum_price_observations=args.minimum_price_observations,
        max_concurrent_pairs=args.max_concurrent_pairs,
        gross_leverage=args.gross_leverage,
        transaction_cost_per_leg=args.transaction_cost_bps / 10_000,
        signals=signal_config_type(),
        # The unconstrained baseline still needs score annotations for the
        # preregistered trade-level HALO-gap analysis.
        halo_scores_path=args.halo_ratios,
        max_halo_gap=task.max_halo_gap,
        min_halo_gap=task.min_halo_gap,
    )


def _validate_inputs(args: argparse.Namespace, tasks: Sequence[BacktestTask]) -> bool:
    if not args.prices.is_file():
        logging.error("Price input does not exist or is not a file: %s", args.prices)
        return False
    if tasks and not args.halo_ratios.is_file():
        logging.error(
            "HALO ratio input does not exist or is not a file: %s", args.halo_ratios
        )
        return False
    return True


def _run(args: argparse.Namespace) -> int:
    tasks = selected_tasks(args.only)
    if not _validate_inputs(args, tasks):
        return 2
    args.output_root.mkdir(parents=True, exist_ok=True)
    universe_snapshot = args.output_root / "halo_universe.csv"
    if args.halo_ratios.resolve() != universe_snapshot.resolve():
        shutil.copy2(args.halo_ratios, universe_snapshot)

    try:
        backtest_config_type, run_backtest, signal_config_type = (
            _load_backtest_interface()
        )
    except Exception:
        logging.exception("Could not load the backtest interface.")
        return 1

    logging.info(
        "Running %d task(s) in canonical order: %s",
        len(tasks),
        ", ".join(task.name for task in tasks),
    )
    logging.info(
        "Sensitivity gap 0.10 is represented by %s.", PRIMARY_SENSITIVITY_REFERENCE
    )

    for position, task in enumerate(tasks, start=1):
        output_dir = task.output_dir(args.output_root)
        logging.info(
            "[%d/%d] Starting %s (%s, %s..%s) -> %s",
            position,
            len(tasks),
            task.name,
            task.book,
            task.start,
            task.end,
            output_dir,
        )
        try:
            config = _build_config(
                args, task, backtest_config_type, signal_config_type
            )
            summary = run_backtest(
                args.prices,
                output_dir,
                task.start,
                task.end,
                config,
                book=task.book,
            )
        except KeyboardInterrupt:
            logging.error("Interrupted while running %s.", task.name)
            return 130
        except Exception:
            logging.exception("Task %s failed.", task.name)
            return 1

        logging.info(
            "[%d/%d] Completed %s: %s trades; total return %.2f%%; "
            "max drawdown %.2f%%.",
            position,
            len(tasks),
            task.name,
            summary["trade_count"],
            summary["total_return"] * 100,
            summary["max_drawdown"] * 100,
        )

    logging.info("Completed all %d selected task(s).", len(tasks))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    if args.list_tasks:
        print(_task_listing())
        return 0
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    return _run(args)


if __name__ == "__main__":
    raise SystemExit(main())
