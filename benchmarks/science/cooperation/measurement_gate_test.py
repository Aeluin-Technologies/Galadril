"""Refuse incomplete or substituted synthetic transfers before recalculation."""

import unittest
from hashlib import sha256
from io import BytesIO

from science.cooperation.measurement_gate import (
    BASES,
    GROUPS,
    PINS,
    read_wire,
    verify_schedule,
)


class GateTest(unittest.TestCase):
    """Only sealed, complete rosters with the registered schedule can pass."""

    def test_consumes_just_one_frame(self) -> None:
        unit = b"sealed LI transport"
        frame = len(unit).to_bytes(4, "big") + unit
        stream = BytesIO(frame * 2)
        digest = sha256(unit).hexdigest()
        self.assertEqual(read_wire(stream, digest), unit)
        self.assertEqual(stream.read(), frame)
        for raw in (b"", frame[:3], frame[:-1], bytes(4), b"\xff" * 4):
            with self.assertRaises(ValueError):
                _ = read_wire(BytesIO(raw), digest)
        with self.assertRaises(ValueError):
            _ = read_wire(BytesIO(frame), "0" * 64)

    def test_historical_material_cannot_cross_cohorts(self) -> None:
        self.assertEqual(
            set(PINS), {"development", "validation", "replication"}
        )
        with self.assertRaises(ValueError):
            PINS["development"].require_truth(PINS["validation"].truth)
        for pins in PINS.values():
            pins.require_truth(pins.truth)

    def test_each_occurrence_pays_once(self) -> None:
        names = {
            base + "_" + kind
            for base in BASES
            for kind in (
                "hgb",
                "draws",
                "exact",
                "fixed",
                "independent",
                "shared",
            )
        }
        self.assertEqual(len(names), 30)
        self.assertEqual({name for group in GROUPS for name in group}, names)
        self.assertEqual(tuple(map(len, GROUPS)), (10, 10, 10))
        for group in GROUPS:
            trace = [
                (i, group[(i + j) % 10]) for i in range(100) for j in range(10)
            ]
            verify_schedule(group, 100, trace)
            for changed in (
                trace[:-1],
                trace + trace[:1],
                trace[1:] + trace[:1],
            ):
                with self.assertRaises(ValueError):
                    verify_schedule(group, 100, changed)
            with self.assertRaises(ValueError):
                verify_schedule(tuple(reversed(group)), 100, trace)


if __name__ == "__main__":
    unittest.main()
