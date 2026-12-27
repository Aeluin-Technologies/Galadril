"""Controlled change-rate, source semantics and public-plan controls."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from eskg.incrml.catalog import SERIES
from eskg.incrml.controls import cases, validate_scenario
from eskg.incrml.materialize import Snapshot, replay
from eskg.incrml.replay import compare


class ControlsTest(unittest.TestCase):
    """Distinguish source-specific behavior from generated changes."""

    def test_controlled_rates(self) -> None:
        base = Snapshot(1, {bytes([i]): b"a" for i in range(100)})
        profiles = tuple(cases(base))
        self.assertEqual(len(profiles), 28)
        self.assertEqual(len({(p.kind, p.rate) for p in profiles}), 28)
        for profile in profiles:
            self.assertEqual(
                len(compare(base.records, profile.after.records)), profile.rate
            )
            with TemporaryDirectory() as root:
                result = replay((base, profile.after), Path(root))
                self.assertEqual(sum(result[-1].changes), profile.rate)

    def test_rounding_and_input_order_independence(self) -> None:
        base = Snapshot(1, {bytes([i]): b"a" for i in range(10)})
        reversed_base = Snapshot(1, dict(reversed(list(base.records.items()))))
        self.assertEqual(tuple(cases(base)), tuple(cases(reversed_base)))
        for profile in cases(base):
            self.assertEqual(
                len(compare(base.records, profile.after.records)),
                (profile.rate + 5) // 10,
            )
        self.assertEqual(len(base.records), 10)
        with self.assertRaises(ValueError):
            tuple(cases(Snapshot(1, {})))

    def test_native_semantics(self) -> None:
        prior = Snapshot(1, {b"a": b"1"})
        update = Snapshot(2, {b"a": b"2"})
        delete = Snapshot(2, {})
        for series in SERIES[:4]:
            if series.prefix in ("KMI", "VVC"):
                with self.assertRaises(ValueError):
                    validate_scenario(series, (prior, update))
            else:
                validate_scenario(series, (prior, update))
            if series.prefix == "KMI":
                with self.assertRaises(ValueError):
                    validate_scenario(series, (prior, delete))
            else:
                validate_scenario(series, (prior, delete))


if __name__ == "__main__":
    unittest.main()
