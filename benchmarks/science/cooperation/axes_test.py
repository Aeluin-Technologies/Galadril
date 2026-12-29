"""Equal-information views differ only in use of the declared policy."""

import unittest
from dataclasses import replace

from science.cooperation.axes import EXPERIMENT, GRID, selectors
from science.cooperation.factorial import ARMS
from science.cooperation.matched.scores import Scores
from science.cooperation.seal import NAMES, Block


class SelectorTest(unittest.TestCase):
    def test_require_the_whole_joint_panel_and_shared_information(self) -> None:
        flat = (0.25,) * 24
        sampled = (0.75,) * 24
        rows = {k: (sampled if k.endswith("L") else flat) for k in NAMES}
        block = Block("a" * 64, "b" * 64, "c" * 64, False, rows, {}, {})
        extra = {k: Scores((0.125,) * 24, flat, sampled, flat) for k in GRID}
        views = selectors(block, extra)
        self.assertEqual(set(views), set(EXPERIMENT))
        for arm in ARMS:
            self.assertEqual(views[arm], rows[arm])
            self.assertEqual(
                views["same_" + arm],
                rows["AGEL" if arm.endswith("L") else "matched"],
            )
        self.assertNotEqual(views["A_direct"], views["A_flat"])
        self.assertEqual(views["A_flat"], views["A_exact"])
        for bad in (
            {k: v for k, v in extra.items() if k != "A"},
            {**extra, "A": replace(extra["A"], empirical=flat)},
        ):
            with self.assertRaises(ValueError):
                selectors(block, bad)
        missing = replace(
            block,
            scores={k: v for k, v in rows.items() if k != "AL"},
            refusals={"AL": "provider_error"},
        )
        rejected = selectors(
            missing, {k: v for k, v in extra.items() if k != "A"}
        )
        self.assertNotIn("AL", rejected)
        self.assertNotIn("A_exact", rejected)
        self.assertEqual(rejected["same_AL"], sampled)


if __name__ == "__main__":
    unittest.main()
