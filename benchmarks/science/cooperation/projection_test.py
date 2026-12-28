"""Reject revision drift and prove that labels cannot enter record linkage."""

import unittest
from dataclasses import replace

from science.allocation.generator import generate
from science.cooperation.projection import Mandate, Projected, project


class ProjectionTest(unittest.TestCase):
    def test_permutation_and_audit(self) -> None:
        panel = generate(
            b"public development tests only!!!", "development", 0
        ).visible
        layout = b"0\t0\t1\t2\n1\t0\t1\t3\n"
        history = b"3\t31\tf6c999baee6e4fc3dea592999c0973b51d5499adf6cd166d8ae666953bd34159\n"
        data = Projected.blind(replace(panel, audits=(3, 31), layout=1))
        mandate = Mandate.verify(data, layout, history)
        rosters = project(data, mandate)
        row = panel.sources[0][0][0]
        self.assertEqual(
            rosters["AGE"][0].direct.receipt, (*row.receipt[:2], row.receipt[3])
        )
        self.assertEqual(rosters["A"][0].direct.receipt, row.receipt[:3])
        self.assertEqual(rosters["matched"], rosters["AGE"])
        for bad in (
            history + b"\n",
            history.replace(b"31", b"30"),
            history[:-1],
        ):
            with self.assertRaises(ValueError):
                Mandate.verify(data, layout, bad)
        with self.assertRaises(ValueError):
            Mandate.verify(data, layout.replace(b"3", b"2"), history)
        with self.assertRaises(ValueError):
            project(replace(data, audits=(31, 3)), mandate)

    def test_outcome_substitution_is_invisible(self) -> None:
        for i in range(10):
            panel = generate(
                b"public development tests only!!!", "development", i
            ).visible
            modified = replace(panel, responses=(999.0,) * 24, baselines=())
            self.assertEqual(Projected.blind(panel), Projected.blind(modified))
            with self.assertRaises(ValueError):
                Projected.blind(replace(panel, sources=(panel.sources[0],) * 2))
            with self.assertRaises(ValueError):
                Projected.blind(
                    replace(
                        panel, sources=(panel.sources[0][:-1], panel.sources[1])
                    )
                )


if __name__ == "__main__":
    unittest.main()
