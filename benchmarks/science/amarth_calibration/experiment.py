"""Deterministic randomized SCM generator and paired estimator replay."""

from collections.abc import Callable
from dataclasses import dataclass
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
from science.amarth_calibration.scoring import Attempt, grade

MANIFEST = Path("benchmarks/science/amarth_calibration/protocol.json")
DIGEST = "dd7c6d2eaf3804f85d619250c995fa627df9889b92a30c59a0f34c2fc4847fd7"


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


def load() -> ProtocolV1:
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
    return design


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
    if first:
        a = _fit(adapter, frame, held_out)
        b = _fit(direct, frame, held_out)
    else:
        b = _fit(direct, frame, held_out)
        a = _fit(adapter, frame, held_out)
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
    changed = (
        amarth.score is not None and amarth.score.estimate.p is not None
    ) != (official.score is not None and official.score.estimate.p is not None)
    if a.prediction is not None and b.prediction is not None:
        delta = _difference(a.prediction, b.prediction)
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
    )
