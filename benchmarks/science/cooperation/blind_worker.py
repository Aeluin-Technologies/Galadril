"""Run and independently check the pre-outcome linkage worker."""

import json
import subprocess
from hashlib import sha256
from pathlib import Path

from pydantic import TypeAdapter
from science.cooperation.axes import selectors
from science.cooperation.projection import Projected
from science.cooperation.replay_gate import Inspector
from science.cooperation.seal import Block, read_blocks
from science.evidence import create, publish
from science.files import directory, regular_reader, worker_scratch

_FRAME = TypeAdapter(Projected)


def _read(path: Path, limit: int) -> bytes:
    with regular_reader(path) as stream:
        raw = stream.read(limit + 1)
    if not raw or len(raw) > limit:
        raise ValueError("Invalid worker artifact size")
    return raw


type Choices = dict[str, tuple[float, ...]]


def _retain(
    home: Path, decisions: tuple[Block, ...], frames: tuple[bytes, ...]
) -> tuple[Choices, ...]:
    views: list[Choices] = []
    models: dict[str, bytes] = {}
    for name in ("model.json", "flat.json", "linking.json"):
        models[name] = _read(home / name, 65536)
        publish(name, models[name])
    inspector = Inspector.refit(models["model.json"], models["flat.json"])
    with create("wires.bin") as archive, create("receipts.jsonl") as entries:
        for block, frame in zip(decisions, frames, strict=True):
            if not block.scores:
                views.append({})
                continue
            digests: dict[str, str] = {}
            wires: dict[str, bytes] = {}
            for arm in ("AL", "AGL", "AEL", "AGEL", "challengeL"):
                if arm in block.refusals:
                    continue
                raw = _read(home / f"{block.source}-{arm}.bin", 24 * 66560)
                wires[arm] = raw
                archive.write(len(raw).to_bytes(4, "big") + raw)
                digests[arm] = sha256(raw).hexdigest()
            evidence = _read(home / f"{block.source}.json", 1024 * 1024)
            extra, common = inspector.inspect(
                _FRAME.validate_json(frame, strict=True), block, evidence, wires
            )
            views.append(selectors(block, extra, common))
            header = json.dumps([block.source, digests]).encode()
            entries.write(b"[" + header + b"," + evidence + b"]\n")

    return tuple(views)


def freeze_frames(
    frames: tuple[bytes, ...],
) -> tuple[tuple[Block, ...], tuple[Choices, ...]]:
    """Run the unchanged worker and verifier on canonical blind bytes.

    The caller controls the ordered cohort and authorizes the release.
    This module consumes no allocation outcomes or grading records.

    Raises:
        ValueError: Incomplete or inconsistent worker evidence.
        OSError: A private file or process could not be opened.
        subprocess.SubprocessError: The worker failed or timed out.
    """
    sources = tuple(sha256(frame).hexdigest() for frame in frames)
    wire = b"".join(frame + b"\n" for frame in frames)
    publish("projected.jsonl", wire)
    worker = Path.cwd() / "benchmarks/science/cooperation/worker"
    with worker_scratch() as scratch:
        home = Path(scratch) / "blind"
        home.mkdir(mode=0o700)
        with directory(home) as descriptor:
            subprocess.run(
                [str(worker)],
                input=wire,
                pass_fds=(descriptor,),
                env={
                    "GALADRIL_WORKER_FD": str(descriptor),
                    "TEST_TMPDIR": scratch,
                    "TMPDIR": scratch,
                    "PATH": "/usr/bin:/bin",
                    "LC_ALL": "C.UTF-8",
                    "OPENBLAS_NUM_THREADS": "1",
                    "MKL_NUM_THREADS": "1",
                    "OMP_NUM_THREADS": "1",
                },
                check=True,
                timeout=1800,
            )
        raw = _read(home / "decisions.jsonl", 32_768 * len(frames))
        blocks = read_blocks(raw, sources)
        publish("decisions.jsonl", raw)
        views = _retain(home, blocks, frames)
        print("DECISION_SHA256", sha256(raw).hexdigest(), flush=True)
        return blocks, views
