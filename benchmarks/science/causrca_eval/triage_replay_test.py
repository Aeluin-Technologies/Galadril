"""Verify the role boundary and scoring of withdrawals and corrections."""

import unittest
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from science.causrca_eval.triage_plan import (
    Fit,
    Prefix,
    check_blind,
    roster,
    seal,
)
from science.causrca_eval.triage_replay import Outcome, report
from science.causrca_eval.triage_score import Cell


class ReplayTest(unittest.TestCase):
    """Forbid leakage and count a wrong top rank separately from joint recovery."""

    def test_roster_hides_the_batch_layout(self) -> None:
        single = Prefix("a" * 64, ("x0", "x1"), frozenset({"x4"}))
        multiple = Prefix("b" * 64, ("x2",), frozenset({"x4", "x6"}))
        batch = (single, multiple) * 7
        frozen = roster(batch)
        self.assertEqual(frozen, roster(batch[::-1]))
        self.assertEqual(frozen.split()[1:], ["0", "7", "7"])
        self.assertNotIn("x", frozen)
        self.assertNotIn(single.digest, frozen)
        self.assertNotEqual(frozen, roster((single,) * 14))
        swapped = Prefix(single.digest, ("x1", "x0"), single.alarms)
        other = roster((swapped, multiple) * 7)
        fit = (
            Fit(graph=(None, None), official=(None, None))
            .model_dump_json()
            .encode()
        )
        planned = seal((frozen + "\n" + frozen).encode(), fit)
        self.assertNotEqual(
            planned, seal((frozen + "\n" + other).encode(), fit)
        )
        with self.assertRaises(ValueError):
            seal(
                (frozen + "\n" + frozen.replace("0 7 7", "0 7 6")).encode(), fit
            )
        with self.assertRaises(ValueError):
            roster(batch[:13])

    def test_denies_expert_and_archive_inputs(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            batches = root / "batches"
            batches.mkdir()
            check_blind(batches)
            for item in (
                root / "machine.zip",
                batches / "10.out",
                batches / "0.out",
                batches / "4" / "edges.csv",
            ):
                item.parent.mkdir(exist_ok=True)
                item.touch()
                with self.assertRaises(PermissionError):
                    check_blind(batches)
                item.unlink()

    def test_unequal_gains_and_repeated_forecast(self) -> None:
        estimate = Cell(scenarios=2, gain=Fraction(1, 2), rate=Fraction(3, 4))
        hit = ("a", "c")
        miss = ("c", "a")
        rows = (
            Outcome(("a", "b"), miss, hit, estimate),
            Outcome(("a",), hit, miss, estimate),
        )
        result = report(rows, (Fraction(1, 2),) * 2)
        self.assertEqual(result["corrected"], "1/2")
        self.assertEqual(result["regressed"], "1/2")
        self.assertEqual(result["all3"], "1/2")
        self.assertEqual(result["map3"], "9/16")
        self.assertEqual(result["brier"], "5/16")
        self.assertIsNone(report(rows, (Fraction(),) * 2)["brier"])


if __name__ == "__main__":
    _ = unittest.main()
