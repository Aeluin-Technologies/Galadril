"""Compare complete LI archive production on the frozen public projections."""

import json
import resource
from hashlib import sha256
from pathlib import Path
from time import perf_counter_ns

from eskg.capacity.resources import sample
from pydantic import TypeAdapter
from science.allocation.generator import generate
from science.cooperation.batching.watch import supervise
from science.cooperation.projection import Projected
from science.evidence import create, publish
from science.files import directory, regular_reader, worker_scratch

_EXPECTED = {
    "model.json": (
        258,
        "1eb4ad3d76d6dd0cb293e5d40f35cde919681a9ba2ea4207497a3fa521460956",
    ),
    "wires.bin": (
        53_522_621,
        "1a70729848c44f29f2c8b29e0aae2d57b570e4015c8c64f1dfee26386c16c9ba",
    ),
    "receipts.jsonl": (
        5_906_659,
        "8cab99feef172e0ff0bbe62c4e8206dc3a671dbecc0234e2890a17a7a216c72b",
    ),
}


def _verify(root: Path, baseline: Path) -> None:
    for name, (size, expected) in _EXPECTED.items():
        digest = sha256()
        with (
            regular_reader(root / name) as candidate,
            regular_reader(baseline / name) as original,
        ):
            remaining = size
            while remaining:
                chunk = candidate.read(min(remaining, 65536))
                if not chunk or chunk != original.read(len(chunk)):
                    raise ValueError(f"Different or missing {name}")
                remaining -= len(chunk)
                digest.update(chunk)
            if (
                candidate.read(1)
                or original.read(1)
                or digest.hexdigest() != expected
            ):
                raise ValueError(f"Changed pilot archive {name}")


def _child_cpu() -> int:
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return round((usage.ru_utime + usage.ru_stime) * 1e9)


def _execute(mode: str, root: Path, wire: bytes) -> dict[str, int]:
    root.mkdir(mode=0o700)
    worker = Path.cwd() / "benchmarks/science/cooperation/batching/worker"
    cpu = _child_cpu()
    start = perf_counter_ns()
    with directory(root) as descriptor:
        supervise(
            [str(worker), mode],
            wire=wire,
            descriptor=descriptor,
            env={
                "GALADRIL_WORKER_FD": str(descriptor),
                "TEST_TMPDIR": str(root),
                "TMPDIR": str(root),
                "PATH": "/usr/bin:/bin",
                "LC_ALL": "C.UTF-8",
                "OPENBLAS_NUM_THREADS": "1",
                "MKL_NUM_THREADS": "1",
                "OMP_NUM_THREADS": "1",
            },
        )
    elapsed = perf_counter_ns() - start
    return {"wall_ns": elapsed, "total_child_cpu_ns": _child_cpu() - cpu}


def _main() -> None:
    frame = TypeAdapter(Projected)
    wire = b"".join(
        frame.dump_json(
            Projected.blind(
                generate(
                    b"public development tests only!!!", "development", i
                ).visible
            )
        )
        + b"\n"
        for i in range(100)
    )
    publish("worker.json", json.dumps(sample(), sort_keys=True).encode())
    with worker_scratch() as home:
        baseline = Path(home) / "single"
        for mode in ("single", "grouped", "concurrent"):
            root = Path(home) / mode
            began = perf_counter_ns()
            initial_cpu = _child_cpu()
            try:
                costs = _execute(mode, root, wire)
                start = perf_counter_ns()
                _verify(root, baseline)
                costs["verify_ns"] = perf_counter_ns() - start
            except Exception as error:
                failure = {
                    "mode": mode,
                    "status": type(error).__name__,
                    "elapsed_ns": perf_counter_ns() - began,
                    "total_child_cpu_ns": _child_cpu() - initial_cpu,
                }
                publish(f"{mode}-failure.json", json.dumps(failure).encode())
                progress = root / "groups.jsonl"
                if progress.exists():
                    with regular_reader(progress) as journal:
                        publish(f"{mode}-groups.jsonl", journal.read(65536))
                raise
            publish(f"{mode}-outer.json", json.dumps(costs).encode())
            with regular_reader(root / "costs.json") as stream:
                raw = stream.read(65537)
                if not 0 < len(raw) <= 65536:
                    raise ValueError("Invalid measurement size")
                publish(f"{mode}.json", raw)
        publish("projected.jsonl", wire)
        for name in _EXPECTED:
            with (
                regular_reader(baseline / name) as source,
                create(name) as target,
            ):
                while block := source.read(65536):
                    target.write(block)


if __name__ == "__main__":
    _main()
