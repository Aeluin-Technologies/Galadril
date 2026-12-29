"""Score a single masked 1,000-environment batch on a Linux benchmark worker."""

import json
import resource
import signal
from dataclasses import dataclass
from hashlib import sha256
from importlib import import_module
from importlib.metadata import version
from itertools import product
from math import isclose
from pathlib import Path
from time import perf_counter_ns, process_time_ns
from typing import Protocol, runtime_checkable

from pydantic import TypeAdapter
from science.cooperation.adapt_input import RECORD_BYTES, Frame, decode
from science.cooperation.adapt_link import Scored, score
from science.evidence import publish
from science.registers.flat import Flat, train_flat
from science.registers.provider import Fittable, Predictor, array_values, train
from science.registers.triads import training_panel

_COUNT = 1000
_BYTES = RECORD_BYTES * _COUNT
_ENVELOPE = 64 + 1 + 2 * _BYTES + 1
_COLUMNS = (0, 1, 3, 4, 6, 7)


@dataclass(frozen=True, slots=True)
class Measurement:
    """One verified readout with scoring wall time and process plus child CPU."""

    uid: str
    scored: Scored
    cpu_ns: int
    elapsed_ns: int


_ROW = TypeAdapter(Measurement)


def envelope(raw: bytes) -> tuple[Frame, ...]:
    """Accept only a complete canonical lowercase envelope with masked audits.

    The attached digest checks transport integrity. The custodian must verify
    the batch digest independently and enforce uniqueness across batches.

    Raises:
        ValueError: Invalid framing, digest, masking, identity or measurement.
    """
    if (
        type(raw) is not bytes
        or len(raw) != _ENVELOPE
        or raw[64] != 10
        or raw[-1] != 10
    ):
        raise ValueError("Invalid blind envelope")
    body = bytes.fromhex(raw[65:-1].decode("ascii"))
    if (
        len(body) != _BYTES
        or sha256(body).hexdigest().encode() != raw[:64]
        or body.hex().encode() != raw[65:-1]
    ):
        raise ValueError("Noncanonical or changed blind release")
    offsets = range(0, _BYTES, RECORD_BYTES)
    if any(body[start + 19 : start + 31] != bytes(12) for start in offsets):
        raise ValueError("Exposed audit orientation")
    if len({body[start : start + 16] for start in offsets}) != _COUNT:
        raise ValueError("Repeated environment identifier")
    return tuple(
        decode(body[start : start + RECORD_BYTES]) for start in offsets
    )


@runtime_checkable
class _Ensemble(Protocol):
    def HistGradientBoostingClassifier(
        self, *, random_state: int, early_stopping: bool
    ) -> object: ...


def restricted() -> tuple[float, ...]:
    """Fit the six-bit comparator on the same historical labels as train_flat.

    Retain cohort and region agreement for edges 01, 02 and 12 in that
    order. Return the positive-class probabilities for 000000 through 111111.

    Raises:
        ValueError: Unsupported classifier, axes or probability surface.
    """
    if version("scikit-learn") != "1.9.1":
        raise ValueError("Unsupported comparison model")
    library = import_module("sklearn.ensemble")
    if not isinstance(library, _Ensemble):
        raise TypeError("Missing ensemble provider")
    model = library.HistGradientBoostingClassifier(
        random_state=0, early_stopping=False
    )
    features, labels = training_panel()
    selected = [tuple(row[i] for i in _COLUMNS) for row in features]
    if (
        not isinstance(model, Fittable)
        or model.fit(selected, labels) is not model
        or not isinstance(model, Predictor)
    ):
        raise ValueError("Unavailable restricted fit")
    classes = TypeAdapter(list[int]).validate_python(
        array_values(model.classes_), strict=True
    )
    alphabet: tuple[int, ...] = (0, 1)
    patterns: list[tuple[int, ...]] = list(product(alphabet, repeat=6))
    probabilities = TypeAdapter(list[list[float]]).validate_python(
        array_values(model.predict_proba(patterns)), strict=True
    )
    if classes != [0, 1] or len(probabilities) != 64:
        raise ValueError("Unexpected restricted prediction axes")
    result: list[float] = []
    for p0, p1 in probabilities:
        if not (
            0 <= p0 <= 1
            and 0 <= p1 <= 1
            and isclose(p0 + p1, 1.0, rel_tol=0, abs_tol=1e-14)
        ):
            raise ValueError("Invalid restricted probabilities")
        result.append(p1)
    return tuple(result)


def _cpu_ns() -> int:
    children = resource.getrusage(resource.RUSAGE_CHILDREN)
    return process_time_ns() + round(
        (children.ru_utime + children.ru_stime) * 1_000_000_000
    )


def main() -> None:
    """Run one private Linux action, without retry or intermediate score release.

    Total CPU includes reaped children. Peak RSS is the larger of this process
    and its largest child, not a simultaneous process-tree memory measurement.
    The final costs record covers input, training, scoring and artifact writes
    through scored.jsonl. A failed action cannot qualify any partial outputs.

    Raises:
        OSError: An input, provider or private artifact could not be accessed.
        ValueError: A batch, fit, score or transfer failed verification.
        subprocess.SubprocessError: A required peer failed or exceeded its limit.
    """
    start = perf_counter_ns()
    initial = _cpu_ns()
    path = Path("benchmarks/science/cooperation/adapt_blind.input")
    with path.open("rb") as stream:
        raw = stream.read(_ENVELOPE + 1)
    frames = envelope(raw)
    training_start = perf_counter_ns()
    training_cpu = _cpu_ns()
    model = train()
    flat = train_flat()
    limited = restricted()
    training_ns = _cpu_ns() - training_cpu
    training_wall = perf_counter_ns() - training_start
    artifacts = {
        "model.json": model.artifact,
        "flat.json": TypeAdapter(Flat).dump_json(flat),
        "restricted.json": TypeAdapter(tuple[float, ...]).dump_json(limited),
    }
    rows = bytearray()
    for frame in frames:
        wall = perf_counter_ns()
        cpu = _cpu_ns()
        result = score(frame.projection, model, flat, limited)
        measurement = Measurement(
            frame.uid, result, _cpu_ns() - cpu, perf_counter_ns() - wall
        )
        rows.extend(_ROW.dump_json(measurement))
        rows.append(10)
    for name, data in artifacts.items():
        publish(name, data)
    publish("scored.jsonl", bytes(rows))
    own = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    child = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * 1024
    costs = {
        "sha256": raw[:64].decode("ascii"),
        "rows": len(frames),
        "models": {
            name: sha256(data).hexdigest() for name, data in artifacts.items()
        },
        "provider": "scikit-learn/1.9.1",
        "restricted_columns": _COLUMNS,
        "training_cpu_ns": training_ns,
        "training_elapsed_ns": training_wall,
        "worker_rss_bytes": own,
        "largest_child_rss_bytes": child,
        "rss_bytes": max(own, child),
        "cpu_ns": _cpu_ns() - initial,
        "elapsed_ns": perf_counter_ns() - start,
    }
    publish(
        "costs.json",
        json.dumps(costs, allow_nan=False, sort_keys=True).encode(),
    )


if __name__ == "__main__":
    signal.signal(signal.SIGALRM, signal.SIG_DFL)
    signal.alarm(1800)
    main()
