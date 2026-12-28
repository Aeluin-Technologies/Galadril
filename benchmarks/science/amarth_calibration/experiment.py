"""Deterministic randomized SCM generator and paired estimator replay."""

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from time import perf_counter_ns
from typing import Protocol, runtime_checkable

import numpy as np
import pandas as pd
from amarth.estimation.heterogeneous import UnsupportedTreatmentContrast
from pydantic import BaseModel, ConfigDict

from science.amarth_calibration.providers import Prediction, adapter, direct
from science.amarth_calibration.scoring import Attempt, Estimate, grade

MANIFEST = Path("benchmarks/science/amarth_calibration/protocol.json")
DIGEST = "dd7c6d2eaf3804f85d619250c995fa627df9889b92a30c59a0f34c2fc4847fd7"
SUPPLEMENT = MANIFEST.with_name("intervals.json")
SUPPLEMENT_DIGEST = (
    "24ba61acb868f5378091d759c5d235d86e1a888a1956dee75950c15c75fd4c90"
)
INTERVAL_PROFILE = "linear-dml-randomized-intervals-v2"


@runtime_checkable
class _Versioned(Protocol):
    __version__: str


class ProtocolV1(BaseModel):
    """Frozen synthetic design with independent replay and calibration streams."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    profile: str
    historical_base: str
    master: int
    family: int
    samples: int
    score_samples: int
    surfaces: tuple[str, str]
    replicates: dict[str, int]
    split: dict[str, int]
    purposes: dict[str, int]
    versions: dict[str, str]
    fit: dict[str, float]
    alpha: float
    comparison_absolute_tolerance: float
    rmse_ratio: float
    bootstrap_draws: int

    def rng(
        self, phase: str, surface: str, replicate: int, purpose: str
    ) -> np.random.Generator:
        """Bind random streams independently of execution order."""
        sequence = np.random.SeedSequence(
            (
                self.master,
                self.family,
                self.surfaces.index(surface),
                self.split[phase],
                replicate,
                self.purposes[purpose],
            )
        )
        return np.random.Generator(np.random.PCG64(sequence))


class Supplement(BaseModel):
    """The registered extension can replace only stream IDs and study metadata."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    profile: str
    historical_base: str
    parent_sha256: str
    split: dict[str, int]
    interval_design: str
    interval_modifiers: tuple[float, float]


def load(*, intervals: bool = False) -> ProtocolV1:
    """Refuse a different manifest or dependency drift before generating data."""
    raw = MANIFEST.read_bytes()
    if sha256(raw).hexdigest() != DIGEST:
        raise ValueError("Unregistered calibration design")
    design = ProtocolV1.model_validate_json(raw)
    for name, version in design.versions.items():
        package = import_module("sklearn" if name == "scikit-learn" else name)
        if (
            not isinstance(package, _Versioned)
            or package.__version__ != version
        ):
            raise ValueError(f"Unregistered version of {name}")
    if not intervals:
        return design
    supplement = SUPPLEMENT.read_bytes()
    if sha256(supplement).hexdigest() != SUPPLEMENT_DIGEST:
        raise ValueError("Unregistered interval study")
    extension = Supplement.model_validate_json(supplement)
    if (
        extension.parent_sha256 != DIGEST
        or extension.profile != INTERVAL_PROFILE
        or extension.interval_modifiers != (-0.5, 0.5)
        or extension.interval_design != "randomized_binary"
        or extension.split != {"replay": 3, "calibration": 4}
    ):
        raise ValueError("Incompatible interval study")
    return design.model_copy(
        update={
            "profile": extension.profile,
            "historical_base": extension.historical_base,
            "split": extension.split,
        }
    )


@dataclass(frozen=True, kw_only=True)
class Trial:
    """One paired observation archived even after failure or refusal."""

    index: int
    inputs_sha256: str
    treated: int
    truth_mean: float
    adapter_first: bool
    generation_ns: int
    grading_ns: int
    amarth: Attempt
    official: Attempt
    maximum_delta: float | None
    p_availability_changed: bool
    interval_delta: float | None = None


@dataclass(frozen=True, kw_only=True)
class _Fit:
    ns: int
    copy_ns: int
    prediction: Prediction | None = None
    refusal: str | None = None
    error: str | None = None


def _fit(
    provider: Callable[[pd.DataFrame, list[float]], Prediction | None],
    frame: pd.DataFrame,
    x: list[float],
) -> _Fit:
    start = perf_counter_ns()
    copied = frame.copy(deep=True)
    modifiers = x.copy()
    copy_ns = perf_counter_ns() - start
    try:
        prediction = provider(copied, modifiers)
    except UnsupportedTreatmentContrast as exc:
        return _Fit(
            ns=perf_counter_ns() - start, copy_ns=copy_ns, refusal=exc.reason
        )
    except Exception as exc:
        # Keep every provider error in its own denominator and fail after archival.
        return _Fit(
            ns=perf_counter_ns() - start,
            copy_ns=copy_ns,
            error=type(exc).__name__,
        )
    return _Fit(
        ns=perf_counter_ns() - start,
        copy_ns=copy_ns,
        prediction=prediction,
        # The adapter also returns None for a caught DoWhy ValueError.
        error="missing_estimate" if prediction is None else None,
    )


def interval_error(left: Estimate, right: Estimate) -> float | None:
    """Require all three pairs, even when both providers lack the same field."""
    maximum = 0.0
    for a, b in (
        (left.interval, right.interval),
        (left.low, right.low),
        (left.high, right.high),
    ):
        if a is None or b is None:
            return None
        maximum = max(maximum, abs(a[0] - b[0]), abs(a[1] - b[1]))
    return maximum


def _difference(left: Prediction, right: Prediction) -> float:
    a, b = left.estimate, right.estimate
    delta = max(
        abs(first - second)
        for first, second in zip(left.effects, right.effects, strict=True)
    )
    if a.p is not None and b.p is not None:
        delta = max(delta, abs(a.p - b.p))
    return max(delta, abs(a.mean - b.mean), abs(a.slope - b.slope))


def run_trial(
    design: ProtocolV1, phase: str, surface: str, index: int
) -> Trial:
    """Withhold structural truth until both independent provider calls finish."""
    start = perf_counter_ns()
    linear = surface == "linear"
    rng = design.rng(phase, surface, index, "design")
    x = rng.uniform(-1, 1, design.samples)
    w = rng.uniform(-1, 1, design.samples)
    t = rng.binomial(1, 0.5, design.samples)
    u = rng.standard_normal(design.samples)
    y = x + w + x * w + t * (1 + x) * float(linear) + u
    frame = pd.DataFrame({"X": x, "W": w, "T": t, "Y": y})
    test = design.rng(phase, surface, index, "evaluation").uniform(
        -1, 1, design.score_samples
    )
    digest = sha256(frame.to_numpy(dtype="<f8").tobytes())
    digest.update(test.astype("<f8").tobytes())
    held_out = [float(test.item(i)) for i in range(test.size)]
    prepared = perf_counter_ns()
    first = index % 2 == 0
    intervals = design.profile == INTERVAL_PROFILE
    provider = partial(adapter, intervals=True) if intervals else adapter
    if first:
        a = _fit(provider, frame, held_out)
        b = _fit(direct, frame, held_out)
    else:
        b = _fit(direct, frame, held_out)
        a = _fit(provider, frame, held_out)
    fitted = perf_counter_ns()
    center = float(x.mean())

    def assess(fit: _Fit) -> Attempt:
        if fit.prediction is None:
            return Attempt(
                ns=fit.ns,
                copy_ns=fit.copy_ns,
                refusal=fit.refusal,
                error=fit.error,
            )
        score = grade(
            fit.prediction.estimate,
            fit.prediction.effects,
            x=held_out,
            center=center,
            linear=linear,
        )
        return Attempt(
            ns=fit.ns,
            copy_ns=fit.copy_ns,
            call_ns=fit.prediction.call_ns,
            extraction_ns=fit.prediction.extraction_ns,
            score=score,
        )

    amarth, official = assess(a), assess(b)
    delta = None
    interval_delta = None
    changed = (
        amarth.score is not None and amarth.score.estimate.p is not None
    ) != (official.score is not None and official.score.estimate.p is not None)
    if a.prediction is not None and b.prediction is not None:
        delta = _difference(a.prediction, b.prediction)
        if intervals:
            interval_delta = interval_error(
                a.prediction.estimate, b.prediction.estimate
            )
    return Trial(
        index=index,
        inputs_sha256=digest.hexdigest(),
        treated=int(t.sum()),
        truth_mean=(1 + center) * float(linear),
        adapter_first=first,
        generation_ns=prepared - start,
        grading_ns=perf_counter_ns() - fitted,
        amarth=amarth,
        official=official,
        maximum_delta=delta,
        p_availability_changed=changed,
        interval_delta=interval_delta,
    )
