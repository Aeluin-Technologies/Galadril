"""Rank associations and candidate links independently of structural claims."""

from collections import Counter
from math import isfinite

from pydantic import BaseModel, ConfigDict, StrictFloat, StrictInt

from amarth.causal.alignment import aligned, grid, object_key
from amarth.discovery.pcmci import PcmciDiscoverer
from amarth.experiment import Method, Record, Scope
from amarth.observations import ObservationWindow

SEARCH = Method(
    name="amarth.search",
    version="2",
    capabilities=("association", "discovery", "scope", "comparison"),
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
    evaluation=("benjamini_hochberg", "descriptive_difference"),
    minimum_samples=16,
)


def association(scope: Scope) -> list[Record]:
    """Rank sufficiently supported Pearson associations."""
    outcome = scope.plan.outcome
    candidates: list[Record] = []
    for variable in scope.plan.variables:
        name = variable.name
        if name == outcome:
            continue
        pair = scope.frame.loc[:, [name, outcome]].dropna()
        if len(pair) < SEARCH.minimum_samples or pair.nunique().min() < 2:
            continue
        coefficient = float(pair[name].corr(pair[outcome]))
        if isfinite(coefficient):
            candidates.append(
                scope.record(
                    SEARCH,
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


def object_search(scope: Scope, window: ObservationWindow) -> list[Record]:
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
        frame = aligned(plan, grid(plan, local, scope.scale))
        for candidate in association(Scope(plan, scope.scale, frame)):
            findings.append(
                scope.record(
                    SEARCH,
                    "scope",
                    "associated",
                    object_key(key),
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


def discover(scope: Scope) -> list[Record]:
    """Run lagged discovery only on a complete varying grid."""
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
                SEARCH,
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
                SEARCH,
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
            SEARCH,
            "discovery",
            "abstained",
            "no_supported_lag",
            samples=len(raw),
        )
    ]
