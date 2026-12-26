"""Offline identification and replay for one prespecified split-plot protocol."""

from collections.abc import Hashable
from hashlib import sha256
from importlib.metadata import version
from math import isclose, isfinite
from statistics import fmean

import networkx as nx
import numpy as np
import pandas as pd
from amarth import DowhyEstimator
from amarth.experiment import Edge, Hypothesis, Method
from amarth.trials.plots import Pair, pairs
from amarth.trials.proposal import Proposal, block_means
from scipy.stats import permutation_test, ttest_1samp

_SOURCE = "https://raw.githubusercontent.com/kwstat/agridat/b29a5fa74ae44b96bca7388e4652084251728eda/data/yates.oats.txt"
_DIGEST = "b8947828cd4afcb99bd00baac290142f399fb8f13c9494953f042af813bfca83"
_GRAPH = Hypothesis(
    name="split_plot",
    edges=(
        Edge(source="pair", target="arm"),
        Edge(source="pair", target="grain"),
        Edge(source="arm", target="grain"),
    ),
    assumptions=(
        "consistency",
        "no_interference",
        "uniform_independent_within_plot_randomization",
        "complete_recording",
    ),
)
_METHOD = Method(
    name="amarth.paired_grain",
    version="1",
    capabilities=("conditional_average_effect", "sharp_null_test"),
    assumptions=_GRAPH.assumptions
    + ("iid_normal_block_means_for_sensitivity_only",),
    requirements=(
        "18 complete main plots in 6 blocks",
        "0 and 0.6 cwt/acre within each main plot",
    ),
    identification="DoWhy 0.14 backdoor given categorical pair",
    estimation="DoWhy 0.14 backdoor.linear_regression, arm 1 vs 0",
    evaluation=(
        "SciPy 1.18.1 paired two-sided randomization at 0.05",
        "95% t sensitivity interval with 5 df",
        "omit each block",
    ),
    minimum_samples=36,
)


def _effect(sample: tuple[Pair, ...]) -> float:
    """Check the actual adjustment returned by DoWhy before using its point estimate."""
    graph: nx.DiGraph[Hashable] = nx.DiGraph(
        [(edge.source, edge.target) for edge in _GRAPH.edges]
    )
    frame = pd.DataFrame(
        {
            "pair": pd.Categorical(
                [pair.label for pair in sample for _ in range(2)]
            ),
            "arm": [0, 1] * len(sample),
            "grain": [
                weight
                for pair in sample
                for weight in (pair.control, pair.treated)
            ],
        }
    )
    result = DowhyEstimator(refutation_simulations=0).estimate_effect(
        frame, graph, "arm", "grain"
    )
    if result is None or result.adjustment != ("pair",):
        raise ValueError("Unverified backdoor adjustment")
    return result.ate


def _evaluate(data: bytes, *, reference: bool) -> Proposal:
    if version("dowhy") != "0.14" or version("scipy") != "1.18.1":
        raise ValueError("Unreviewed provider version")
    sample = pairs(data)
    estimate = _effect(sample)
    diff = tuple(item.treated - item.control for item in sample)
    if not isclose(estimate, fmean(diff), abs_tol=1e-9, rel_tol=0):
        raise ValueError("Estimator disagrees with the paired design")
    # Condition on the locations of the intermediate doses. Under the sharp
    # null only the two remaining labels in each whole plot can exchange.
    test = permutation_test(
        (np.asarray(diff, dtype=np.float64),),
        np.mean,
        permutation_type="samples",
        alternative="two-sided",
        vectorized=True,
        n_resamples=2**18,
        batch=1024,
    )
    if (
        test.null_distribution.shape != (2**18,)
        or not np.isfinite(test.null_distribution).all()
    ):
        raise ValueError("Incomplete paired reference distribution")
    means = list(block_means(diff))
    interval = None
    if min(means) != max(means):
        bounds = ttest_1samp(means, popmean=0.0).confidence_interval(
            confidence_level=0.95
        )
        interval = float(bounds.low), float(bounds.high)
        if not all(isfinite(x) for x in interval) or interval[0] >= interval[1]:
            raise ValueError("Invalid block sensitivity interval")
    return Proposal(
        question="What was the mean change in grain weight (lb per 1/80 acre) assigning 0.6 rather than 0 cwt/acre?",
        population=("Rothamsted 1931" if reference else "Synthetic control")
        + ", 36 subplots conditional on intermediate allocations",
        graph=_GRAPH,
        rival="No change on any of the selected subplots",
        source=_SOURCE if reference else "synthetic",
        sha256=sha256(data).hexdigest(),
        protocol="PAIRED_TRIAL.md@f3b3b8b0689a72ab264c7bea9b6d12f828c62e2a",
        method=_METHOD,
        adjustment=("pair",),
        estimate=estimate,
        pair_order=tuple(item.label for item in sample),
        differences=diff,
        permutations=262144,
        p_value=float(test.pvalue),
        interval=interval,
        challenges=(
            "Verify original allocation and spillover records",
            "Repeat in a new season with separated plots",
        ),
    )


def study(data: bytes) -> Proposal:
    """Evaluate synthetic controls without granting them empirical provenance."""
    return _evaluate(data, reference=False)


def reproduce(data: bytes) -> Proposal:
    """Run only the pinned public study. A changed input needs a new review."""
    if len(data) > 16384 or sha256(data).hexdigest() != _DIGEST:
        raise ValueError("Unrecognized study revision")
    return _evaluate(data, reference=True)


def verify(data: bytes, archive: bytes) -> Proposal:
    """Return fresh evidence only after exact replay of the pinned public run.

    Fail closed on serialization or floating-point drift. This is a local
    reproducibility check. It cannot certify randomization or prove authorship.
    """
    current = reproduce(data)
    if archive != current.archive():
        raise ValueError("Study archive disagrees with replay")
    return current
