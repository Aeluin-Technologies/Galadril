"""Study-level checks for the declared split-plot comparison."""

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from amarth import DowhyEstimator
from amarth.trials.paired import reproduce, study, verify
from amarth.trials.plots import pairs
from amarth.trials.proposal import Proposal

_DATA = Path(__file__).with_name("fixtures") / "yates.oats.txt"


def _synthetic(effects: tuple[float, ...]) -> bytes:
    """Hold both potential outcomes fixed with one known effect per block."""
    lines = ["row\tcol\tyield\tnitro\tgen\tblock\tgrain\tstraw"]
    for block, effect in enumerate(effects):
        for plot, genotype in enumerate(
            ("Victory", "GoldenRain", "Marvellous")
        ):
            for index, dose in enumerate(("0", "0.2", "0.4", "0.6")):
                row = 6 * (block % 3) + 2 * plot + index // 2 + 1
                col = 2 * (block // 3) + index % 2 + 1
                grain = (
                    12.0 + block * 3 + plot + (effect if index == 3 else 0.0)
                )
                lines.append(
                    f"{row}\t{col}\t{grain * 4}\t{dose}\t{genotype}\tB{block + 1}\t{grain}\t0"
                )
    return "\n".join(lines).encode()


class PairedTest(unittest.TestCase):
    def test_positions_survive_selection(self) -> None:
        """Recover original plot addresses in dose order for every comparison."""
        sample = pairs(_DATA.read_bytes())
        self.assertEqual(sample[0].label, "B1_GoldenRain")
        self.assertEqual(
            sample[0].positions, ((16, 3), (15, 4), (16, 4), (15, 3))
        )
        self.assertEqual(
            {location for pair in sample for location in pair.positions},
            {(row, col) for row in range(1, 19) for col in range(1, 5)},
        )
        self.assertEqual(len(sample), 18)

    def test_known_effect(self) -> None:
        """All positive differences yield exactly two extreme sign assignments."""
        data = _synthetic((1, 2, 3, 1, 2, 3))
        result = study(data)
        self.assertAlmostEqual(result.estimate, 2.0)
        self.assertEqual(result.direction, "positive")
        self.assertEqual(result.sharp_null, "refuted")
        self.assertEqual(result.p_value, 2 / 2**18)
        self.assertEqual(result.adjustment, ("pair",))
        self.assertEqual(len(result.differences), 18)
        self.assertEqual(len(result.omissions), 6)
        with self.assertRaises(ValueError):
            reproduce(data)

    def test_null(self) -> None:
        """A degenerate null sample has no informative t interval."""
        result = study(_synthetic((0,) * 6))
        self.assertEqual(result.p_value, 1.0)
        self.assertIsNone(result.interval)
        self.assertEqual(result.direction, "indeterminate")
        self.assertEqual(result.sharp_null, "indeterminate")

    def test_contested_direction(self) -> None:
        """One influential block reverses the sign on omission."""
        result = study(_synthetic((-8, 1, 1, 1, 1, 1)))
        self.assertLess(result.estimate, 0)
        self.assertGreater(result.omissions[0], 0)
        self.assertEqual(result.direction, "indeterminate")

    def test_refuse_provider_drift(self) -> None:
        """Exercise refusal independently of the direct official provider controls."""
        data = _synthetic((1, 2, 3, 1, 2, 3))
        with (
            patch("amarth.trials.paired.version", return_value="new"),
            self.assertRaisesRegex(ValueError, "version"),
        ):
            study(data)
        for result, reason in (
            (None, "adjustment"),
            (SimpleNamespace(ate=2.0, adjustment=None), "adjustment"),
            (SimpleNamespace(ate=2.0, adjustment=("grain",)), "adjustment"),
            (
                SimpleNamespace(ate=2.0 + 2e-9, adjustment=("pair",)),
                "disagrees",
            ),
        ):
            with (
                self.subTest(result=result),
                patch.object(
                    DowhyEstimator, "estimate_effect", return_value=result
                ),
                self.assertRaisesRegex(ValueError, reason),
            ):
                study(data)

    def test_invalid_layout(self) -> None:
        """Reject omitted, replayed, displaced, unknown and nonfinite rows."""
        data = _synthetic((1,) * 6)
        rows = data.splitlines()
        for bad in (
            b"\n".join(rows[:-1]),
            b"\n".join([*rows[:-1], rows[1]]),
            data.replace(b"1\t1\t", b"19\t1\t", 1),
            data.replace(b"0.6\t", b"0.7\t", 1),
            data.replace(b"12.0\t", b"nan\t", 1),
            b"\n".join(
                [
                    rows[0],
                    b"3\t1" + rows[1][3:],
                    *rows[2:5],
                    b"1\t1" + rows[5][3:],
                    *rows[6:],
                ]
            ),
            data.replace(b"Victory", b"Marvellous", 1),
        ):
            with self.subTest(case=bad[:64]), self.assertRaises(ValueError):
                study(bad)

    def test_one_corrected_subplot_requires_new_evidence(self) -> None:
        """A simulated transcription change must never inherit empirical origin."""
        original = _DATA.read_bytes()
        observed = b"16\t3\t80\t0\tGoldenRain\tB1\t20\t28"
        corrected = b"16\t3\t84\t0\tGoldenRain\tB1\t21\t28"
        self.assertEqual(original.count(observed), 1)
        changed = original.replace(observed, corrected)
        historical = reproduce(original)
        self.assertEqual(historical.currency(changed), "obsolete")
        with self.assertRaises(ValueError):
            reproduce(changed)
        revised = study(changed)
        self.assertEqual(revised.source, "synthetic")
        self.assertEqual(revised.pair_order, historical.pair_order)
        self.assertEqual(revised.differences[1:], historical.differences[1:])
        self.assertEqual(revised.differences[0], historical.differences[0] - 1)
        self.assertAlmostEqual(revised.estimate, 11 - 1 / 18)
        self.assertEqual(revised.p_value, 2 / 2**18)
        print("SIMULATED_REVISION", revised.archive().decode())
        self.assertEqual(
            revised.archive(),
            _DATA.with_name("yates.synthetic.replay.json").read_bytes(),
        )

    def test_public_replay(self) -> None:
        """Bind the empirical result to frozen source bytes and preserve all evidence."""
        raw = _DATA.read_bytes()
        with self.assertRaises(ValueError):
            reproduce(raw + b"\n")
        report = reproduce(raw)
        self.assertEqual(report.currency(raw), "current")
        self.assertEqual(report.currency(raw + b"\n"), "obsolete")
        self.assertAlmostEqual(report.estimate, sum(report.differences) / 18)
        self.assertEqual(len(report.block_means), 6)
        self.assertEqual(report.adjustment, ("pair",))
        self.assertEqual(
            Proposal.model_validate_json(report.model_dump_json()), report
        )
        invalid = report.model_copy(update={"p_value": 1.0 / 262144})
        with self.assertRaises(ValueError):
            Proposal.model_validate_json(invalid.model_dump_json())
        reordered = report.model_copy(
            update={"pair_order": report.pair_order[::-1]}
        )
        with self.assertRaises(ValueError):
            Proposal.model_validate_json(reordered.model_dump_json())
        self.assertEqual(
            report.block_means,
            (34 / 3, 22.25 / 3, 24.75 / 3, 34.5 / 3, 41 / 3, 41.5 / 3),
        )
        for i, block in enumerate(report.block_means):
            self.assertAlmostEqual(report.omissions[i], (66.0 - block) / 5)
        self.assertAlmostEqual(report.estimate, 11)
        self.assertEqual(report.p_value, 2 / 262144)
        self.assertEqual(report.direction, "positive")
        published = _DATA.with_name("yates.replay.json").read_bytes()
        self.assertEqual(verify(raw, published), report)
        with self.assertRaisesRegex(ValueError, "archive"):
            verify(raw, published.replace(b"positive", b"negative"))
        print("FIELD_REPORT", report.archive().decode())


if __name__ == "__main__":
    unittest.main()
