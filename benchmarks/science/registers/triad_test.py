"""Falsification controls for dependent identities and blinded propagation."""

import unittest
from dataclasses import replace
from math import isclose

from science.registers.cohorts import SUBJECTS
from science.registers.flat import train_flat
from science.registers.provider import train
from science.registers.sensitivity import conditional
from science.registers.triad_metrics import fidelity, support
from science.registers.triad_reader import Evidence, decode, link, requests
from science.registers.triads import booking_panel, identity


class TriadTest(unittest.TestCase):
    def test_each_observation_has_one_alias_across_the_whole_roster(
        self,
    ) -> None:
        first, second, *rest = booking_panel("stable", 7).rows
        model = train()
        for alias in (first.index_bridge.alias, second.direct.alias):
            changed = replace(first.direct, alias=alias)
            row = replace(first, direct=changed)
            roster = (row, second, *rest)
            self.assertEqual(
                len({p.pin() for r in roster for p in r.pairs()}), 72
            )
            with self.subTest(alias=alias), self.assertRaises(ValueError):
                requests(roster, model)

    def test_malformed_comparison_does_not_reach_the_linker(self) -> None:
        first, *rest = booking_panel("stable", 7).rows
        model = train()
        for invalid in (
            replace(first.direct, alias="ff"),
            replace(first.direct, alias=first.direct.alias.upper()),
            replace(first.direct, intake=(8, 0, 0)),
            replace(first.direct, receipt=(0, 16, 0)),
            replace(first.direct, intake=(0, 0, 32)),
            replace(first.direct, intake=(False, 1, 2)),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                requests((replace(first, direct=invalid), *rest), model)

    def test_self_consistent_substitutions_must_fail_before_transfer(
        self,
    ) -> None:
        rows = booking_panel("stable", 7).rows
        items = requests(rows, train())
        foreign = tuple(
            replace(r, anchor=replace(r.anchor, model="a" * 64)) for r in items
        )
        for invalid in (
            foreign,
            (replace(items[0], second=0.25), *items[1:]),
            (replace(items[0], third=0.75), *items[1:]),
            (
                replace(
                    items[0], anchor=replace(items[0].anchor, probability=0.25)
                ),
                *items[1:],
            ),
            items[::-1],
        ):
            with self.assertRaises(ValueError):
                link(invalid, rows)

    def test_exact_marginals_cannot_establish_joint_fidelity(self) -> None:
        # Half all-together, half all-apart has different joint support
        # from a uniform law on 000, 001, 010 and 011.
        joint = Evidence(
            "r",
            "digest",
            "04" * 64,
            (0.5, 0.5, 0.5),
            (0.25, 0.25, 0.25, 0.25, 0.0),
        )
        report = fidelity([joint])
        self.assertEqual(report["frequency_max"], [0.0, 0.0, 0.0])
        self.assertEqual(report["joint_tv_mean"], 0.75)

    def test_sign_changes_and_support_are_counted_per_occurrence(self) -> None:
        sequences = ("002" * 42 + "00",) * (SUBJECTS // 2) + (
            "200" * 42 + "20",
        ) * (SUBJECTS // 2)
        fitted = conditional(
            sequences, tuple(float(i) for i in range(SUBJECTS))
        )
        report = support([fitted])
        self.assertEqual(report["sign_changes"], 1)
        self.assertEqual(report["missing"], 43)
        self.assertEqual(report["positive"], 42)
        self.assertEqual(report["negative"], 43)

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
        batch = link(first, panel.rows)
        self.assertEqual(batch.wire, link(second, changed.rows).wire)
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
