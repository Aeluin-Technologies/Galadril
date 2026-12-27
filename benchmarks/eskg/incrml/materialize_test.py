"""Paired source controls, ordered versions and replay equivalence."""

import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from eskg.incrml.materialize import Snapshot, match_sources, replay
from eskg.incrml.measure import Measurement
from eskg.incrml.report import inclusive, record


class MaterializeTest(unittest.TestCase):
    """Use a hand-written timeline including one silent release."""

    def setUp(self) -> None:
        self.history = (
            Snapshot(1, {b"a": b"red", b"b": b"old"}),
            Snapshot(2, {b"a": b"blue", b"c": b"new"}),
            Snapshot(3, {b"a": b"blue", b"c": b"new"}),
        )

    def test_adaptive_restores_every_retained_prefix(self) -> None:
        from eskg.incrml.adaptive import restore

        history = (*self.history, Snapshot(4, {}), Snapshot(5, {b"x": b"v"}))
        with TemporaryDirectory() as root:
            results = replay(history, Path(root))
            path = Path(root) / "adaptive.bin"
            self.assertEqual(
                [row.adaptive.image for row in results],
                [True, True, False, True, False],
            )
            with path.open("rb") as stream:
                state: dict[bytes, bytes] = {}
                for expected, row in zip(history, results, strict=True):
                    state = restore(stream, expected.version, state)
                    self.assertEqual(expected.records, state)
                    self.assertEqual(
                        row.adaptive.publish.written,
                        min(row.full.written, row.implicit.written),
                    )
                self.assertEqual(stream.read(), b"")
            self.assertEqual(results[3].adaptive.publish.written, 12)
            with path.open("rb") as stream, self.assertRaises(ValueError):
                restore(stream, 999, {})

    def test_corrupt_adaptive_prefix(self) -> None:
        from io import BytesIO

        from eskg.incrml.adaptive import restore

        for blob in (
            b"",
            bytes(11),
            bytes(4) + bytes([255]) * 8,
            bytes(11) + b"\1\2",
        ):
            with self.assertRaises(ValueError):
                restore(BytesIO(blob), 0, {})

    def test_single_pass_releases_retain_all_positions(self) -> None:
        from eskg.incrml.materialize import replay_stream

        for supplied in (
            self.history[:-1],
            self.history[::-1],
            self.history + self.history,
        ):
            with TemporaryDirectory() as root, self.assertRaises(ValueError):
                replay_stream(iter(supplied), Path(root), 3)
        with TemporaryDirectory() as root:
            result = replay_stream(iter(self.history), Path(root), 3)
            self.assertEqual(len(result), 3)
            self.assertEqual(result[1].snapshot, result[2].snapshot)

    def test_balanced_publication_orders(self) -> None:
        from eskg.incrml.materialize import schedule

        for position in range(24):
            trials = [schedule(position, trial) for trial in range(4)]
            self.assertEqual(trials[0], schedule(position, 0))
            for slot in zip(*trials, strict=True):
                self.assertEqual(
                    set(slot), {"adaptive", "implicit", "explicit", "full"}
                )
        with self.assertRaises(ValueError):
            schedule(1, 4)

    def test_raw_journals_reject_damaged_frames(self) -> None:
        from io import BytesIO

        from eskg.incrml.adaptive import restore

        with TemporaryDirectory() as root:
            replay(self.history, Path(root))
            for method in ("full", "implicit", "explicit"):
                data = (Path(root) / f"{method}.bin").read_bytes()
                with self.assertRaises(ValueError):
                    restore(
                        BytesIO(data[:14]), 1, {}, raw_image=method == "full"
                    )
                corrupt = bytearray(data)
                corrupt[4] |= 128
                with self.assertRaises(ValueError):
                    restore(BytesIO(corrupt), 1, {}, raw_image=method == "full")
                stream = BytesIO(data)
                state: dict[bytes, bytes] = {}
                for expected in self.history:
                    state = restore(
                        stream,
                        expected.version,
                        state,
                        raw_image=method == "full",
                    )
                    self.assertEqual(state, expected.records)
                self.assertEqual(stream.read(), b"")

    def test_complete_replay(self) -> None:
        with TemporaryDirectory() as root:
            result = replay(self.history, Path(root))
        self.assertEqual(len(result), 3)
        self.assertEqual(
            [row.changes for row in result],
            [(2, 0, 0), (1, 1, 1), (0, 0, 0)],
        )
        self.assertEqual(result[1].snapshot, result[2].snapshot)
        self.assertGreater(result[2].full.written, result[2].implicit.written)
        self.assertEqual(result[1].implicit.written, result[1].explicit.written)

    def test_ambiguous_pairs(self) -> None:
        self.assertEqual(
            match_sources(self.history, self.history, 3), self.history
        )
        for other in (
            self.history[:-1],
            self.history[::-1],
            (self.history[0], self.history[0], self.history[2]),
            (self.history[0], Snapshot(2, {b"a": b"blue"}), self.history[2]),
        ):
            with self.assertRaises(ValueError):
                match_sources(self.history, other, 3)

    def test_report_denominators(self) -> None:
        with TemporaryDirectory() as root:
            output = Path(root) / "report.jsonl"
            result = replay(self.history, Path(root))
            with redirect_stdout(StringIO()):
                record(output, "example", result)
            _, replaced, identical, summary = output.read_text(
                encoding="utf-8"
            ).splitlines()
            self.assertIn('"prior_records": 2', replaced)
            self.assertIn('"changed_records": 3', replaced)
            self.assertIn('"changed_records": 0', identical)
            self.assertIn('"explicit_including_generation"', summary)
            self.assertNotIn("blue", summary)

    def test_setup_and_generation_charged_once(self) -> None:
        with TemporaryDirectory() as root:
            result = replay(self.history, Path(root))
        setup = Measurement(11, 7, 9, 13, None, 3)
        cost = inclusive(result, setup)
        explicit = cost["explicit_including_generation"]
        self.assertEqual(
            explicit["wall_ns"],
            11
            + sum(
                row.explicit.wall_ns + row.oracle_generation.wall_ns
                for row in result
            ),
        )
        self.assertEqual(
            cost["implicit"]["cpu_ns"],
            7 + sum(row.implicit.cpu_ns for row in result),
        )
        self.assertIsNone(cost["full"]["process_write_bytes"])
        self.assertEqual(
            cost["full"]["logical_bytes"],
            13 + sum(row.full.written for row in result),
        )

    def test_no_overwrite_on_rerun(self) -> None:
        with TemporaryDirectory() as root:
            replay(self.history, Path(root))
            with self.assertRaises(FileExistsError):
                replay(self.history, Path(root))


if __name__ == "__main__":
    unittest.main()
