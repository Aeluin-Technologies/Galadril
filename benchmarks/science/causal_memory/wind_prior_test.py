"""Independent index checks for every admitted wind manipulator."""

import unittest
from unittest.mock import patch

from science.causal_memory import wind_prior
from science.causal_memory.delivery import read_flat, read_journal
from science.causal_memory.wind_prior import SENSORS, advice


class WindPriorTest(unittest.TestCase):
    """Require exact candidate preservation by both real delivery paths."""

    def test_fixed_order_and_complete_engineering_table(self) -> None:
        self.assertEqual(
            SENSORS,
            (
                "current_in",
                "current_out",
                "rpm_in",
                "rpm_out",
                "pressure_upwind",
                "pressure_downwind",
                "pressure_ambient",
                "pressure_intake",
                "mic",
                "signal_1",
                "signal_2",
            ),
        )
        for expected, sources in (
            ((0,), ("v_in", "osr_in")),
            ((1,), ("v_out", "osr_out")),
            ((2,), ("res_in",)),
            ((3,), ("res_out",)),
            ((4,), ("osr_upwind",)),
            ((5,), ("osr_downwind",)),
            ((6,), ("osr_ambient",)),
            ((7,), ("osr_intake",)),
            ((8,), ("osr_mic", "v_mic")),
            ((9,), ("osr_1", "v_1", "pot_1")),
            ((10,), ("osr_2", "v_2", "pot_2")),
            ((0, 2), ("load_in",)),
            ((1, 3), ("load_out",)),
            ((4, 5, 6, 7), ("hatch",)),
        ):
            for source in sources:
                with self.subTest(source=source):
                    self.assertEqual(advice(source), expected)

    def test_single_source_candidates_only(self) -> None:
        frame = (
            b"1\t1\tnone\n"
            b"1\tc0\tput\tcandidate\tload_in\tcurrent_in\twind\tpos\t1\t2\tdesign\n"
            b"1\tc1\tput\tcandidate\tload_in\trpm_in\twind\tpos\t1\t2\tdesign\n"
        )
        with (
            patch.object(wind_prior, "read_flat", wraps=read_flat) as flat,
            patch.object(
                wind_prior, "read_journal", wraps=read_journal
            ) as peer,
        ):
            self.assertEqual(advice("load_in"), (0, 2))
        flat.assert_called_once_with(frame)
        peer.assert_called_once_with(frame)

    def test_unknown_sources_never_reach_the_readers(self) -> None:
        with (
            patch.object(wind_prior, "read_flat") as flat,
            patch.object(wind_prior, "read_journal") as peer,
        ):
            for source in ("", "HATCH", "pot_mic", "v_3", "mic", "hatch\n"):
                with self.assertRaises(ValueError):
                    _ = advice(source)
        flat.assert_not_called()
        peer.assert_not_called()

    def test_refusal_and_alteration_never_become_advice(self) -> None:
        for reader in ("read_flat", "read_journal"):
            with patch.object(wind_prior, reader, side_effect=PermissionError):
                with self.assertRaises(PermissionError):
                    _ = advice("hatch")
            with patch.object(wind_prior, reader, return_value=b""):
                with self.assertRaises(ValueError):
                    _ = advice("hatch")
        with (
            patch.object(wind_prior, "read_flat", return_value=b""),
            patch.object(wind_prior, "read_journal", return_value=b""),
            self.assertRaises(ValueError),
        ):
            _ = advice("hatch")


if __name__ == "__main__":
    _ = unittest.main()
