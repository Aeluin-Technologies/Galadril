"""Evaluate recorded choices without changing any deployed policy or model."""

from typing import Literal

from amarth.decision_contract import (
    RANDOMIZATION,
    Arm,
    Correction,
    DecisionMethod,
    DecisionProtocol,
    Effect,
    Evaluation,
    ExperimentDesign,
    Forecast,
    MethodContract,
    Observation,
    Policy,
    Prediction,
    Revision,
    Rule,
)
from amarth.decision_policy import (
    aggregate,
    compare,
    contrasts,
    stratify,
    support,
)
from amarth.decision_prediction import calibration as calibration
from amarth.decision_prediction import (
    diagnostics,
    mechanism_gain,
    validation_gains,
)


def _proposal(
    protocol: DecisionProtocol,
    effects: tuple[Effect, ...],
    predictions: tuple[Prediction, ...],
) -> Revision:
    """Fit the cost-sensitive action rule and the factual node-arm estimates."""
    return Revision(
        method=protocol.method,
        method_version=protocol.method_version,
        rules=tuple(
            Rule(
                node=c.node, context=c.context, arm=c.preferred, effect=c.effect
            )
            for c in effects
        ),
        corrections=tuple(
            Correction(
                node=p.node,
                arm=p.arm,
                mean=p.mean,
                probability=p.frequency if p.calibration else None,
            )
            for p in predictions
        ),
    )


def _review(policy: Policy) -> Literal["improved", "degraded", "inconclusive"]:
    """Screen a fixed policy against the executed one via a nominal Wald band."""
    if policy.gain > 1.96 * policy.se:
        return "improved"
    if policy.gain < -1.96 * policy.se:
        return "degraded"
    return "inconclusive"


def _failures(predictions: tuple[Prediction, ...]) -> tuple[str, ...]:
    failures: list[str] = []
    if any(p.frequency < 1 for p in predictions if p.arm == "chosen"):
        failures.append("target_missed")
    if any(p.calibration and p.calibration.miscalibrated for p in predictions):
        failures.append("miscalibration")
    return tuple(failures)


def _revisions(
    forecasts: dict[tuple[str, Arm], Forecast],
    effects: tuple[Effect, ...],
    predictions: tuple[Prediction, ...],
) -> tuple[str, ...]:
    suggestions: list[str] = ["policy"]
    if any(
        p.bias != 0 or (p.calibration and p.calibration.miscalibrated)
        for p in predictions
    ):
        suggestions.extend(("model", "simulation"))
    if any(
        c.effect
        * (
            forecasts[c.node, "chosen"].mean
            - forecasts[c.node, "reference"].mean
        )
        < 0
        for c in effects
    ):
        suggestions.append("causal_mechanism")
    if any(abs(c.gain) <= 1.96 * c.se for c in effects):
        suggestions.append("experiment")
    return tuple(suggestions)


class PairedPolicy:
    """Use randomized cell means to compare policies on a common target mix."""

    contract = MethodContract(
        name="paired_policy",
        version="1",
        capabilities=(
            "factual_prediction",
            "poststratification",
            "policy_value",
            "context_information",
        ),
        requirements=(
            "timely_complete_outcomes",
            "fixed_propensity_per_cell",
            "two_per_arm_per_cell",
            "full_execution",
        ),
        assumptions=(
            *RANDOMIZATION,
            "independent_units",
            "pretreatment_context",
            "fixed_cohort_mix",
        ),
        evaluation=(
            "wilson_95_per_cell",
            "brier",
            "mae",
            "rmse",
            "conditional_mean_difference",
            "wald_95_screen",
        ),
        learning=("empirical_net_utility", "arm_mean", "empirical_success"),
        revision=("frozen_forward_validation", "manual_review_only"),
    )

    def supports(self, protocol: DecisionProtocol) -> bool:
        """Observational cohorts support factual diagnostics alone."""
        return protocol.design in ("randomized", "observational")

    def evaluate(
        self,
        protocol: DecisionProtocol,
        forecasts: tuple[Forecast, ...],
        candidate: str,
        fraction: float,
        samples: tuple[Observation, ...],
        revision: Revision | None,
    ) -> Evaluation:
        """Never pool cohorts or reselect a policy from validation results."""
        indexed: dict[tuple[str, Arm], Forecast] = {}
        for f in forecasts:
            indexed[
                f.node, "chosen" if f.candidate == candidate else "reference"
            ] = f
        predictions = diagnostics(protocol, indexed, samples)
        failures = _failures(predictions)
        groups = stratify(samples)
        missing = sum(r.value is None for r in samples)
        late = sum(r.late for r in samples)
        reasons: list[str] = []
        if fraction < 1:
            reasons.append("partial_execution")
        if missing:
            reasons.append("missing_outcome")
        if late:
            reasons.append("late_outcome")
        if protocol.design != "randomized":
            reasons.append("no_identification")
        else:
            reasons.extend(support(protocol, groups, revision))
        stage: Literal["learning", "validation"] = (
            "validation" if revision else "learning"
        )
        if reasons:
            return Evaluation(
                method=self.contract,
                stage=stage,
                status="abstained",
                reasons=tuple(reasons),
                count=len(samples),
                missing=missing,
                late=late,
                predictions=predictions,
                failures=failures,
                review="abstained",
                revisions=("experiment",),
                experiment=ExperimentDesign(gaps=tuple(reasons)),
            )
        results = contrasts(protocol, indexed, groups)
        effects = tuple(c.estimate for c in results)
        effect, se = aggregate(effects)
        policies, voi = compare(results, revision)
        mae, brier = (
            validation_gains(protocol, indexed, revision.corrections, samples)
            if revision
            else (None, None)
        )
        suggestions = _revisions(indexed, effects, predictions)
        return Evaluation(
            method=self.contract,
            stage=stage,
            status="estimated",
            reasons=(),
            count=len(samples),
            missing=missing,
            late=late,
            predictions=predictions,
            failures=failures,
            effects=effects,
            effect=effect,
            se=se,
            policies=policies,
            voi=voi,
            proposal=None
            if revision
            else _proposal(protocol, effects, predictions),
            revisions=suggestions,
            mechanism_gain=mechanism_gain(indexed, revision.rules, effects)
            if revision
            else None,
            experiment=ExperimentDesign(gaps=("uncertain_utility",))
            if "experiment" in suggestions
            else None,
            review=_review(policies[-1]) if revision else "pending",
            mae_gain=mae,
            brier_gain=brier,
        )


def bind_method(
    protocol: DecisionProtocol,
    extensions: tuple[DecisionMethod, ...] = (),
) -> DecisionMethod:
    """Resolve the unique trusted adapter before registering the design."""
    adapters: tuple[DecisionMethod, ...] = (PairedPolicy(), *extensions)
    installed = {(a.contract.name, a.contract.version): a for a in adapters}
    method = installed.get((protocol.method, protocol.method_version))
    if (
        len(installed) != len(adapters)
        or method is None
        or not method.supports(protocol)
    ):
        raise ValueError("Missing, ambiguous or incompatible evaluation method")
    return method


def evaluate(
    protocol: DecisionProtocol,
    forecasts: tuple[Forecast, ...],
    candidate: str,
    fraction: float,
    samples: tuple[Observation, ...],
    revision: Revision | None,
    extensions: tuple[DecisionMethod, ...] = (),
) -> Evaluation:
    """Evaluate one authorized cohort using only bound observations and forecasts."""
    method = bind_method(protocol, extensions)
    expected = {
        (node, arm)
        for node in protocol.nodes
        for arm in (candidate, "reference")
    }
    if (
        candidate == "reference"
        or not 0 < fraction <= 1
        or len(forecasts) != len(expected)
        or {(f.node, f.candidate) for f in forecasts} != expected
        or len(samples) > 128
        or any(r.node not in protocol.nodes for r in samples)
        or len({r.unit for r in samples}) != len(samples)
    ):
        raise ValueError("Unbound evaluation data")
    if revision and (revision.method, revision.method_version) != (
        protocol.method,
        protocol.method_version,
    ):
        raise ValueError("Wrong revision method")
    result = method.evaluate(
        protocol, forecasts, candidate, fraction, samples, revision
    )
    if (
        result.method != method.contract
        or (revision and result.proposal)
        or result.stage != ("validation" if revision else "learning")
    ):
        raise ValueError("Invalid method output")
    return result
