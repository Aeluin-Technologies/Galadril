"""Offline interventional risk decomposition for a single binary mediator."""

from __future__ import annotations

import numpy as np
from amarth.experiment import Investigation, Method, Record, Report, Scope
from amarth.mediation.intervals import Estimate, probability, standardized
from amarth.observations import ObservationWindow
from amarth.study import investigate


def _mediator(scope: Scope) -> str | None:
    plan, graph = scope.plan, scope.graph
    if (
        graph is None
        or graph.status != "assumed"
        or plan.graphs != (graph,)
        or graph.latent
        or len(plan.variables) != 3
        or plan.modifier is not None
        or (plan.control, plan.intervention) != (0.0, 1.0)
        or scope.scale != 1
        or len(plan.independent_units) != 1
    ):
        return None
    x, y = plan.treatment, plan.outcome
    (mediator,) = (v.name for v in plan.variables if v.name not in (x, y))
    edges = {(edge.source, edge.target) for edge in graph.edges}
    if edges != {(x, y), (x, mediator), (mediator, y)}:
        return None
    return mediator


def _offset(total: Estimate, direct: Estimate, indirect: Estimate) -> bool:
    # One synthetic margin for equivalence and minimum component magnitude.
    margin = 0.10
    return (
        -margin < total.low
        and total.high < margin
        and (
            (direct.high < -margin and indirect.low > margin)
            or (indirect.high < -margin and direct.low > margin)
        )
    )


_CONTRACT = Method(
    name="amarth.binary_mediation",
    version="1",
    capabilities=("total", "direct", "indirect", "offset"),
    assumptions=(
        "randomized_treatment",
        "consistency",
        "no_interference",
        "iid_sampling",
        "complete_recording",
        "mediator_exchangeability_given_treatment",
        "no_treatment_induced_mediator_outcome_confounder",
        "positive_mediator_support",
    ),
    requirements=("binary_0_to_1", "single_mediator", "complete_arms"),
    identification="randomized_interventional_g_formula",
    estimation="standardized_binary_risk",
    evaluation=("simultaneous_95_clopper_pearson", "margin_0.10"),
    minimum_samples=16,
)


def estimate_frame(scope: Scope) -> tuple[Record, ...]:
    """Estimate population risk differences on a prevalidated development frame.

    This low-level numerical routine cannot authenticate original record
    identifiers. Only decompose binds sampling records to an investigation.
    Use an independent draw from the control mediator law under treatment
    1 for the intermediate policy.

    Raises:
        ValueError: The interval provider cannot certify its output.
    """

    def refuse(reason: str) -> tuple[Record, ...]:
        return (scope.record(_CONTRACT, "identification", "abstained", reason),)

    m = _mediator(scope)
    if m is None or scope.graph is None:
        return refuse("unsupported_mediation_design")
    if not set(_CONTRACT.assumptions).issubset(scope.graph.assumptions):
        return refuse("missing_assumptions")
    x, y = scope.plan.treatment, scope.plan.outcome
    frame = scope.frame
    if (
        len(frame) != scope.plan.max_samples
        or not frame.index.is_unique
        or not frame.columns.is_unique
        or set(frame.columns) != {x, m, y}
        or not frame.isin([0, 1]).all().all()
    ):
        return refuse("requires_complete_binary_cohort")

    treatment, mediator, outcome = (
        frame.loc[:, [x, m, y]].to_numpy(dtype=np.int64).T
    )
    cells = 2 * treatment + mediator
    n00, n01, n10, n11 = (int(n) for n in np.bincount(cells, minlength=4))
    if min(n00, n01, n10, n11) == 0:
        return refuse("outside_mediator_support")
    control = probability(
        int(np.count_nonzero(outcome[treatment == 0])), n00 + n01
    )
    treated = probability(
        int(np.count_nonzero(outcome[treatment == 1])), n10 + n11
    )
    mixed = standardized(
        probability(n01, n00 + n01),
        probability(int(np.count_nonzero(outcome[cells == 2])), n10),
        probability(int(np.count_nonzero(outcome[cells == 3])), n11),
    )
    return _records(scope, m, control, treated, mixed)


def _records(
    scope: Scope,
    mediator: str,
    control: Estimate,
    treated: Estimate,
    mixed: Estimate,
) -> tuple[Record, ...]:
    total = treated.difference(control)
    direct = mixed.difference(control)
    indirect = treated.difference(mixed)
    detected = _offset(total, direct, indirect)
    return (
        scope.record(
            _CONTRACT,
            "identification",
            "identified",
            f"interventional_mediator:{mediator}",
        ),
        *(
            scope.record(
                _CONTRACT,
                kind,
                "estimated",
                detail,
                value=effect.point,
                interval=(effect.low, effect.high),
            )
            for kind, detail, effect in (
                ("total", "arm_risk_difference", total),
                ("direct", "control_mediator_law", direct),
                ("indirect", "treated_response_law", indirect),
            )
        ),
        scope.record(
            _CONTRACT,
            "offset",
            "evaluated" if detected else "abstained",
            "opposing_interventional_contrasts"
            if detected
            else "inconclusive_offset",
        ),
    )


def decompose(plan: Investigation, window: ObservationWindow) -> Report:
    """Run one private study with one independently sampled unit per record.

    Set max_samples to the enrolled cohort size. A count and unique record
    identifiers can detect basic loss or replay. The caller must independently
    establish enrollment, identity, authorization and scientific assumptions.

    Raises:
        ValueError: The roster is incomplete, repeated or outside the profile.
    """
    if len(window.observations) != plan.max_samples:
        raise ValueError("Unexpected enrollment count")
    ids = {row.observation_id for row in window.observations}
    if len(ids) != plan.max_samples or not all(key.strip() for key in ids):
        raise ValueError("Missing or repeated sampling record")

    class _AdmittedTrial:
        contract = _CONTRACT

        def evaluate(self, scope: Scope) -> tuple[Record, ...]:
            return estimate_frame(scope)

    return investigate(plan, window, methods=(_AdmittedTrial(),))


def verify(
    plan: Investigation, window: ObservationWindow, archived: bytes
) -> Report:
    """Recompute a private report from the independently authenticated inputs.

    The caller must authorize the source, design and archive on every use.
    Return only a fresh result after comparing the canonical bytes. This
    checks reproducibility under the pinned implementation. It cannot
    certify that the scientific premises or the algorithm are correct.

    Raises:
        ValueError: Invalid inputs, oversized evidence or a replay mismatch.
    """
    if len(archived) > 1_048_576:
        raise ValueError("Oversized mediation report")
    replay = decompose(plan, window)
    if replay.model_dump_json().encode() != archived:
        raise ValueError("Mediation replay mismatch")
    return replay
