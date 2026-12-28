"""Run cold Soufflé over the private synthetic GOL corpus only."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic_ns

from eskg.comparison.corpus import compare, read, verify_digest
from eskg.comparison.release import interpreter


def run(binary: Path, program: Path, root: Path) -> None:
    """Export only signed inputs to the interpreter and check the full result."""
    executable = interpreter(root)
    oracle = root / "oracle.csv"
    with oracle.open("xb") as target:
        subprocess.run(
            [binary, "--corpus"], stdout=target, check=True, timeout=1200
        )
    with oracle.open(encoding="ascii") as source:
        frames = read(source)
    with oracle.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    verify_digest(digest)
    with (
        (root / "Frame.facts").open("x") as contexts,
        (root / "Edge.facts").open("x") as facts,
    ):
        for index, frame in enumerate(frames):
            contexts.write(f"{index}\n")
            for sign, mask in enumerate((frame.edge, frame.opposed)):
                for pair in range(16):
                    if mask & (1 << pair):
                        facts.write(
                            f"{index}\t{pair // 4}\t{pair % 4}\t{sign}\n"
                        )

    started = monotonic_ns()
    subprocess.run(
        [executable, "-j", "1", "-F", root, "-D", root, program],
        check=True,
        timeout=1200,
    )
    elapsed = monotonic_ns() - started
    with (root / "Result.csv").open(encoding="ascii") as rows:
        compare(frames, rows)
    print(
        json.dumps(
            {
                "engine": "souffle-2.5",
                "frames": len(frames),
                "corpus_sha256": digest,
                "interpreter_ns": elapsed,
            }
        )
    )


if __name__ == "__main__":
    with TemporaryDirectory(dir=os.environ["TEST_TMPDIR"]) as scratch:
        run(Path(sys.argv[1]), Path(sys.argv[2]), Path(scratch))
