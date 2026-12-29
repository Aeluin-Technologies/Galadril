"""Networkless linker entry point with no generator, responses or truth."""

import os
import resource
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from time import perf_counter_ns

from pydantic import TypeAdapter
from science.cooperation.linker import decide, prepare
from science.cooperation.projection import Projected
from science.cooperation.seal import NAMES, Block
from science.files import exclusive_writer
from science.registers.flat import Flat, train_flat
from science.registers.provider import Provider, train
from science.registers.triad_reader import Evidence

_FRAME = TypeAdapter(Projected)
_RECEIPTS = TypeAdapter(dict[str, tuple[Evidence, ...]])


def _one(raw: bytes, model: Provider, flat: Flat, home: Path) -> Block:
    data = _FRAME.validate_json(raw, strict=True)
    if _FRAME.dump_json(data) != raw:
        raise ValueError("Invalid projected frame")
    source = sha256(raw).hexdigest()
    start = perf_counter_ns()
    try:
        frozen = prepare(data)
    except (OSError, ValueError, subprocess.SubprocessError):
        return Block(
            source,
            "0" * 64,
            "0" * 64,
            False,
            {},
            dict.fromkeys(NAMES, "context_error"),
            {"context": perf_counter_ns() - start},
        )
    context = perf_counter_ns() - start
    decisions = decide(frozen, model, flat)
    for name, wire in decisions.wires.items():
        with exclusive_writer(home / f"{source}-{name}.bin") as stream:
            stream.write(wire)
    with exclusive_writer(home / f"{source}.json") as stream:
        stream.write(_RECEIPTS.dump_json(decisions.evidence))
    return Block(
        source,
        frozen.roles,
        frozen.mandate.receipt,
        frozen.rosters["challenge"] != frozen.rosters["AGE"],
        decisions.scores,
        decisions.refusals,
        {"context": context, **decisions.cost_ns},
    )


def main() -> None:
    """Consume only bounded comparison frames and emit sealed private evidence."""
    root = Path(os.environ["TEST_TMPDIR"]) / "blind"
    start = perf_counter_ns()
    model = train()
    flat = train_flat()
    training = perf_counter_ns() - start
    with exclusive_writer(root / "model.json") as output:
        output.write(model.artifact)
    with exclusive_writer(root / "flat.json") as output:
        output.write(TypeAdapter(Flat).dump_json(flat))
    with exclusive_writer(root / "decisions.jsonl") as stream:
        for i, row in enumerate(
            iter(lambda: sys.stdin.buffer.readline(65537), b"")
        ):
            if i >= 1000 or len(row) > 65536 or not row.endswith(b"\n"):
                raise ValueError("Unregistered allocation size")
            stream.write(_one(row[:-1], model, flat, root).serialize())
    children = resource.getrusage(resource.RUSAGE_CHILDREN)
    counters = {
        "elapsed_ns": perf_counter_ns() - start,
        "training_ns": training,
        "child_cpu_ns": int((children.ru_utime + children.ru_stime) * 1e9),
        "largest_child_rss_kib": children.ru_maxrss,
        "worker_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    }
    with exclusive_writer(root / "linking.json") as output:
        output.write(TypeAdapter(dict[str, int]).dump_json(counters))


if __name__ == "__main__":
    main()
