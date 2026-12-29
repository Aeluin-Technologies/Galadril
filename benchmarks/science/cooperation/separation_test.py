"""Prevent linkage from receiving outcomes or fitting a substituted roster."""

import unittest
from hashlib import sha256

from pydantic import TypeAdapter
from science.allocation.generator import generate
from science.cooperation.axes import EXPERIMENT
from science.cooperation.isolation import Panel
from science.cooperation.projection import Projected
from science.cooperation.separation import (
    Cohort,
    encode_scores,
    join,
    projections,
    verify_packet,
)


def _digest(raw: bytes) -> str:
    return sha256(raw).hexdigest()


class SeparationTest(unittest.TestCase):
    def setUp(self) -> None:
        trials = [
            generate(b"public development tests only!!!", "development", i)
            for i in range(2)
        ]
        self.frames = tuple(
            TypeAdapter(Projected).dump_json(Projected.blind(t.visible))
            for t in trials
        )
        self.sources = tuple(map(_digest, self.frames))
        self.raw = b"".join(row + b"\n" for row in self.frames)
        self.replies = tuple(
            (key, t.visible.responses)
            for key, t in zip(self.sources, trials, strict=True)
        )
        self.views = tuple(
            {
                name: tuple(((32 * i + j) * 24 + k) / 2048 for k in range(24))
                for j, name in enumerate(reversed(EXPERIMENT))
            }
            for i in range(2)
        )
        self.scores = encode_scores(self.sources, self.views)
        self.panels = tuple(
            Panel(source, row, outcomes, frame)
            for (source, outcomes), row, frame in zip(
                self.replies, self.views, self.frames, strict=True
            )
        )
        self.packet = b"".join(p.wire + b"\n" for p in self.panels)
        self.cohort = Cohort(
            2, _digest(self.raw), _digest(self.scores), _digest(self.packet)
        )

    def test_blind_frames_require_exact_canonical_projection(self) -> None:
        self.assertEqual(
            projections(self.raw, 2, _digest(self.raw)), self.frames
        )
        for malformed in (
            self.raw[:-1],
            self.raw.replace(b"\n", b"\r\n"),
            self.raw.replace(b"{", b'{"responses":[],', 1),
            (self.frames[0] + b"\n") * 2,
            self.raw + b"\n",
            self.packet,
        ):
            with self.assertRaises(ValueError):
                projections(malformed, 2, _digest(malformed))
        for count in (False, 0, 1, 3, 201):
            with self.assertRaises(ValueError):
                projections(self.raw, count, _digest(self.raw))
        with self.assertRaises(ValueError):
            projections(self.raw, 2, "0" * 64)

    def test_identical_packet_and_independent_pins(self) -> None:
        self.assertEqual(
            join(self.cohort, self.raw, self.scores, self.replies), self.packet
        )
        self.assertEqual(verify_packet(self.cohort, self.packet), self.panels)
        for bad in (
            Cohort(
                1, _digest(self.raw), _digest(self.scores), _digest(self.packet)
            ),
            Cohort(2, "0" * 64, _digest(self.scores), _digest(self.packet)),
            Cohort(2, _digest(self.raw), "0" * 64, _digest(self.packet)),
            Cohort(2, _digest(self.raw), _digest(self.scores), "0" * 64),
        ):
            with self.assertRaises(ValueError):
                verify_packet(bad, self.packet)
        with self.assertRaises(ValueError):
            join(self.cohort, self.raw, self.scores, self.replies[::-1])
        with self.assertRaises(ValueError):
            join(self.cohort, self.raw, self.scores, self.replies[:1])
        altered = tuple((k, y[::-1]) for k, y in self.replies)
        with self.assertRaises(ValueError):
            join(self.cohort, self.raw, self.scores, altered)

    def test_independent_score_and_packet_commitments(self) -> None:
        original = self.panels[0]
        swapped = original.scores
        swapped["A"], swapped["AG"] = swapped["AG"], swapped["A"]
        for changed in (
            swapped,
            {**original.scores, "A": original.scores["A"][::-1]},
        ):
            first = Panel(
                original.source,
                changed,
                original.responses,
                original.projection,
            )
            raw = first.wire + b"\n" + self.panels[1].wire + b"\n"
            scores = encode_scores(self.sources, (changed, self.views[1]))
            with self.assertRaises(ValueError):
                verify_packet(
                    Cohort(
                        2, self.cohort.frames, self.cohort.scores, _digest(raw)
                    ),
                    raw,
                )
            with self.assertRaises(ValueError):
                join(
                    Cohort(
                        2,
                        self.cohort.frames,
                        _digest(scores),
                        self.cohort.packet,
                    ),
                    self.raw,
                    scores,
                    self.replies,
                )

    def test_recommitted_partial_cohort_does_not_count(self) -> None:
        first = self.panels[0]
        changed = first.scores
        del changed["A"]
        row = Panel(first.source, changed, first.responses, first.projection)
        raw = row.wire + b"\n" + self.panels[1].wire + b"\n"
        adapter = TypeAdapter(tuple[str, dict[str, tuple[float, ...]]])
        scores = b"".join(
            adapter.dump_json((r.source, r.scores)) + b"\n"
            for r in (row, self.panels[1])
        )
        with self.assertRaises(ValueError):
            verify_packet(
                Cohort(2, self.cohort.frames, _digest(scores), _digest(raw)),
                raw,
            )

    def test_substituted_and_legacy_inputs_are_not_releases(self) -> None:
        for wrong in (
            self.scores.replace(b'"A":', b'"A":[], "A":', 1),
            self.scores.replace(b'"A":', b'"shadow":', 1),
            self.scores.replace(b"0.0", b"2.0", 1),
            self.scores.replace(b"0.0", b"NaN", 1),
            self.scores.replace(b"\n", b"\r\n"),
            b"".join(reversed(self.scores.splitlines(keepends=True))),
            self.scores[:-1],
        ):
            with self.assertRaises(ValueError):
                join(
                    Cohort(
                        2,
                        _digest(self.raw),
                        _digest(wrong),
                        _digest(self.packet),
                    ),
                    self.raw,
                    wrong,
                    self.replies,
                )
        raw = b"".join(
            Panel(p.source, p.scores, p.responses).wire + b"\n"
            for p in self.panels
        )
        with self.assertRaises(ValueError):
            verify_packet(
                Cohort(
                    2, _digest(self.raw), _digest(self.scores), _digest(raw)
                ),
                raw,
            )

    def test_each_of_the_32_selectors_is_mandatory(self) -> None:
        for key in EXPERIMENT:
            partial = self.views[0].copy()
            del partial[key]
            with self.assertRaises(ValueError):
                encode_scores(self.sources, (partial, self.views[1]))
        with self.assertRaises(ValueError):
            encode_scores(self.sources, self.views[:1])
        with self.assertRaises(ValueError):
            encode_scores(
                self.sources, ({**self.views[0], "A": (0.25,)}, self.views[1])
            )


if __name__ == "__main__":
    unittest.main()
