"""Full, implicit and oracle-fed source replay with independent prefix checks."""

import hashlib
import os
import time
from collections.abc import Iterable, Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from eskg.incrml.adaptive import IMAGE, Adaptive, choose, restore
from eskg.incrml.measure import Clock, Measurement
from eskg.incrml.replay import Change, apply_changes, compare, ordered


@dataclass(frozen=True, slots=True)
class Snapshot:
    """One validated source version. Keys identify records within the series."""

    version: int
    records: Mapping[bytes, bytes]


@dataclass(frozen=True, slots=True)
class Result:
    """Authenticated reference and observed costs for one publication step."""

    version: int
    snapshot: str
    changes: tuple[int, int, int]
    full: Measurement
    implicit: Measurement
    oracle_generation: Measurement
    explicit: Measurement
    adaptive: Adaptive
    publication_order: tuple[str, ...]
    restoration: Mapping[str, Measurement]


def match_sources(
    left: tuple[Snapshot, ...], right: tuple[Snapshot, ...], count: int
) -> tuple[Snapshot, ...]:
    """Accept only identical release positions and content on both arms."""
    ordered([row.version for row in left], count)
    if left != right:
        raise ValueError("Source versions disagree between ALL and CHANGE")
    return left


def _frame(value: bytes | None) -> bytes:
    if value is None:
        return b"\0"
    return b"\1" + len(value).to_bytes(4, "big") + value


def _publish(
    output: BinaryIO,
    version: int,
    changes: Sequence[Change],
    *,
    image: bool = False,
) -> int:
    offset = output.tell()
    output.write(
        version.to_bytes(4, "big")
        + (len(changes) | (IMAGE if image else 0)).to_bytes(8, "big")
    )
    for event in changes:
        output.write(
            _frame(event.key) + _frame(event.before) + _frame(event.after)
        )
    output.flush()
    os.fsync(output.fileno())
    return output.tell() - offset


def _oracle(
    prior: Mapping[bytes, bytes], current: Mapping[bytes, bytes]
) -> tuple[Change, ...]:
    edits = [Change(k, v, None) for k, v in prior.items() if k not in current]
    edits.extend(
        Change(k, prior.get(k), v)
        for k, v in current.items()
        if k not in prior or prior[k] != v
    )
    return tuple(sorted(edits, key=lambda e: e.key))


def schedule(version: int, trial: int) -> tuple[str, ...]:
    """Rotate a seeded per-position random order to balance four trial slots."""
    if trial not in range(4):
        raise ValueError("Invalid trial")
    methods = ("adaptive", "full", "explicit", "implicit")
    ranked = sorted(
        methods,
        key=lambda name: hashlib.sha256(
            f"incrml-v1/{version}/{name}".encode()
        ).digest(),
    )
    return tuple(ranked[trial:] + ranked[:trial])


def _commitment(row: Snapshot) -> str:
    digest = hashlib.sha256()
    for key, value in sorted(row.records.items()):
        if not key:
            raise ValueError("Empty observation identifier")
        digest.update(_frame(key) + _frame(value))
    return digest.hexdigest()


def _adaptive(
    retained: Mapping[bytes, bytes] | None,
    row: Snapshot,
    journal: BinaryIO,
    reader: BinaryIO,
    recovered: dict[bytes, bytes],
) -> tuple[Adaptive, dict[bytes, bytes]]:
    clock = Clock()
    start = time.monotonic_ns()
    cpu = time.process_time_ns()
    decision = choose(retained, row.records)
    select_cpu = time.process_time_ns() - cpu
    select_wall = time.monotonic_ns() - start
    size = _publish(journal, row.version, decision.edits, image=decision.image)
    publish = clock.finish(size)
    clock = Clock()
    recovered = restore(reader, row.version, recovered)
    recovery = clock.finish(0)
    if recovered != row.records or reader.tell() != journal.tell():
        raise ValueError("Adaptive journal restore diverged")
    return Adaptive(
        decision.image, select_wall, select_cpu, publish, recovery
    ), recovered


def replay(
    history: tuple[Snapshot, ...], root: Path, trial: int = 0
) -> tuple[Result, ...]:
    """Materialize every prefix, preserving equal releases and all tombstones.

    Explicit inputs are generated separately from adjacent reference states.
    Implicit detection operates only on the current snapshot and its own state.
    The input adapter must first check the expected release count and provenance.
    """
    ordered([row.version for row in history], len(history))
    return replay_stream(history, root, len(history), trial)


def replay_stream(
    history: Iterable[Snapshot], root: Path, count: int, trial: int = 0
) -> tuple[Result, ...]:
    """Consume only one new publication at a time after admitting its schedule."""
    first: int | None = None
    prior: Mapping[bytes, bytes] = {}
    inferred: dict[bytes, bytes] = {}
    applied: dict[bytes, bytes] = {}
    results: list[Result] = []
    with ExitStack() as stack:
        full, implicit, explicit = (
            stack.enter_context((root / name).open("xb"))
            for name in ("full.bin", "implicit.bin", "explicit.bin")
        )
        outputs = {"full": full, "implicit": implicit, "explicit": explicit}
        readers = {
            key: stack.enter_context((root / f"{key}.bin").open("rb"))
            for key in outputs
        }
        replayed: dict[str, dict[bytes, bytes]] = {key: {} for key in outputs}
        journal = stack.enter_context((root / "adaptive.bin").open("xb"))
        reader = stack.enter_context((root / "adaptive.bin").open("rb"))
        recovered: dict[bytes, bytes] = {}
        retained: Mapping[bytes, bytes] | None = None
        for row in history:
            if first is None:
                first = row.version
            if (
                first not in (0, 1)
                or len(results) >= count
                or row.version != first + len(results)
            ):
                raise ValueError("Invalid streamed release position")
            order = schedule(row.version, trial)
            adaptive = None
            costs: dict[str, Measurement] = {}
            restoration: dict[str, Measurement] = {}
            detected: tuple[Change, ...] = ()
            oracle: tuple[Change, ...] = ()
            for method in order:
                if method == "adaptive":
                    adaptive, recovered = _adaptive(
                        retained, row, journal, reader, recovered
                    )
                    retained = row.records
                elif method == "full":
                    clock = Clock()
                    image = tuple(
                        Change(k, None, v)
                        for k, v in sorted(row.records.items())
                    )
                    costs["full"] = clock.finish(
                        _publish(full, row.version, image)
                    )
                    del image
                elif method == "implicit":
                    clock = Clock()
                    detected = compare(inferred, row.records)
                    apply_changes(inferred, detected)
                    costs["implicit"] = clock.finish(
                        _publish(implicit, row.version, detected)
                    )
                elif method == "explicit":
                    clock = Clock()
                    oracle = _oracle(prior, row.records)
                    costs["generation"] = clock.finish(0)
                    clock = Clock()
                    apply_changes(applied, oracle)
                    costs["explicit"] = clock.finish(
                        _publish(explicit, row.version, oracle)
                    )
                else:
                    raise ValueError("Invalid publication method")
                if method in outputs:
                    clock = Clock()
                    replayed[method] = restore(
                        readers[method],
                        row.version,
                        replayed[method],
                        raw_image=method == "full",
                    )
                    restoration[method] = clock.finish(0)
                    if (
                        replayed[method] != row.records
                        or readers[method].tell() != outputs[method].tell()
                    ):
                        raise ValueError(
                            "Fixed-policy journal restore diverged"
                        )
            snapshot = _commitment(row)
            full_cost = costs["full"]
            implicit_cost = costs["implicit"]
            generation_cost = costs["generation"]
            explicit_cost = costs["explicit"]
            if adaptive is None:
                raise ValueError("Incomplete publication order")
            if (
                inferred != row.records
                or adaptive.publish.written
                != min(full_cost.written, implicit_cost.written)
                or applied != row.records
                or oracle != detected
            ):
                raise ValueError("Replay diverged from complete source")
            created = sum(item.before is None for item in oracle)
            deleted = sum(item.after is None for item in oracle)
            results.append(
                Result(
                    row.version,
                    snapshot,
                    (created, len(oracle) - created - deleted, deleted),
                    full_cost,
                    implicit_cost,
                    generation_cost,
                    explicit_cost,
                    adaptive,
                    order,
                    restoration,
                )
            )
            prior = row.records
    if not results or len(results) != count:
        raise ValueError("Incomplete streamed release history")
    return tuple(results)
