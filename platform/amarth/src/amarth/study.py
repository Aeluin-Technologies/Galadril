"""Bounded causal search and evaluation over an admitted observation window."""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from hashlib import sha256
from itertools import combinations
from math import fsum, isfinite

import pandas as pd
from pydantic import BaseModel, ConfigDict, StrictFloat, StrictInt

from amarth.discovery.pcmci import PcmciDiscoverer
from amarth.experiment import (
    Investigation,
    Method,
    Record,
    Report,
    ScientificMethod,
    Scope,
)
from amarth.observations import ObservationWindow
from amarth.structural import AdditiveModel, ConditionalEffect

__all__ = ["Investigation", "Report", "investigate"]

_SEARCH = Method(
    name="amarth.search",
    version="1",
    capabilities=("association", "discovery", "scope"),
    assumptions=(
        "stationarity",
        "faithfulness",
        "linear_gaussian",
        "no_hidden_confounding",
        "no_contemporaneous_links",
    ),
    requirements=("contiguous_buckets_for_pcmci",),
    identification="none",
    estimation="pearson_and_tigramite_pcmci",
    evaluation=("benjamini_hochberg",),
    minimum_samples=16,
)


def _object_key(node: str) -> str:
    return "sha256:" + sha256(node.encode()).hexdigest()


def _independent_grid(
    plan: Investigation, window: ObservationWindow
) -> pd.DataFrame:
    """Unpivot complete measurement tuples within one signed observation at a time."""
    first = plan.variables[0]
    kind = first.feature.partition(".")[0]
    fields = {
        unit: {
            v.name: f"{v.feature.partition('.')[2]}_{unit}"
            for v in plan.variables
        }
        for unit in plan.independent_units
    }
    rows: deque[dict[str, float]] = deque(maxlen=plan.max_samples)
    for observation in window.observations:
        if observation.observation_type != kind or (
            first.node is not None
            and first.node
            not in (
                observation.graph_node_id,
                _object_key(observation.graph_node_id),
            )
        ):
            continue
        scalars = observation.scalar_values
        for binding in fields.values():
            if all(key in scalars for key in binding.values()):
                rows.append(
                    {name: scalars[key] for name, key in binding.items()}
                )
    return pd.DataFrame(
        list(rows), columns=[v.name for v in plan.variables], dtype=float
    )


def _grid(
    plan: Investigation, window: ObservationWindow, scale: int
) -> pd.DataFrame:
    """Aggregate only selected features without filling missing time or allocating empty buckets."""
    if plan.independent_units:
        return _independent_grid(plan, window)
    width = window.bucket * scale
    cells: dict[str, dict[int, list[float]]] = {
        v.name: defaultdict(list) for v in plan.variables
    }
    for observation in window.observations:
        prefix = observation.observation_type + "."
        tick = (observation.observed_at - window.start) // width
        for variable in plan.variables:
            if (
                variable.node is not None
                and variable.node != observation.graph_node_id
                and variable.node != _object_key(observation.graph_node_id)
            ):
                continue
            if variable.feature.startswith(prefix):
                value = observation.scalar_values.get(
                    variable.feature[len(prefix) :]
                )
                if value is not None:
                    cells[variable.name][tick].append(value)
    columns = {
        name: {
            tick: fsum(values) / len(values) for tick, values in buckets.items()
        }
        for name, buckets in cells.items()
    }
    return pd.DataFrame(columns).sort_index().tail(plan.max_samples)


def _aligned(plan: Investigation, data: pd.DataFrame) -> pd.DataFrame:
    """Shift by elapsed ticks before complete-case selection, never by row position."""
    return pd.DataFrame(
        {
            v.name: data[v.name].set_axis(
                pd.Index(data.index.to_numpy(dtype="int64") + v.lag)
            )
            for v in plan.variables
        }
    ).reindex(data.index)


def _association(scope: Scope) -> list[Record]:
    outcome = scope.plan.outcome
    candidates: list[Record] = []
    for variable in scope.plan.variables:
        name = variable.name
        if name == outcome:
            continue
        pair = scope.frame.loc[:, [name, outcome]].dropna()
        if len(pair) < _SEARCH.minimum_samples or pair.nunique().min() < 2:
            continue
        coefficient = float(pair[name].corr(pair[outcome]))
        if isfinite(coefficient):
            candidates.append(
                scope.record(
                    _SEARCH,
                    "association",
                    "associated",
                    "pearson",
                    source=name,
                    value=coefficient,
                    samples=len(pair),
                )
            )
    candidates.sort(key=lambda r: -abs(r.value or 0.0))
    return candidates[: scope.plan.max_candidates]


def _object_search(scope: Scope, window: ObservationWindow) -> list[Record]:
    """Screen the most supported objects without granting authority over a different slice."""
    plan = scope.plan
    if not plan.max_objects:
        return []
    support = Counter(o.graph_node_id for o in window.observations)
    selected = sorted(support, key=lambda key: (-support[key], key))[
        : plan.max_objects
    ]
    findings: list[Record] = []
    for key in selected:
        local = window.model_copy(
            update={
                "observations": tuple(
                    o for o in window.observations if o.graph_node_id == key
                )
            }
        )
        frame = _aligned(plan, _grid(plan, local, scope.scale))
        for candidate in _association(Scope(plan, scope.scale, frame)):
            findings.append(
                scope.record(
                    _SEARCH,
                    "scope",
                    "associated",
                    _object_key(key),
                    source=candidate.source,
                    value=candidate.value,
                    samples=candidate.samples,
                )
            )
    findings.sort(key=lambda r: -abs(r.value or 0.0))
    return findings[: plan.max_candidates]


class _DiscoveryEdge(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    optimal_lag: StrictInt
    effect_size: StrictFloat
    q_value: StrictFloat


def _discover(scope: Scope) -> list[Record]:
    plan = scope.plan
    if not plan.discovery_lag:
        return []
    raw = scope.frame.dropna()
    if (
        len(raw) < max(32, plan.discovery_lag * 6)
        or raw.nunique().min() < 2
        or not (raw.index.to_series().diff().dropna() == 1).all()
    ):
        return [
            scope.record(
                _SEARCH,
                "discovery",
                "abstained",
                "requires_regular_varying_series",
                samples=len(raw),
            )
        ]
    graph = PcmciDiscoverer(
        tau_max=plan.discovery_lag, max_conditioning_dimension=2
    ).fit(raw)
    findings: list[Record] = []
    for source, target, data in graph.edges(data=True):
        evidence = _DiscoveryEdge.model_validate(data)
        findings.append(
            scope.record(
                _SEARCH,
                "discovery",
                "associated",
                "pcmci_bh_q_value",
                source=str(source),
                target=str(target),
                lag=evidence.optimal_lag,
                value=evidence.effect_size,
                probability=evidence.q_value,
                samples=len(raw),
            )
        )
    findings.sort(
        key=lambda r: (r.probability, -abs(r.value or 0.0), r.source, r.target)
    )
    return findings[: plan.max_candidates] or [
        scope.record(
            _SEARCH,
            "discovery",
            "abstained",
            "no_supported_lag",
            samples=len(raw),
        )
    ]


def _compare(
    scope: Scope, findings: list[Record], cohorts: dict[str, pd.Index]
) -> list[Record]:
    totals = [
        r for r in findings if r.kind == "total" and r.status == "estimated"
    ]
    comparisons: list[Record] = []
    for left, right in combinations(totals, 2):
        if left.value is None or right.value is None:
            continue
        if not cohorts[left.graph].equals(cohorts[right.graph]):
            comparisons.append(
                scope.record(
                    _SEARCH,
                    "comparison",
                    "abstained",
                    "different_cohorts",
                    source=left.graph,
                    target=right.graph,
                    samples=0,
                    lag=0,
                )
            )
            continue
        separated = (
            left.upper is not None
            and right.lower is not None
            and left.upper < right.lower
        ) or (
            right.upper is not None
            and left.lower is not None
            and right.upper < left.lower
        )
        comparisons.append(
            scope.record(
                _SEARCH,
                "comparison",
                "contradicted" if separated else "evaluated",
                "contrast_difference_disjoint_intervals"
                if separated
                else "contrast_difference",
                source=left.graph,
                lag=0,
                target=right.graph,
                value=left.value - right.value,
                samples=min(left.samples, right.samples),
            )
        )
    return comparisons


def _evaluate(
    scope: Scope, methods: tuple[ScientificMethod, ...]
) -> list[Record]:
    plan = scope.plan
    findings: list[Record] = []
    cohorts: dict[str, pd.Index] = {}
    for graph in plan.graphs:
        names = sorted(
            graph.nodes.difference(graph.latent)
            | {plan.treatment, plan.outcome}
        )
        frame = scope.frame.loc[:, names].dropna()
        cohorts[graph.name] = frame.index
        candidate = Scope(plan, scope.scale, frame, graph)
        for edge in graph.edges:
            findings.append(
                candidate.record(
                    _SEARCH,
                    "hypothesis",
                    graph.status,
                    ",".join(graph.assumptions),
                    source=edge.source,
                    target=edge.target,
                )
            )
        if graph.status == "invalidated":
            continue
        for method in methods:
            contract = method.contract
            if len(frame) < contract.minimum_samples:
                findings.append(
                    candidate.record(
                        contract,
                        "identification",
                        "abstained",
                        "insufficient_samples",
                    )
                )
                continue
            if not set(contract.assumptions).issubset(graph.assumptions):
                findings.append(
                    candidate.record(
                        contract,
                        "identification",
                        "abstained",
                        "missing_assumptions",
                    )
                )
                continue
            for record in method.evaluate(candidate):
                if (
                    record.method != contract.name
                    or record.graph != graph.name
                    or record.scale != scope.scale
                    or record.samples > len(frame)
                    or (
                        record.kind != "identification"
                        and record.kind not in contract.capabilities
                    )
                ):
                    raise ValueError("Method violated its declared scope")
                findings.append(record)
    findings.extend(_compare(scope, findings, cohorts))
    return findings


def configured_methods(plan: Investigation) -> tuple[ScientificMethod, ...]:
    """Bind the native scientific implementations without loading names from untrusted input."""
    return (
        (AdditiveModel(),) if plan.modifier is None else (ConditionalEffect(),)
    )


def method_identity(plan: Investigation) -> tuple[Method, ...]:
    """Bind the selected adapters, including search, before cache admission."""
    return (_SEARCH, *(engine.contract for engine in configured_methods(plan)))


def investigate(
    plan: Investigation,
    window: ObservationWindow,
    *,
    methods: tuple[ScientificMethod, ...] | None = None,
) -> Report:
    """Run bounded discovery and test only explicitly hypothesized mechanisms."""
    engines = configured_methods(plan) if methods is None else methods
    if not engines or len({engine.contract.name for engine in engines}) != len(
        engines
    ):
        raise ValueError("Invalid scientific composition")
    records: list[Record] = []
    digest = sha256()
    for scale in plan.scales:
        data = _grid(plan, window, scale)
        digest.update(data.index.to_numpy(dtype="<i8").tobytes())
        digest.update(data.to_numpy(dtype="<f8").tobytes())
        scope = Scope(plan, scale, _aligned(plan, data))
        candidates = _association(scope)
        records.append(
            scope.record(
                _SEARCH,
                "scope",
                "evaluated",
                "ranked_candidates",
                value=float(len(candidates)),
            )
        )
        records.extend(candidates)
        records.extend(_object_search(scope, window))
        records.extend(_discover(Scope(plan, scale, data)))
        if not plan.graphs:
            records.append(
                scope.record(
                    _SEARCH,
                    "identification",
                    "abstained",
                    "no_structural_assumptions",
                )
            )
        records.extend(_evaluate(scope, engines))
    return Report(
        plan=plan,
        methods=(_SEARCH, *(m.contract for m in engines)),
        evidence=digest.hexdigest(),
        bucket_seconds=window.bucket.total_seconds(),
        records=tuple(records),
    )
