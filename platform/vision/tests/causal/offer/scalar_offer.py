"""Private Vision scalar selection witness for an adjusted study.

The caller owns the admitted window. Its scalar roster is the source here,
not an upstream object or a signed ledger. A replay repeats the current native
providers and retains the original Vision bytes. No receipt, role, admission
or independent causal corroboration follows.
"""

import json
import struct
from dataclasses import dataclass, replace
from datetime import timedelta
from fractions import Fraction
from hashlib import sha256
from math import fsum, isclose
from threading import Lock

from amarth.dossier import source_digest
from amarth.observations import ObservationWindow
from amarth.study import (
    Investigation,
    Report,
    investigate,
    method_identity,
    verify_selection,
)
from galadril_vision.causal.study_evidence import study_summary

_LIMIT = 1_048_576
_KIND = "E2E_OBSERVATION"


@dataclass(frozen=True, slots=True, repr=False)
class Selection:
    """Retain the ordered scalar source and its one-to-one elapsed grid.

    Each local occurrence key binds its zero-based position as a big-endian
    u64 followed by the length-prefixed v1 roster entry. A future host must
    independently resolve and authorize every original root before review.
    """

    source: bytes
    plan: bytes
    archive: bytes
    roster: tuple[bytes, ...]
    ticks: tuple[int, ...]
    selection: tuple[bytes, ...]


class Offer:
    """Allow one in-process handoff. This provides no durable replay guard."""

    def __init__(self, selection: Selection) -> None:
        self._selection: Selection | None = selection
        self._lock = Lock()

    def take(self) -> Selection:
        """Return the private witness once, raising ValueError on reuse."""
        with self._lock:
            result = self._selection
            if result is None:
                raise ValueError("Selection already consumed")
            self._selection = None
            return result


@dataclass(frozen=True, slots=True, repr=False)
class _Grid:
    source: bytes
    roster: tuple[bytes, ...]
    ticks: tuple[int, ...]
    evidence: str
    positions: str


def _design(plan: Investigation, window: ObservationWindow) -> bytes:
    if (
        len(plan.graphs) != 1
        or plan.scales != (1,)
        or plan.previous_run is not None
        or plan.independent_units
        or plan.modifier is not None
        or plan.max_objects
        or plan.discovery_lag
        or plan.max_samples < len(window.observations)
        or (plan.treatment, plan.outcome) != ("x", "y")
        or tuple((v.name, v.feature, v.node, v.lag) for v in plan.variables)
        != tuple((k, f"{_KIND}.{k}", None, 0) for k in "zxy")
        or len(window.observations) != 30
        or window.bucket != timedelta(seconds=1)
        or window.relationships
    ):
        raise ValueError("Unsupported scalar profile")
    (graph,) = plan.graphs
    if (
        graph.name != "adjusted"
        or graph.latent
        or graph.status != "assumed"
        or tuple((e.source, e.target) for e in graph.edges)
        != (("z", "x"), ("z", "y"), ("x", "y"))
        or graph.assumptions
        != ("linear_additive", "independent_errors", "causal_sufficiency")
    ):
        raise ValueError("Unsupported graph profile")
    raw = plan.model_dump_json(warnings="error").encode()
    if (
        len(raw) > _LIMIT
        or Investigation.model_validate_json(raw, strict=True) != plan
    ):
        raise ValueError("Invalid protocol")
    return raw


def _project(window: ObservationWindow) -> _Grid:
    """Rebuild the v1 source and little-endian grid without Amarth or pandas."""
    # Subtraction with a shared tzinfo can preserve wall time across an
    # offset change. This profile accepts only zero-offset instants.
    if (
        window.start.utcoffset() != timedelta(0)
        or window.end.utcoffset() != timedelta(0)
        or any(
            row.observed_at.utcoffset() != timedelta(0)
            for row in window.observations
        )
    ):
        raise ValueError("Expected UTC boundaries and observations")
    source = bytearray(b"amarth.scalar.roster.v1\0")
    seen: set[str] = set()
    roster: list[bytes] = []
    ticks: list[int] = []
    values = bytearray()
    entity = window.observations[0].graph_node_id
    for index, row in enumerate(window.observations):
        if not entity.strip() or row.graph_node_id != entity:
            raise ValueError("Unexpected entity")
        key = row.observation_id
        if (
            not key.startswith("state:")
            or not key.endswith(":" + _KIND)
            or not key[6 : -(len(_KIND) + 1)].strip()
            or key in seen
        ):
            raise ValueError("Invalid or repeated identifier")
        seen.add(key)
        tick = (row.observed_at - window.start) // window.bucket
        if not window.start <= row.observed_at <= window.end or (
            ticks and tick <= ticks[-1]
        ):
            raise ValueError("Ambiguous or reordered bucket")
        ticks.append(tick)
        scalars = row.scalar_values
        if (
            row.observation_type != _KIND
            or row.embeddings
            or not {"z", "x", "y"} <= scalars.keys()
            or scalars.keys() - {"z", "x", "y", "confidence", "signal"}
        ):
            raise ValueError("Unsupported or incomplete scalar state")
        values.extend(
            struct.pack("<ddd", *(fsum((scalars[k],)) for k in "zxy"))
        )
        payload = json.dumps(
            (key, entity, row.observed_at.isoformat(), _KIND, scalars),
            sort_keys=True,
            allow_nan=False,
            separators=(",", ":"),
        ).encode()
        record = len(payload).to_bytes(8, "big") + payload
        if len(source) + len(record) > _LIMIT:
            raise ValueError("Oversized scalar roster")
        source.extend(record)
        roster.append(
            sha256(
                b"vision.scalar.occurrence.v1\0"
                + index.to_bytes(8, "big")
                + record
            ).digest()
        )
    if len(set(roster)) != len(roster) or bytes(32) in roster:
        raise ValueError("Ambiguous occurrence key")
    elapsed = b"".join(struct.pack("<q", tick) for tick in ticks)
    return _Grid(
        bytes(source),
        tuple(roster),
        tuple(ticks),
        sha256(elapsed + values).hexdigest(),
        sha256(elapsed).hexdigest(),
    )


def produce(plan: Investigation, window: ObservationWindow) -> Offer:
    """Fit once, preserve all Vision checks and reconcile the actual report.

    Accept one complete ordered state per occupied tick of the adjusted
    profile with UTC boundaries and observations. Selection equals the
    complete roster only after ruling out lag,
    merging, truncation, omitted values and a changed schedule. This checks
    the declared selection without observing an estimator's internal reads.

    Raises:
        ValueError: Unsupported profile or inconsistent selection.
        GolDenied: Vision rejects the native report or its provenance.
        CausalJobError: The native report exceeds the evidence budget.
    """
    design = _design(plan, window)
    expected = _project(window)
    source = source_digest(window)
    if sha256(expected.source).hexdigest() != source:
        raise ValueError("Scalar roster encoding mismatch")
    result = investigate(plan, window)
    summary = study_summary(result, plan, window, source, None)
    document = summary["investigation"]
    if not isinstance(document, str):
        raise ValueError("Missing report")
    archive = document.encode()
    report = Report.model_validate_json(archive, strict=True)
    (proposal,) = report.dossier.proposals
    if (
        report.plan.model_dump_json(warnings="error").encode() != design
        or report.dossier.source != source
        or _project(window) != expected
        or report.evidence != expected.evidence
        or proposal.cohort.positions != expected.positions
        or proposal.cohort.samples != len(expected.roster)
    ):
        raise ValueError("Changed independent selection")
    return Offer(
        Selection(
            expected.source,
            design,
            archive,
            expected.roster,
            expected.ticks,
            expected.roster,
        )
    )


def _read_prior(document: object) -> tuple[Report, bytes]:
    """Accept only the bounded, exact serialization issued by Vision."""
    if type(document) is not str or not document or len(document) > _LIMIT:
        raise ValueError("Invalid study archive")
    try:
        archive = document.encode()
        if len(archive) > _LIMIT:
            raise ValueError("Oversized study archive")
        report = Report.model_validate_json(archive, strict=True)
    except ValueError:
        raise ValueError("Invalid study archive") from None
    if report.model_dump_json(warnings="error") != document:
        raise ValueError("Noncanonical study archive")
    return report, archive


def _centered(window: ObservationWindow, field: str) -> tuple[Fraction, ...]:
    values = tuple(
        Fraction(row.scalar_values[field]) for row in window.observations
    )
    mean = sum(values, Fraction(0)) / len(values)
    return tuple(value - mean for value in values)


def _dot(left: tuple[Fraction, ...], right: tuple[Fraction, ...]) -> Fraction:
    return sum((x * y for x, y in zip(left, right, strict=True)), Fraction(0))


def _residual(
    values: tuple[Fraction, ...], adjustment: tuple[Fraction, ...]
) -> tuple[Fraction, ...]:
    scale = _dot(adjustment, adjustment)
    if not scale:
        raise ValueError("Singular adjusted contrast")
    slope = _dot(values, adjustment) / scale
    return tuple(
        value - slope * z for value, z in zip(values, adjustment, strict=True)
    )


def _adjusted(plan: Investigation, window: ObservationWindow) -> float:
    """Check the Frisch-Waugh-Lovell contrast on exact binary inputs.

    This graph has one measured confounder z and no mediator. After removing
    the intercept and z, the residual slope times the declared treatment
    change equals the fitted additive total. This checks only that point.
    """
    z = _centered(window, "z")
    x = _residual(_centered(window, "x"), z)
    y = _residual(_centered(window, "y"), z)
    support = _dot(x, x)
    if not support:
        raise ValueError("Singular adjusted contrast")
    delta = Fraction(plan.intervention) - Fraction(plan.control)
    try:
        return float(delta * _dot(x, y) / support)
    except OverflowError:
        raise ValueError("Unrepresentable adjusted contrast") from None


def _verify_point(report: Report, window: ObservationWindow) -> None:
    """Check the structural total and the DoWhy diagnostic against one point."""
    (proposal,) = report.dossier.proposals
    (verdict,) = proposal.verdicts
    if verdict.estimation != "estimated":
        raise ValueError("No estimated adjusted contrast")
    expected = _adjusted(report.plan, window)
    for kind in ("total", "robustness"):
        claims = [
            report.records[i]
            for i in verdict.records
            if report.records[i].kind == kind
        ]
        if len(claims) != 1:
            raise ValueError("Missing or repeated adjusted contrast")
        (claim,) = claims
        if (
            (claim.source, claim.target) != ("x", "y")
            or claim.value is None
            or not isclose(claim.value, expected, rel_tol=1e-12, abs_tol=1e-10)
        ):
            raise ValueError("Inconsistent adjusted contrast")


def replay(
    plan: Investigation, window: ObservationWindow, document: str
) -> Selection:
    """Reproduce a prior Vision study from independently admitted inputs.

    The caller must authorize the original document, plan and window together.
    Use the current single-scale scalar profile and native providers only.
    Demand byte equality for the entire report, including exploratory records
    and diagnostics. Numerical tolerance applies solely to the additional
    rational projection check. Different runtime or serialization versions
    may therefore cause a refusal. Repetition supplies no new causal evidence.

    Args:
        plan: Independently resolved original investigation.
        window: Admitted ordered observations including the original schedule.
        document: Exact original investigation JSON string.

    Returns:
        The validated selection retaining the original UTF-8 archive.

    Raises:
        ValueError: Invalid profile, unsupported estimate, changed selection,
            noncanonical archive or disagreement with either calculation.
        GolDenied: Vision rejects the recomputed report or its provenance.
        CausalJobError: The recomputed report exceeds the evidence budget.
    """
    design = _design(plan, window)
    prior, archive = _read_prior(document)
    if prior.plan.model_dump_json(
        warnings="error"
    ).encode() != design or prior.methods != method_identity(plan):
        raise ValueError("Historical study protocol mismatch")
    verify_selection(prior, window)
    result = produce(plan, window).take()
    if result.archive != archive:
        raise ValueError("Full provider replay differs from archive")
    _verify_point(prior, window)
    return replace(result, archive=archive)
