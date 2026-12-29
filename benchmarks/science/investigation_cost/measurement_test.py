"""Exercise the actual batch schedule with bounded, deterministic study results."""

import runpy
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from science import evidence
from science.investigation_cost import revision


def _result(windows: revision.History, *, retain: bool) -> revision.Chain:
    documents = tuple(w.observations[0].observation_id for w in windows)
    return revision.Chain(
        documents, (20, 21, 22, 23, 24), (1, 2, 3, 4, 5), 5 if retain else 15
    )


def _fail(windows: revision.History, *, retain: bool) -> revision.Chain:
    if retain and windows[0].observations[0].observation_id.startswith("4-"):
        raise RuntimeError("sensitive exception text")
    return _result(windows, retain=retain)


def _mismatch(windows: revision.History, *, retain: bool) -> revision.Chain:
    result = _result(windows, retain=retain)
    if not retain:
        return result
    return revision.Chain(
        (*result.documents[:2], "stale", *result.documents[3:]),
        result.elapsed_ns,
        result.replay_ns,
        result.study_calls,
    )


def _execute(home: str) -> None:
    with (
        patch.object(evidence, "output_directory", return_value=Path(home)),
        redirect_stdout(StringIO()),
    ):
        runpy.run_module(
            "science.investigation_cost.measure", run_name="__main__"
        )


class MeasurementTest(unittest.TestCase):
    def test_schedule_reverses_the_leading_mode_and_keeps_each_seed(
        self,
    ) -> None:
        with (
            TemporaryDirectory() as home,
            patch.object(revision, "run", _result),
        ):
            _execute(home)
            for workers in (1, 4):
                rows = (
                    (Path(home) / f"chains-{workers}.jsonl")
                    .read_bytes()
                    .splitlines()
                )
                self.assertEqual(len(rows), 50)
                for i, row in enumerate(rows):
                    mode = b"retain" if i % 4 in (1, 2) else b"rebuild"
                    self.assertIn(b'"mode": "' + mode + b'"', row)
                    self.assertEqual(row.count(b'"seed": '), 4)
                    for seed in range(4 * (i // 2), 4 * (i // 2 + 1)):
                        self.assertIn(f'"seed": {seed},'.encode(), row)
            summary = (Path(home) / "summary.json").read_bytes()
            self.assertEqual(summary.count(b'"study_calls": 1500'), 2)
            self.assertEqual(summary.count(b'"study_calls": 500'), 2)
            self.assertEqual(summary.count(b'"chains": 100'), 4)
            self.assertEqual(
                summary.count(b'"p50": 24, "p95": 24, "p99": 24'), 4
            )

    def test_worker_failure_is_sanitized_and_ends_the_series(self) -> None:
        with TemporaryDirectory() as home, patch.object(revision, "run", _fail):
            with self.assertRaises(RuntimeError):
                _execute(home)
            rows = (Path(home) / "chains-1.jsonl").read_bytes().splitlines()
            self.assertEqual(len(rows), 3)
            self.assertEqual(
                rows[-1],
                b'{"batch": 1, "failure": "RuntimeError", "mode": "retain"}',
            )
            self.assertFalse((Path(home) / "chains-4.jsonl").exists())
            self.assertFalse((Path(home) / "summary.json").exists())

    def test_divergence_keeps_both_records_and_withholds_summary(self) -> None:
        with (
            TemporaryDirectory() as home,
            patch.object(revision, "run", _mismatch),
        ):
            with self.assertRaisesRegex(ValueError, "divergent"):
                _execute(home)
            self.assertEqual(
                len((Path(home) / "chains-1.jsonl").read_bytes().splitlines()),
                2,
            )
            self.assertFalse((Path(home) / "summary.json").exists())


if __name__ == "__main__":
    unittest.main()
