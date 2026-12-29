"""Instrument the two manual stage entry points without running a provider."""

import unittest
from collections.abc import Callable, Mapping
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pydantic import JsonValue, TypeAdapter
from science.allocation.panel import Pair, Row
from science.cooperation import blind_fit, blind_link, dispatch
from science.cooperation.axes import BATCHES, EXPERIMENT
from science.cooperation.isolation import Batch, Panel, Result
from science.cooperation.projection import Projected
from science.cooperation.seal import NAMES, Block
from science.cooperation.separation import Choices, Cohort, encode_scores
from science.cooperation.staging import read_input, verify_link

_RECORD = TypeAdapter(dict[str, JsonValue])
_HEADER = b"galadril/split-register/v1\0"


def _digest(raw: bytes) -> str:
    return sha256(raw).hexdigest()


def _frame(layout: int) -> bytes:
    def pair(index: int) -> Pair:
        return Pair(f"{layout * 144 + index:064x}", (0, 0, 0), (1, 1, 1, 1))

    def source(offset: int) -> tuple[Row, ...]:
        return tuple(
            (pair(i), pair(i + 1), pair(i + 2))
            for i in range(offset, offset + 72, 3)
        )

    data = Projected(layout, (source(0), source(72)), (0, 1))
    return TypeAdapter(Projected).dump_json(data)


def _sample() -> dict[str, object]:
    return {}


class StageEntryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.frames = (_frame(0), _frame(1))
        self.raw = b"".join(row + b"\n" for row in self.frames)
        self.sources = tuple(map(_digest, self.frames))
        self.view = {name: (0.5,) * 24 for name in EXPERIMENT}
        self.scores = encode_scores(self.sources, (self.view, self.view))
        self.panels = tuple(
            Panel(key, self.view, (float(i),) * 24, frame)
            for i, (key, frame) in enumerate(
                zip(self.sources, self.frames, strict=True)
            )
        )
        self.packet = b"".join(panel.wire + b"\n" for panel in self.panels)
        self.cohort = Cohort(
            2, _digest(self.raw), _digest(self.scores), _digest(self.packet)
        )
        self.outputs: dict[str, bytes] = {}
        self.actions: list[str] = []
        self.failure = ""

    def _publish(self, name: str, data: bytes) -> None:
        self.assertNotIn(name, self.outputs)
        self.outputs[name] = data
        self.actions.append(name)

    def _input(self, phase: str, root: Path) -> bytes:
        self.assertEqual(root, Path("benchmarks/science"))
        body = self.raw if phase == "link" else self.packet
        if self.failure == "opening":
            body += b"\n"
        tag = b"unknown" if self.failure == "header" else phase.encode()
        with TemporaryDirectory() as folder:
            home = Path(folder)
            (home / "cooperation").mkdir()
            (home / "cooperation" / f"blind_{phase}.input").write_bytes(
                _HEADER + tag + b"\0" + body
            )
            return read_input(phase, home)

    def _freeze(
        self, frames: tuple[bytes, ...]
    ) -> tuple[tuple[Block, ...], tuple[Choices, ...]]:
        self.assertEqual(frames, self.frames)
        self.actions.append("link")
        scores = {name: self.view[name] for name in NAMES}
        blocks = tuple(
            Block(key, "a" * 64, "b" * 64, False, scores, {}, {})
            for key in self.sources
        )
        return blocks, (self.view, self.view)

    def _verify(self, home: Path, pins: Mapping[str, str]) -> None:
        self.actions.append("verify")
        self.assertEqual(pins["projected.jsonl"], self.cohort.frames)
        for name in ("model.json", "flat.json"):
            self.assertRegex(pins[name], "^[a-f0-9]{64}$")
        verify_link(
            home,
            {
                **pins,
                "model.json": _digest(b"model"),
                "flat.json": _digest(b"flat"),
            },
        )

    def _link(self) -> None:
        scores = "0" * 64 if self.failure == "scores" else self.cohort.scores
        registry = {
            self.cohort.frames: (
                2,
                _digest(b"receipt"),
                _digest(b"wire"),
                scores,
            )
        }
        with TemporaryDirectory() as folder:
            home = Path(folder)
            (home / "model.json").write_bytes(b"model")
            (home / "flat.json").write_bytes(b"flat")
            (home / "projected.jsonl").write_bytes(self.raw)
            (home / "receipts.jsonl").write_bytes(b"receipt")
            (home / "wires.bin").write_bytes(
                b"changed" if self.failure == "wire" else b"wire"
            )
            with (
                patch.object(blind_link, "_COHORTS", new=registry),
                patch.object(blind_link, "sample", new=_sample),
                patch.object(blind_link, "read_input", new=self._input),
                patch.object(blind_link, "output_directory", new=lambda: home),
                patch.object(blind_link, "freeze_frames", new=self._freeze),
                patch.object(blind_link, "verify_link", new=self._verify),
                patch.object(blind_link, "publish", new=self._publish),
            ):
                blind_link.main()

    def test_link_checks_evidence_before_score_release(self) -> None:
        self._link()
        self.assertEqual(
            self.actions, ["link", "verify", "scores.jsonl", "stage.json"]
        )
        self.assertEqual(self.outputs["scores.jsonl"], self.scores)
        stage = _RECORD.validate_json(self.outputs["stage.json"], strict=True)
        self.assertEqual(stage["phase"], "link")
        self.assertEqual(stage["frames"], self.cohort.frames)
        self.assertEqual(stage["scores"], self.cohort.scores)

    def test_link_refuses_altered_archive_or_scores(self) -> None:
        for failure, reason in (
            ("wire", "Changed pre-response evidence"),
            ("scores", "Changed blind selectors"),
        ):
            self.failure = failure
            self.actions.clear()
            with (
                self.subTest(failure=failure),
                self.assertRaisesRegex(ValueError, reason),
            ):
                self._link()
            self.assertEqual(self.actions, ["link", "verify"])
            self.assertFalse(self.outputs)

    def _rotate(
        self,
        panels: tuple[Panel, ...],
        selectors: tuple[str, ...],
        *,
        record: Callable[[int, str], None] | None = None,
    ) -> dict[str, Batch]:
        self.assertEqual(panels, self.panels)
        if record is None:
            self.fail("Missing acknowledgement callback")
        for i in range(len(panels)):
            offset = 0 if self.failure == "order" else i
            for key in selectors[offset:] + selectors[:offset]:
                record(i, key)
        results = tuple(
            Result(p.source, "unresolved", None, None, 0, 0) for p in panels
        )
        pin = "0" * 64 if self.failure == "batch" else self.cohort.packet
        return {key: Batch(results, pin, 1, 2, 3) for key in selectors}

    def _fit(self, series: str = "DEVELOPMENT") -> None:
        cohort = self.cohort
        if self.failure == "scores":
            cohort = replace(cohort, scores="0" * 64)
        with (
            patch.object(blind_fit, series, new=cohort),
            patch.object(blind_fit, "sample", new=_sample),
            patch.object(blind_fit, "read_input", new=self._input),
            patch.object(blind_fit, "publish", new=self._publish),
            patch.object(dispatch, "rotating", new=self._rotate),
            patch.object(dispatch, "publish", new=self._publish),
        ):
            blind_fit.main()

    def test_bad_envelope_and_openings_stop_before_dispatch(self) -> None:
        for entry in (self._link, self._fit):
            for failure in ("header", "opening"):
                self.failure = failure
                with (
                    self.subTest(failure=failure, entry=entry.__name__),
                    self.assertRaises(ValueError),
                ):
                    entry()
                self.assertFalse(self.actions)
        self.failure = "scores"
        with self.assertRaisesRegex(ValueError, "Unexpected release bytes"):
            self._fit()
        self.assertFalse(self.outputs)

    def test_fit_retains_all_refusals_and_cyclic_order(self) -> None:
        for series in ("DEVELOPMENT", "VALIDATION"):
            self.outputs.clear()
            self.actions.clear()
            self._fit(series)
            self.assertEqual(self.outputs["packet.jsonl"], self.packet)
            self.assertEqual(self.actions[-1], "stage.json")
            stage = _RECORD.validate_json(
                self.outputs["stage.json"], strict=True
            )
            self.assertEqual(stage["phase"], "fit")
            self.assertEqual(stage["packet"], self.cohort.packet)
            self.assertEqual(
                stage["selectors"],
                {
                    key: {"cpu_ns": 1, "wall_ns": 2, "rss_kib": 3}
                    for key in EXPERIMENT
                },
            )
            for i, group in enumerate(BATCHES):
                order = TypeAdapter(list[tuple[int, str]]).validate_json(
                    self.outputs[f"order-{i}.json"], strict=True
                )
                self.assertEqual(
                    order,
                    [(0, k) for k in group]
                    + [(1, k) for k in (*group[1:], group[0])],
                )
            for key in EXPERIMENT:
                batch = TypeAdapter(Batch).validate_json(
                    self.outputs[key + ".json"], strict=True
                )
                self.assertEqual(
                    tuple(r.source for r in batch.results), self.sources
                )
                self.assertTrue(
                    all(r.status == "unresolved" for r in batch.results)
                )

    def test_dispatch_mismatch_preserves_failure_only(self) -> None:
        for failure in ("batch", "order"):
            self.outputs.clear()
            self.actions.clear()
            self.failure = failure
            with self.subTest(failure=failure), self.assertRaises(ValueError):
                self._fit()
            self.assertEqual(self.actions, ["packet.jsonl", "failure.json"])
            record = _RECORD.validate_json(
                self.outputs["failure.json"], strict=True
            )
            self.assertEqual(record["packet"], self.cohort.packet)
            self.assertEqual(record["reason"], "ValueError")
            self.assertEqual(record["group"], list(BATCHES[0]))


if __name__ == "__main__":
    unittest.main()
