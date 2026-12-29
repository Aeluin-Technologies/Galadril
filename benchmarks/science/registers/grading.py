"""Paired development grading. The unit of resampling is an environment."""

from dataclasses import dataclass
from math import sqrt
from statistics import fmean

from science.metrics import paired
from science.registers.cohorts import ENVIRONMENTS, SUBJECTS, Truth, tape
from science.registers.decisions import contrast, loss, validate_order
from science.registers.estimation import Fit


def responses_for(
    pins: tuple[str, ...], truth: tuple[Truth, ...]
) -> tuple[float, ...]:
    """Release factual readouts only in the order of the frozen decisions."""
    if len(pins) != SUBJECTS:
        raise ValueError("Incomplete environment")
    validate_order(pins, tuple(t.pin for t in truth))
    return tuple(t.response for t in truth)


@dataclass(frozen=True, slots=True)
class Trial:
    """The grader joins true assignments only after both arms have answered."""

    environment: int
    truth: tuple[Truth, ...]
    flat: Fit
    sampled: Fit

    def oracle(self) -> float | None:
        """The experimental difference in means, distinct from the unit effect."""
        return contrast(
            tuple(t.assigned for t in self.truth),
            tuple(t.response for t in self.truth),
        )


def summarize(
    truth: list[tuple[Truth, ...]], fits: list[Fit]
) -> dict[str, object]:
    """Grade each complete environment, preserving all conditional refusals."""
    pairs = [
        (unit.assigned, decision)
        for roster, result in zip(truth, fits, strict=True)
        for unit, decision in zip(roster, result.assignments, strict=True)
    ]
    if len(pairs) != ENVIRONMENTS * SUBJECTS:
        raise ValueError("Incomplete booking panel")
    positives = sum(z for z, _ in pairs)
    negatives = len(pairs) - positives
    predicted = sum(d == 1 for _, d in pairs)
    correct = pairs.count((1, 1))
    errors = [r.amarth - 1.0 for r in fits if r.amarth is not None]
    return {
        "bookings": len(pairs),
        "true_links": positives,
        "decided_links": predicted,
        "true_positives": correct,
        "false_merges": predicted - correct,
        "false_merge_rate": (predicted - correct) / negatives
        if negatives
        else None,
        "candidate_recall": 1.0 if positives else None,
        "matching_and_final_recall": correct / positives if positives else None,
        "precision": correct / predicted if predicted else None,
        "ties": sum(d is None for _, d in pairs),
        "unresolved": sum(r.status == "unresolved" for r in fits),
        "no_overlap": sum(r.status == "no_overlap" for r in fits),
        "accepted": len(errors),
        "conditional_bias": fmean(errors) if errors else None,
        "conditional_rmse": sqrt(fmean(e * e for e in errors))
        if errors
        else None,
        "all_loss": fmean(r.capped_loss for r in fits),
        "adapter_ns": sum(r.adapter_ns for r in fits),
        "direct_ns": sum(r.direct_ns for r in fits),
    }


def grade(profile: str, trials: list[Trial]) -> dict[str, object]:
    """Estimate loss(A) minus loss(AL) without filtering on successful fits."""
    if [t.environment for t in trials] != list(range(ENVIRONMENTS)):
        raise ValueError("Incomplete paired roster")
    flat = {str(t.environment): t.flat.capped_loss for t in trials}
    sampled = {str(t.environment): t.sampled.capped_loss for t in trials}
    seed = int.from_bytes(tape("bootstrap", profile)[:8], "big")
    interval = paired(sampled, flat, seed=seed, draws=10_000)
    truth = [t.truth for t in trials]
    return {
        "profile": profile,
        "environments": interval.n,
        "a": summarize(truth, [t.flat for t in trials]),
        "al": summarize(truth, [t.sampled for t in trials]),
        "oracle_loss": fmean(loss(t.oracle()) for t in trials),
        "assignment_disagreements": sum(
            a != b
            for t in trials
            for a, b in zip(
                t.flat.assignments, t.sampled.assignments, strict=True
            )
        ),
        "loss_reduction": interval.mean,
        "ci95": [interval.lower, interval.upper],
        "degenerate": interval.lower == interval.upper,
        "bootstrap_seed": seed,
        "bootstrap_draws": interval.draws,
    }
