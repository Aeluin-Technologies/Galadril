"""Frozen five-node differential against exact intervention and adjustment."""

import os
import subprocess
import unittest
from fractions import Fraction
from hashlib import sha256
from math import isfinite
from pathlib import Path
from resource import RUSAGE_CHILDREN, getrusage
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from unittest.mock import patch

from science.amarth_inference.finite import Expected, panel
from science.evidence import publish


def _archive(tables: bytes, observed: bytes, expected: list[Expected]) -> None:
    publish("finite-input.bin", tables)
    publish("finite-observed.tsv", observed)
    publish(
        "finite-exact.tsv",
        "".join(entry.record() for entry in expected).encode("ascii"),
    )


def compare(expected: Expected, row: str) -> float:
    """Require the exact question, verifier status and both outcome levels."""
    key, *out = row.split()
    if key != expected.key:
        raise ValueError(f"{expected.key} received {key}")
    if expected.values is None:
        if out != ["obstruction"]:
            raise ValueError(f"{key} lacks a verified obstruction")
        return 0.0
    if len(out) != 3:
        raise ValueError(f"{key} lacks a complete verified distribution")
    p0, p1, mass = map(float, out)
    if not all(isfinite(p) and 0 <= p <= 1 for p in (p0, p1, mass)) or not mass:
        raise ValueError(f"{key} invalid probability")
    errors = [
        abs(Fraction(p) - truth)
        for p, truth in zip((p0, p1, mass), expected.values, strict=True)
    ]
    error = max(*errors, abs(Fraction(p0) + Fraction(p1) - 1))
    if error >= Fraction(1, 10**10):
        raise ValueError(f"{key} error {error}")
    return float(error)


class FiniteTest(unittest.TestCase):
    """Treat failures, missing keys and changed decisions as regressions."""

    def test_reject_redirected_evidence_before_overwriting(self) -> None:
        """An environment override cannot redirect the evidence or replace an archive."""
        with TemporaryDirectory() as work:
            target = Path(work) / "finite-input.bin"
            target.write_bytes(b"earlier trial")
            with patch.dict(os.environ, {"TEST_UNDECLARED_OUTPUTS_DIR": work}):
                with self.assertRaises(ValueError):
                    _archive(b"replacement", b"", [])
            self.assertEqual(target.read_bytes(), b"earlier trial")

    def test_strict_verdicts(self) -> None:
        """Neither an exception nor malformed evidence can prove a verdict."""
        target = Expected("q", (Fraction(1, 3), Fraction(2, 3), Fraction(1)))
        self.assertLess(
            compare(target, "q 0.3333333333333333 0.6666666666666666 1"), 1e-10
        )
        for row in (
            "other 0 1 1",
            "q obstruction",
            "q nan nan 1",
            "q 0.5 0.5 1",
            "q 0.3333333333333333 0.6666666666666666 0",
            "q 0.3333333333333333 0.6666666666666666 0.5",
        ):
            with self.subTest(row=row), self.assertRaises(ValueError):
                compare(target, row)
        for row in ("q 0 1 1", "q exception", "q", "q obstruction extra"):
            with self.subTest(row=row), self.assertRaises(ValueError):
                compare(Expected("q", None), row)

    def test_complete_replayed_panel(self) -> None:
        """Verify the 2,048 primary queries and every supplementary probe."""
        started = perf_counter_ns()
        tables, expected = panel()
        self.assertEqual(len(tables), 1024 * 2 * 32 * 2)
        self.assertEqual(len(expected), 12288)
        self.assertEqual(len({entry.key for entry in expected}), len(expected))
        primary = [entry for entry in expected if entry.primary]
        self.assertEqual(len(primary), 2048)
        self.assertEqual(sum(entry.values is None for entry in primary), 512)
        ready = perf_counter_ns()
        replay = subprocess.run(
            ["benchmarks/science/amarth_inference/finite_replay"],
            input=tables,
            capture_output=True,
            timeout=120,
            check=False,
        )
        stopped = perf_counter_ns()
        _archive(tables, replay.stdout, expected)
        print(
            "inputs_sha256",
            sha256(tables).hexdigest(),
            "observed_sha256",
            sha256(replay.stdout).hexdigest(),
            "oracle_ns",
            ready - started,
            "native_process_ns",
            stopped - ready,
            "child_maxrss_linux_kib",
            getrusage(RUSAGE_CHILDREN).ru_maxrss,
        )
        self.assertEqual(replay.returncode, 0, replay.stderr)
        rows = replay.stdout.decode("ascii").splitlines()
        peak = max(
            compare(entry, row)
            for entry, row in zip(expected, rows, strict=True)
        )
        print(
            "identified 1536 obstructed 512 extra_probes 10240 maximum_error",
            peak,
        )


if __name__ == "__main__":
    unittest.main()
