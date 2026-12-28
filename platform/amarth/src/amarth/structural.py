"""Scientific adapters for explicit DAGs with additive noise or effect modification."""

from __future__ import annotations

from collections.abc import Hashable
from dataclasses import dataclass
from math import isfinite

import networkx as nx
import numpy as np

from amarth.estimation.dowhy import DowhyEstimator
from amarth.estimation.heterogeneous import EmbeddingConfounderEstimator
from amarth.experiment import Method, Record, Scope
from amarth.simulation import WhatIfSimulator

type _Matrix = np.ndarray[tuple[int, ...], np.dtype[np.float64]]
type _Dag = nx.DiGraph[Hashable]


def _graph(scope: Scope) -> _Dag | str:
    """Require a complete adjustment model. Discovery never supplies missing assumptions."""
    plan = scope.plan
    graph = scope.graph
    if graph is None:
        return "no_graph"
    dag: _Dag = nx.DiGraph()
    dag.add_edges_from((edge.source, edge.target) for edge in graph.edges)
    for hidden in graph.latent:
        # A private exogenous disturbance can be absorbed into the noise of
        # its sole observed child. A shared disturbance cannot.
        if dag.in_degree(hidden) or dag.out_degree(hidden) != 1:
            return "latent_backdoor_not_excluded"
    dag.remove_nodes_from(graph.latent)
    x, y = plan.treatment, plan.outcome
    if x not in dag or y not in dag or not nx.has_path(dag, x, y):
        return "no_directed_path"
    series = scope.frame[x]
    if (
        min(plan.control, plan.intervention) < series.min()
        or max(plan.control, plan.intervention) > series.max()
    ):
        return "outside_observed_support"
    if scope.frame.nunique().min() < 2:
        return "constant_variable"
    if plan.block_size > 1:
        if len(scope.frame) < 4 * plan.block_size:
            return "insufficient_independent_blocks"
        if not (scope.frame.index.to_series().diff().dropna() == 1).all():
            return "irregular_temporal_support"
    parents = [str(node) for node in dag.predecessors(x)]
    if parents:
        design = scope.frame.loc[:, [*parents, x]].to_numpy(dtype=np.float64)
        if np.linalg.matrix_rank(design - design.mean(axis=0)) <= len(parents):
            return "no_treatment_overlap"
    return dag


@dataclass(frozen=True, slots=True)
class _Fit:
    edges: dict[tuple[str, str], float]
    impact: dict[str, float]
    residuals: dict[str, float]

    def propagate(
        self, x: str, y: str, delta: float
    ) -> tuple[float, float, float]:
        """Partition the contrast into the direct path and all mediated paths."""
        total = self.impact[x] * delta
        direct = self.edges.get((x, y), 0.0) * delta
        return total, direct, total - direct


def _fit(
    data: _Matrix, names: tuple[str, ...], dag: _Dag, outcome: str
) -> _Fit | None:
    centered = data - data.mean(axis=0)
    edges: dict[tuple[str, str], float] = {}
    residuals: dict[str, float] = {}
    indices = {name: i for i, name in enumerate(names)}
    for index, name in enumerate(names):
        parents = [str(node) for node in dag.predecessors(name)]
        response = centered[:, index]
        if not parents:
            residuals[name] = float(response.flat[-1])
            continue
        design = centered[:, [indices[p] for p in parents]]
        coefficients, _, rank, _ = np.linalg.lstsq(
            design, response, rcond=1e-10
        )
        if rank < len(parents):
            return None
        for parent, coefficient in zip(parents, coefficients.flat, strict=True):
            edges[parent, name] = float(coefficient)
        residuals[name] = float((response - design @ coefficients).flat[-1])
    impact: dict[str, float] = {}
    for node in reversed(names):
        impact[node] = (1.0 if node == outcome else 0.0) + sum(
            edges[node, str(child)] * impact[str(child)]
            for child in dag.successors(node)
        )
    return _Fit(edges, impact, residuals)


def _resample(
    scope: Scope, names: tuple[str, ...], dag: _Dag, data: _Matrix
) -> _Matrix | None:
    """Refit every equation jointly, keeping each factual row intact."""
    plan = scope.plan
    rng = np.random.default_rng(plan.seed)
    draws: list[tuple[float, ...]] = []
    x, y = plan.treatment, plan.outcome
    previous_x = float(data.flat[names.index(x) - len(names)])
    previous_y = float(data.flat[names.index(y) - len(names)])
    for _ in range(plan.resamples):
        length = plan.block_size
        starts = rng.integers(
            0, len(data) - length + 1, size=(len(data) + length - 1) // length
        )
        indices = (starts[:, None] + np.arange(length)).ravel()[: len(data)]
        sample = data[indices]
        fit = _fit(sample, names, dag, y)
        if fit is None:
            continue
        effects = fit.propagate(x, y, plan.intervention - plan.control)
        change = fit.impact[x]
        intervention = float(
            sample[:, names.index(y)].mean()
            + change * (plan.intervention - sample[:, names.index(x)].mean())
        )
        counterfactual = previous_y + change * (plan.intervention - previous_x)
        draws.append((*effects, intervention, counterfactual))
    if len(draws) < 0.9 * plan.resamples:
        return None
    return np.quantile(
        np.asarray(draws, dtype=np.float64), [0.025, 0.975], axis=0
    )


def _placebo(
    scope: Scope,
    names: tuple[str, ...],
    dag: _Dag,
    data: _Matrix,
    method: Method,
) -> Record:
    """Break the conditional treatment alignment and measure the negative control."""
    plan = scope.plan
    x, y = plan.treatment, plan.outcome
    joint = data[:, [names.index(x), names.index(y)]]
    centered = joint - joint.mean(axis=0)
    parents = [names.index(str(p)) for p in dag.predecessors(x)]
    if parents:
        controls = data[:, parents]
        controls = controls - controls.mean(axis=0)
        centered = (
            centered
            - controls @ np.linalg.lstsq(controls, centered, rcond=1e-10)[0]
        )
    treatment = centered[:, 0]
    response = centered[:, 1]
    normalizer = (plan.intervention - plan.control) / float(
        treatment @ treatment
    )
    rng = np.random.default_rng(plan.seed)
    null: list[float] = []
    for _ in range(plan.resamples):
        shifted = (
            rng.permutation(treatment)
            if plan.block_size == 1
            else np.roll(treatment, int(rng.integers(1, len(data))))
        )
        null.append(float(shifted @ response) * normalizer)
    interval = np.quantile(null, [0.025, 0.975])
    return scope.record(
        method,
        "placebo",
        "evaluated",
        "permuted_residuals" if plan.block_size == 1 else "circular_shift",
        value=float(np.mean(null)),
        interval=(float(interval.flat[0]), float(interval.flat[1])),
    )


def _verified_adjustment(
    dag: _Dag, treatment: str, outcome: str, selected: tuple[str, ...] | None
) -> tuple[str, ...] | None:
    """Check DoWhy's selected set against the assumed observed DAG.

    An explicit empty set can close every backdoor path. Missing evidence
    cannot. Descendants must be checked before cutting the causal paths.
    """
    if selected is None or len(set(selected)) != len(selected):
        return None
    for node in selected:
        if node not in dag or node in (treatment, outcome):
            return None
        if nx.has_path(dag, treatment, node):
            return None

    backdoor = dag.copy()
    backdoor.remove_edges_from(dag.out_edges(treatment))
    if not nx.is_d_separator(backdoor, {treatment}, {outcome}, set(selected)):
        return None
    return tuple(sorted(selected))


class AdditiveModel:
    """Estimate linear structural effects with joint uncertainty and replay factual noise."""

    contract = Method(
        name="amarth.additive",
        version="2",
        capabilities=(
            "total",
            "direct",
            "indirect",
            "intervention",
            "counterfactual",
            "attribution",
            "mechanism",
            "sensitivity",
            "robustness",
            "placebo",
        ),
        assumptions=(
            "causal_sufficiency",
            "linear_additive",
            "independent_errors",
        ),
        requirements=(
            "acyclic",
            "full_rank",
            "support",
            "independent_sampling_units_or_stationary_blocks",
        ),
        identification="dowhy.backdoor",
        estimation="linear_path_tracing",
        evaluation=(
            "joint_moving_block_percentile_bootstrap",
            "adjusted_regression",
            "omitted_adjustment",
            "residual_permutation",
        ),
        minimum_samples=16,
    )

    def evaluate(self, scope: Scope) -> tuple[Record, ...]:
        """Require DoWhy identification before publishing conditional structural claims."""
        plan = scope.plan
        dag = _graph(scope)
        if isinstance(dag, str):
            return (
                scope.record(self.contract, "identification", "abstained", dag),
            )
        x, y = plan.treatment, plan.outcome
        names = tuple(str(n) for n in nx.topological_sort(dag))
        data = scope.frame.loc[:, list(names)].to_numpy(dtype=np.float64)
        fit = _fit(data, names, dag, y)
        if fit is None:
            return (
                scope.record(
                    self.contract,
                    "identification",
                    "abstained",
                    "singular_mechanism",
                ),
            )
        estimate = DowhyEstimator(refutation_simulations=0).estimate_effect(
            scope.frame, dag, x, y
        )
        if estimate is None:
            return (
                scope.record(
                    self.contract,
                    "identification",
                    "abstained",
                    "no_adjustment",
                ),
            )
        adjustment = _verified_adjustment(dag, x, y, estimate.adjustment)
        if adjustment is None:
            return (
                scope.record(
                    self.contract,
                    "identification",
                    "abstained",
                    "unverified_backdoor_adjustment",
                ),
            )
        rows = [
            scope.record(
                self.contract,
                "identification",
                "identified",
                f"dowhy_backdoor:[{','.join(adjustment)}]",
            )
        ]
        bounds = _resample(scope, names, dag, data)
        if bounds is None:
            return (
                *rows,
                scope.record(
                    self.contract, "total", "abstained", "unstable_refits"
                ),
            )
        model = WhatIfSimulator.fit(scope.frame, dag)
        changed = model.counterfactual(scope.frame, {x: plan.intervention})
        contrast = plan.intervention - plan.control
        effects = fit.propagate(x, y, contrast)
        predictions = (
            *effects,
            float(changed[y].mean()),
            float(np.asarray(changed[y], dtype=np.float64).flat[-1]),
        )
        for i, (kind, point) in enumerate(
            zip(
                (
                    "total",
                    "direct",
                    "indirect",
                    "intervention",
                    "counterfactual",
                ),
                predictions,
                strict=True,
            )
        ):
            rows.append(
                scope.record(
                    self.contract,
                    kind,
                    "simulated" if i >= 3 else "estimated",
                    "last_complete_unit" if i == 4 else "population_mean",
                    value=point,
                    interval=(
                        float(bounds.flat[i]),
                        float(bounds.flat[i + len(predictions)]),
                    ),
                )
            )
        for (parent, child), weight in fit.edges.items():
            rows.append(
                scope.record(
                    self.contract,
                    "mechanism",
                    "estimated",
                    "structural_coefficient",
                    source=parent,
                    target=child,
                    value=weight,
                )
            )
        for node in names:
            if node == y or nx.has_path(dag, node, y):
                rows.append(
                    scope.record(
                        self.contract,
                        "attribution",
                        "estimated",
                        "last_deviation_from_mean",
                        source=node,
                        value=fit.residuals[node] * fit.impact[node],
                    )
                )
        naive = (
            float(scope.frame[x].cov(scope.frame[y]) / scope.frame[x].var())
            * contrast
        )
        rows.append(
            scope.record(
                self.contract,
                "sensitivity",
                "evaluated",
                "absolute_change_without_adjustment",
                value=abs(naive - estimate.ate * contrast),
            )
        )
        rows.append(
            scope.record(
                self.contract,
                "robustness",
                "evaluated",
                "dowhy_backdoor_contrast",
                value=estimate.ate * contrast,
                probability=estimate.p_value,
            )
        )
        rows.append(_placebo(scope, names, dag, data, self.contract))
        return tuple(rows)


class ConditionalEffect:
    """Cross-fit a linear CATE against a pre-treatment effect modifier."""

    contract = Method(
        name="amarth.conditional",
        version="4",
        capabilities=("total", "heterogeneity", "robustness"),
        assumptions=(
            "causal_sufficiency",
            "independent_errors",
            "independent_sampling_units",
            "pre_treatment_modifier",
            "linear_effect_modification",
            "overlap",
        ),
        requirements=(
            "pre_treatment_modifier",
            "overlap",
            "linear_effect_modification",
            "independent_sampling_units",
        ),
        identification="dowhy.backdoor",
        estimation="econml.LinearDML",
        evaluation=("cross_fit", "ate_inference"),
        minimum_samples=128,
    )

    def evaluate(self, scope: Scope) -> tuple[Record, ...]:
        """Separate the modifier slope from the mean and predictive variation."""
        plan = scope.plan
        dag = _graph(scope)
        if isinstance(dag, str):
            return (
                scope.record(self.contract, "identification", "abstained", dag),
            )
        x, y, z = plan.treatment, plan.outcome, plan.modifier
        if plan.block_size > 1:
            return (
                scope.record(
                    self.contract,
                    "identification",
                    "abstained",
                    "requires_independent_cross_fit",
                ),
            )
        if (
            not z
            or z not in dag
            or nx.has_path(dag, x, z)
            or z not in set(dag.predecessors(y))
        ):
            return (
                scope.record(
                    self.contract,
                    "identification",
                    "abstained",
                    "requires_pre_treatment_modifier",
                ),
            )
        # A single unreplicated level must never disable the support check
        # for the whole population. A wholly continuous modifier still needs
        # independent design evidence for conditional overlap.
        strata = scope.frame.groupby(z, observed=True)[x]
        if scope.frame[z].nunique() < len(scope.frame) and (
            strata.min().max() > min(plan.control, plan.intervention)
            or strata.max().min() < max(plan.control, plan.intervention)
        ):
            return (
                scope.record(
                    self.contract,
                    "identification",
                    "abstained",
                    "outside_modifier_support",
                ),
            )
        model = EmbeddingConfounderEstimator(refutation_simulations=0)
        result = model.estimate_effect(
            scope.frame, x, y, dag=dag, pre_treatment_modifier=z
        )
        if (
            result is None
            or result.modifier_slope is None
            or not isfinite(result.ate)
        ):
            return (
                scope.record(
                    self.contract,
                    "identification",
                    "abstained",
                    "conditional_effect_unavailable",
                ),
            )
        delta = plan.intervention - plan.control
        return (
            scope.record(
                self.contract,
                "identification",
                "identified",
                "conditional_backdoor",
            ),
            scope.record(
                self.contract,
                "total",
                "estimated",
                "mean_conditional_contrast",
                value=result.ate * delta,
                probability=result.p_value,
            ),
            scope.record(
                self.contract,
                "heterogeneity",
                "estimated",
                "contrast_change_per_modifier_unit",
                source=z,
                value=result.modifier_slope * delta,
            ),
            scope.record(
                self.contract,
                "robustness",
                "evaluated",
                "conditional_contrast_standard_deviation",
                value=abs(delta) * result.cate_std,
            ),
        )
