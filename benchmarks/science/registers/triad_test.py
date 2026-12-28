"""Falsification controls for dependent identities and blinded propagation."""

import unittest
from dataclasses import replace
from math import isclose

from science.registers.cohorts import SUBJECTS
from science.registers.flat import train_flat
from science.registers.provider import train
from science.registers.sensitivity import conditional
from science.registers.triad_reader import decode, link, requests
from science.registers.triads import booking_panel, identity


class TriadTest(unittest.TestCase):
    def test_extra_record_has_one_identity_per_booking(self) -> None:
        states = sorted(
            identity(z, token) for z in range(2) for token in range(3)
        )
        self.assertEqual(states, ["000", "000", "001", "010", "011", "012"])
        with self.assertRaises(ValueError):
            identity(1, 3)

    def test_frozen_flat_scores_receive_only_the_comparison_bits(self) -> None:
        panel = booking_panel("stable", 4)
        fitted = train_flat()
        same = replace(panel.rows[0].direct, alias="d" * 64)
        renamed = replace(panel.rows[0], direct=same)
        self.assertEqual(fitted.predict(renamed), fitted.predict(panel.rows[0]))
        self.assertEqual(len(fitted.full), 512)
        self.assertEqual(len(fitted.direct), 8)

    def test_substituting_responses_cannot_change_a_single_world(self) -> None:
        panel = booking_panel("direct_damage", 0)
        changed = booking_panel("direct_damage", 0, response_tape="replacement")
        self.assertNotEqual(panel.truth, changed.truth)
        model = train()
        first = requests(panel.rows, model)
        second = requests(changed.rows, model)
        self.assertEqual(first, second)
        batch = link(first)
        self.assertEqual(batch.wire, link(second).wire)
        for record in batch.evidence:
            self.assertEqual(len(record.draws), 128)
            self.assertTrue(isclose(sum(record.exact), 1.0, abs_tol=1e-10))
        for bad in (
            batch.wire[:-1],
            batch.wire + b"x",
            batch.wire.replace(b"T1", b"T2", 1),
        ):
            with self.assertRaises(ValueError):
                decode(first, bad)
        with self.assertRaises(ValueError):
            decode(first[::-1], batch.wire)
        with self.assertRaises(ValueError):
            decode(first[:-1] + (first[0],), batch.wire)

    def test_conditional_replay_retains_duplicate_draws_and_support_failures(
        self,
    ) -> None:
        draws = ("0" * 128,) * (SUBJECTS // 2) + ("2021" * 32,) * (
            SUBJECTS // 2
        )
        y = tuple(float(i) for i in range(SUBJECTS))
        report = conditional(draws, y)
        self.assertEqual(len(report.fits), 2)
        self.assertEqual(report.order, (0, 1, 0, 1) * 32)
        self.assertEqual(report.missing, 64)
        self.assertEqual(report.fits[1].status, "no_overlap")
        for invalid in (
            draws[:-1],
            (*draws[:-1], "0" * 127),
            (*draws[:-1], "5" * 128),
        ):
            with self.assertRaises(ValueError):
                conditional(invalid, y)


if __name__ == "__main__":
    unittest.main()
