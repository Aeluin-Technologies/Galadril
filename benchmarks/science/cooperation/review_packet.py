"""Read one sealed public reassessment shard without selecting on grades."""

import json
from hashlib import sha256
from math import isclose
from typing import Annotated, Literal, TypeIs

from pydantic import BaseModel, ConfigDict, Field
from science.cooperation.seal import NAMES
from science.registers.decisions import choice, contrast

_COUNT = 200
_ARMS = frozenset(NAMES)
_COSTS = (_ARMS - {"exact"}) | {"context"}
_ROLES = sha256(b"0\t0\t1\t2\n1\t0\t1\t3\n").hexdigest()
_Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$", max_length=64)]
_Bit = Annotated[int, Field(ge=0, le=1)]
_Audit = Annotated[int, Field(ge=0, le=32)]
_Probability = Annotated[float, Field(ge=0, le=1)]
_Clock = Annotated[int, Field(ge=0, le=300_000_000_000)]
_Cost = Annotated[int, Field(ge=0, le=1_800_000_000_000)]
_Profile = Literal["stable", "stale", "comparable", "near_exact", "ambiguous"]


class _Record(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        frozen=True,
        allow_inf_nan=False,
        hide_input_in_errors=True,
    )


class Fit(_Record):
    """The Amarth and direct estimates or one supported abstention."""

    status: Literal["conditional", "no_overlap", "unresolved"]
    estimate: float | None
    direct: float | None
    amarth_ns: _Clock
    direct_ns: _Clock

    def verify(
        self, scores: tuple[float, ...], responses: tuple[float, ...]
    ) -> None:
        """Check both providers against each other and the 24 observations."""
        assigned = tuple(choice(p) for p in scores)
        estimate = contrast(assigned, responses)
        if estimate is None:
            self._verify_refusal(assigned)
        else:
            self._verify_estimate(estimate)

    def _verify_refusal(self, assigned: tuple[int | None, ...]) -> None:
        reason = "unresolved" if None in assigned else "no_overlap"
        if (
            self.status != reason
            or self.estimate is not None
            or self.direct is not None
            or self.amarth_ns
            or self.direct_ns
        ):
            raise ValueError("Invalid reassessment refusal")

    def _verify_estimate(self, estimate: float) -> None:
        if (
            self.status != "conditional"
            or self.estimate is None
            or self.direct is None
            or not isclose(self.estimate, estimate, rel_tol=0, abs_tol=1e-9)
            or not isclose(self.direct, estimate, rel_tol=0, abs_tol=1e-9)
            or not isclose(self.estimate, self.direct, rel_tol=0, abs_tol=1e-9)
            or self.amarth_ns + self.direct_ns > 300_000_000_000
        ):
            raise ValueError("Inconsistent reassessment estimate")


class Review(_Record):
    """Decision-side evidence without assignments, effects or profile."""

    source: _Digest
    mandate: _Digest
    history: _Digest
    challenged: bool
    layout: _Bit
    audits: tuple[_Audit, _Audit]
    responses: Annotated[tuple[float, ...], Field(min_length=24, max_length=24)]
    scores: dict[
        str,
        Annotated[
            tuple[_Probability, ...], Field(min_length=24, max_length=24)
        ],
    ]
    results: dict[str, Fit]
    costs: dict[str, _Cost]

    def verify(self) -> None:
        """Require complete provider inputs and check both public receipts."""
        left, right = self.audits
        history = (
            b"galadril/audit/v1\0"
            + (1).to_bytes(8, "big")
            + b"left\0"
            + bytes([left])
            + b"right\0"
            + bytes([right])
        )
        if (
            self.mandate != _ROLES
            or self.history != sha256(history).hexdigest()
            or self.scores.keys() != _ARMS
            or self.results.keys() != _ARMS
            or self.costs.keys() != _COSTS
            or self.scores["matched"] != self.scores["AGE"]
        ):
            raise ValueError("Invalid reassessment receipts or arm set")
        for arm in NAMES:
            self.results[arm].verify(self.scores[arm], self.responses)


class Grade(_Record):
    """Custodian-only truth for an already closed decision record."""

    source: _Digest
    effect: float
    assignments: Annotated[
        tuple[_Bit, ...], Field(min_length=24, max_length=24)
    ]
    profile: _Profile
    trial: _Digest


def _lines(raw: bytes, limit: int) -> list[bytes]:
    if (
        type(raw) is not bytes
        or len(raw) > _COUNT * limit
        or not raw.endswith(b"\n")
        or raw.count(b"\n") != _COUNT
    ):
        raise ValueError("Invalid reassessment shard framing")
    lines = raw[:-1].split(b"\n")
    if any(not line or len(line) >= limit for line in lines):
        raise ValueError("Invalid reassessment record size")
    return lines


def _array(value: object) -> TypeIs[list[object]]:
    return isinstance(value, list)


def _object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    # Arrays are direct object members in both schemas. Preserve the type
    # of each element while freezing only the JSON container.
    return {k: tuple(v) if _array(v) else v for k, v in pairs}


def _read[T: _Record](kind: type[T], raw: bytes) -> T:
    # Match the producer's binary64 decoder and reject even identical
    # duplicate JSON keys by requiring the exact compact serialization.
    try:
        record = kind.model_validate(
            json.loads(raw, object_pairs_hook=_object), strict=True
        )
        encoded = json.dumps(
            record.model_dump(), allow_nan=False, separators=(",", ":")
        ).encode()
    except (ValueError, RecursionError, OverflowError) as error:
        raise ValueError("Invalid reassessment record") from error
    if encoded != raw:
        raise ValueError("Noncanonical reassessment record")
    return record


def read_packet(
    reviews: bytes, grades: bytes
) -> tuple[tuple[Review, Grade], ...]:
    """Bind all 200 sealed decisions to distinct, ordered grading records.

    Validate decisions using only their own inputs. The caller must verify
    the manifest and inter-shard uniqueness and give only Review to a policy.

    Raises:
        ValueError: A row, result, refusal or cohort binding is invalid.
    """
    lines = _lines(reviews, 16_384)
    truth = _lines(grades, 1_024)
    records: list[tuple[Review, Grade]] = []
    sources: set[str] = set()
    trials: set[str] = set()
    for left, right in zip(lines, truth, strict=True):
        review = _read(Review, left)
        try:
            review.verify()
        except OverflowError as error:
            raise ValueError("Invalid reassessment arithmetic") from error
        grade = _read(Grade, right)
        if (
            review.source != grade.source
            or review.source in sources
            or grade.trial in trials
            or grade.effect not in (-1.0, 0.0, 1.0)
        ):
            raise ValueError("Invalid reassessment pairing or truth")
        sources.add(review.source)
        trials.add(grade.trial)
        records.append((review, grade))
    return tuple(records)
