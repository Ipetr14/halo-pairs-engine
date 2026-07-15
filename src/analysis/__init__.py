"""Analysis helpers for derived backtest outputs."""

from src.analysis.halo import (
    BootstrapResult,
    ConvergenceRegressionResult,
    convergence_regression,
    gap_bucket_outcomes,
    pair_clustered_bootstrap,
)

__all__ = [
    "BootstrapResult",
    "ConvergenceRegressionResult",
    "convergence_regression",
    "gap_bucket_outcomes",
    "pair_clustered_bootstrap",
]
