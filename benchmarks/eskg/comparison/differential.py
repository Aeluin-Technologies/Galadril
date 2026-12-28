"""Compile the isolated Differential Dataflow adapter and verify every prefix."""

import hashlib
import io
import os
import subprocess
import sys
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TextIO

from eskg.comparison.corpus import Frame, compare, read, verify_digest
from eskg.comparison.deltas import changes

IMAGE = "docker.io/library/rust@sha256:8e0f5926ce10ec99e12703b315c0043e4709d6bdc740dc1d28753e5fb87c766f"


def docker(*args: str) -> None:
    """Fail closed on unavailable tools, network or lockfile mismatch."""
    subprocess.run(["docker", *args], check=True, timeout=600)


@contextmanager
def worker(manifest: Path) -> Generator[str]:
    """Fetch checksummed crates, disconnect, then compile and test offline."""
    container = subprocess.run(
        [
            "docker",
            "run",
            "-d",
            "--network",
            "bridge",
            "-w",
            "/work",
            IMAGE,
            "sleep",
            "3000",
        ],
        stdout=subprocess.PIPE,
        check=True,
        text=True,
        timeout=600,
    ).stdout.strip()
    try:
        for name in ("Cargo.toml", "Cargo.lock", "main.rs", "tests.rs"):
            docker(
                "cp",
                str(manifest.with_name(name).resolve(strict=True)),
                f"{container}:/work/{name}",
            )
        docker("exec", container, "cargo", "fetch", "--locked")
        docker("network", "disconnect", "bridge", container)
        for action in ("test", "build"):
            docker(
                "exec", container, "cargo", action, "--frozen", "--jobs", "2"
            )
        yield container
    finally:
        docker("rm", "-f", container)


def encode(frames: list[Frame], edits: TextIO) -> None:
    """Emit the same eight input batches as Feldera, including empty steps."""
    prior: list[Frame] = []
    for step in range(8):
        current = frames[step::8]
        batch = [
            f"{seed} {x} {y} {sign} {int(action == 'insert')}\n"
            for seed, frame in enumerate(current)
            for action, x, y, sign in changes(
                prior[seed] if prior else None, frame
            )
        ]
        edits.write(f"{len(batch)}\n")
        edits.writelines(batch)
        prior = current


def verify(frames: list[Frame], stream: TextIO) -> None:
    """Compare every settled snapshot and require exact output framing."""
    for step in range(8):
        current = frames[step::8]
        rows = io.StringIO()
        for ordinal, line in enumerate(stream):
            if line == f"END {step + 1}\n":
                break
            if ordinal >= len(current) * 129 or len(line) > 64:
                raise ValueError("Unexpected differential output")
            rows.write(line)
        else:
            raise ValueError("Missing frontier")
        rows.seek(0)
        compare(current, rows, step=step + 1)
        print(f"epoch={step + 1} matched={len(current)}", flush=True)
    if stream.readline():
        raise ValueError("Trailing differential output")


def run(binary: Path, manifest: Path) -> None:
    """Supply only synthetic signed edits to the disconnected process."""
    with (
        TemporaryDirectory(dir=os.environ["TEST_TMPDIR"]) as scratch,
        worker(manifest) as container,
    ):
        oracle = Path(scratch) / "oracle.csv"
        with oracle.open("xb") as target:
            subprocess.run(
                [binary, "--corpus"], stdout=target, check=True, timeout=1200
            )
        with oracle.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        verify_digest(digest)
        print("Differential Dataflow", IMAGE, digest, flush=True)
        with oracle.open(encoding="ascii") as stream:
            frames = read(stream)
        path = Path(scratch) / "output.tsv"
        with (
            (Path(scratch) / "edits.tsv").open("x+", encoding="ascii") as edits,
            path.open("xb") as output,
        ):
            encode(frames, edits)
            edits.seek(0)
            subprocess.run(
                [
                    "docker",
                    "exec",
                    "-i",
                    container,
                    "/work/target/debug/recursive-control",
                ],
                stdin=edits,
                stdout=output,
                check=True,
                timeout=600,
            )
        with path.open(encoding="ascii") as result:
            verify(frames, result)


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]))
