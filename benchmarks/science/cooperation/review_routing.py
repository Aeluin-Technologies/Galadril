"""Frozen source-side calibration and selective replay for public panels."""

import json
from dataclasses import asdict, dataclass
from hashlib import sha256
from math import isclose
from statistics import fmean
from zlib import decompressobj
from zlib import error as ZlibError

from amarth.reassessment.authority import Action, Evidence, Scope
from amarth.reassessment.calibration import (
    Calibration,
    Method,
    Observation,
    calibrate,
)
from amarth.reassessment.selection import Analysis, Basis, investigate
from pydantic import BaseModel, ConfigDict, TypeAdapter
from science.cooperation.review_packet import Grade, Review, read_packet
from science.cooperation.seal import NAMES
from science.cooperation.statistics.quality import Record
from science.registers.decisions import choice
from science.registers.estimation import fit

type Pair = tuple[Review, Grade]
_BASE = Method("A", 0)
_METHODS = tuple(
    Method(
        name,
        {"challenge": 3, "challengeL": 4, "exact": 3}.get(name, len(name) - 1),
    )
    for name in NAMES
    if name not in ("A", "matched")
)
_DOMAIN = sha256(
    b"amarth/reassessment/v1/slip/validation/dowhy-0.14"
).hexdigest()
_TEMPLATE = Scope("public-fixture", "calibration", "allocation-ate", 1, _DOMAIN)


class _Contrast(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    snapshot: str
    supported: bool
    gains: list[list[float]]
    shifted_schema: bool

    def observation(self) -> Observation:
        """Check arity and bounds without changing the paired gain order."""
        if any(len(pair) != 2 for pair in self.gains):
            raise ValueError("Unexpected calibration gain shape")
        return Observation(
            self.snapshot,
            self.supported,
            tuple((x, y) for x, y in self.gains),
            self.shifted_schema,
        )


_OBSERVATIONS = TypeAdapter(list[_Contrast])
_LIMIT = 40 * 1024**2


def _unpack(raw: bytes) -> bytes:
    """Check integrity and refuse trailing, truncated or oversized payloads."""
    body = raw[32:]
    if sha256(body).digest() != raw[:32]:
        raise ValueError("Corrupt transfer")
    stream = decompressobj()
    try:
        content = stream.decompress(body, _LIMIT + 1)
    except ZlibError as error:
        raise ValueError("Invalid compression") from error
    if (
        len(content) > _LIMIT
        or not stream.eof
        or stream.unused_data
        or content.count(b"\0") > 17
    ):
        raise ValueError("Incomplete or oversized review transfer")
    return content


def decode(raw: bytes, phase: str) -> tuple[tuple[Pair, ...], bytes | None]:
    """Check the bounded transfer after custody verifies all remote digests.

    The caller pins bytes to signed invocations. A self-contained digest
    detects corruption but does not authenticate any run.

    Raises:
        ValueError: Invalid framing, committed observations or roster.
    """
    if phase not in ("calibrate", "evaluate") or len(raw) > _LIMIT:
        raise ValueError("Invalid transfer")
    content = _unpack(raw)
    fields = content.split(b"\0")
    count = 17 if phase == "calibrate" else 18
    if len(fields) != count or fields[0] != phase.encode():
        raise ValueError("Wrong reassessment stage")
    pairs = tuple(
        pair
        for i in range(1, 17, 2)
        for pair in read_packet(fields[i], fields[i + 1])
    )
    if (
        len({r.source for r, _ in pairs}) != 1600
        or len({g.trial for _, g in pairs}) != 1600
    ):
        raise ValueError("Repeated source or trial")
    return pairs, fields[17] if phase == "evaluate" else None


def records(panel: Review, grade: Grade) -> dict[str, Record]:
    """Grade all frozen alternatives, retaining missing effects with loss one."""
    if panel.source != grade.source:
        raise ValueError("Unpaired source")
    result: dict[str, Record] = {}
    for arm in NAMES:
        entry = panel.results[arm]
        point = entry.estimate
        loss = (
            1.0 if point is None else min(1.0, abs(point - grade.effect)) ** 2
        )
        result[arm] = Record(
            grade.effect,
            grade.assignments,
            point,
            panel.scores[arm],
            entry.status,
            loss,
        )
    return result


def _brier(row: Record) -> float:
    if row.scores is None:
        raise ValueError("Missing complete identity scores")
    return fmean(
        (x - y) ** 2 for x, y in zip(row.scores, row.assignments, strict=True)
    )


def observations(pairs: tuple[Pair, ...]) -> bytes:
    """Commit one gain pair per rule, including the fallback, per environment."""
    values: list[Observation] = []
    for panel, grade in pairs:
        rows = records(panel, grade)
        first = rows["A"]
        original = _brier(first)
        gains: list[tuple[float, float]] = []
        for method in _METHODS:
            row = rows[method.name]
            gains.append(
                (0.0, 0.0)
                if row.estimate is None
                else (first.loss - row.loss, original - _brier(row))
            )
        values.append(
            Observation(
                panel.source,
                first.estimate is not None,
                tuple(gains),
                bool(panel.layout),
            )
        )
    return _encode(tuple(values))


def _encode(values: tuple[Observation, ...]) -> bytes:
    return json.dumps(
        [asdict(v) for v in values], allow_nan=False, separators=(",", ":")
    ).encode()


def qualify(raw: bytes, *, expected: int = 1600) -> Calibration:
    """Reconstruct the exact precommitted rule from calibration contrasts only."""
    data = tuple(
        row.observation()
        for row in _OBSERVATIONS.validate_python(json.loads(raw), strict=True)
    )
    if len(data) != expected or _encode(data) != raw:
        raise ValueError("Unexpected calibration roster")
    return calibrate(_TEMPLATE, _DOMAIN, _BASE, _METHODS, data)


def describe(policy: Calibration, raw: bytes) -> bytes:
    """Return canonical method margins and the calibration input commitment."""
    return json.dumps(
        {
            "design": policy.domain,
            "observations": sha256(raw).hexdigest(),
            "certificates": [asdict(c) for c in policy.certificates],
        },
        sort_keys=True,
        allow_nan=False,
    ).encode()


@dataclass(frozen=True, slots=True)
class Trace:
    """One realized path, including every provider and method call."""

    source: str
    calls: tuple[str, ...]
    selected: str
    state: str
    charged: int
    adapter_ns: int
    direct_ns: int
    initial: str
    supplemental: str | None


class _Reader:
    """Synthetic authority. The isolated estimator receives one roster at a time."""

    def __init__(self, panel: Review) -> None:
        self.panel = panel
        self.scope = Scope(
            _TEMPLATE.tenant, panel.source, _TEMPLATE.estimand, 1, panel.source
        )
        self.calls: list[str] = []
        self.adapter_ns = 0
        self.direct_ns = 0

    def permits(self, scope: Scope, method: str, action: Action) -> bool:
        return (
            scope == self.scope
            and method in NAMES
            and action in (Action.READ, Action.RELEASE)
        )

    def admissible(self, scope: Scope, method: Method) -> bool:
        return scope == self.scope and method in (_BASE, *_METHODS)

    def withdrawn(self, evidence: Evidence) -> bool:
        return evidence.scope != self.scope

    def independent(self, first: Evidence, second: Evidence) -> bool:
        return False

    def examine(self, initial: Analysis, review: Analysis) -> Basis:
        # The custodian already checked both role and historical receipts.
        # The response, graph and adjustment set never vary by measurement.
        if initial.evidence.roots != review.evidence.roots:
            return Basis.DISPUTED
        if initial.measurement == review.measurement:
            return Basis.COMPARABLE
        return Basis.REVISED_MEASUREMENT

    def analyze(self, scope: Scope, method: Method) -> Analysis:
        if len(self.calls) >= 2 or (not self.calls) != (method == _BASE):
            raise ValueError("Reordered or repeated analysis")
        arm = method.name
        self.calls.append(arm)
        scores = self.panel.scores[arm]
        trial = fit(tuple(choice(p) for p in scores), self.panel.responses)
        self.adapter_ns += trial.adapter_ns
        self.direct_ns += trial.direct_ns
        stored = self.panel.results[arm]
        if (
            stored.status != trial.status
            or (stored.estimate is None) != (trial.amarth is None)
            or (
                stored.estimate is not None
                and trial.amarth is not None
                and not isclose(
                    stored.estimate, trial.amarth, abs_tol=1e-9, rel_tol=0
                )
            )
        ):
            raise ValueError("Lazy fit disagrees with sealed comparator")
        measurement = sha256(json.dumps(scores).encode()).hexdigest()
        evidence = Evidence(
            scope,
            arm,
            sha256(
                json.dumps(
                    [
                        self.panel.source,
                        self.panel.mandate,
                        self.panel.history,
                        arm,
                        measurement,
                        self.panel.responses,
                        stored.estimate,
                    ]
                ).encode()
            ).hexdigest(),
            frozenset({self.panel.source}),
            frozenset(),
        )
        return Analysis(
            evidence,
            stored.estimate,
            None,
            bool(self.panel.layout),
            measurement,
        )


def replay(panel: Review, policy: Calibration) -> Trace:
    """Refit A and just the requested supplement without receiving a grade.

    Raises:
        ValueError: A repeated environment, disputed premise, failed refit or
            mismatch with the registered fallback invalidates this experiment.
    """
    if panel.source in policy.snapshots:
        raise ValueError("Calibration environment in evaluation")
    reader = _Reader(panel)
    run = investigate(reader.scope, _BASE, reader, reader, policy, _DOMAIN, 4)
    if run.final is None or run.corroborated:
        raise ValueError("Unexpected disposition for shared-source evidence")
    last = reader.calls[-1]
    expected = "A" if panel.results[last].estimate is None else last
    final = run.final.evidence.method
    if (
        panel.scores[final] != panel.scores[expected]
        or panel.results[final].estimate != panel.results[expected].estimate
    ):
        raise ValueError("Policy deviated from calibrated fallback")
    return Trace(
        panel.source,
        tuple(reader.calls),
        final,
        run.disposition.value,
        run.charged,
        reader.adapter_ns,
        reader.direct_ns,
        run.initial.evidence.digest,
        run.review.evidence.digest if run.review else None,
    )
