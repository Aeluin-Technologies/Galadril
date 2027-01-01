"""Boundary checks for last-state and strict pre-alarm worker views."""

import unittest

from science.causrca_eval.clock_view import project

_EARLY = (
    b"time_s,node,value,type\r\n"
    b"0.001,v000,False,Binary\r\n"
    b"1,v004,True,Alarm\r\n"
    b"1.998,v001,False,Binary\r\n"
)
_RESET = b"2,v006,False,Alarm\r\n"


class ViewTest(unittest.TestCase):
    """Keep alarm resets in the support calculation regardless of activity."""

    def test_tied_earlier_and_later(self) -> None:
        raw = (
            _EARLY
            + b"2.000,v000,True,Binary\r\n"
            + _RESET
            + b"2.001,v002,True,Binary\r\n"
        )
        plan, view = project(raw, ("x1",))
        self.assertEqual(plan.tied, {"x0"})
        self.assertEqual(plan.no_prior, {"x2"})
        self.assertEqual(view, _EARLY + _RESET)
        with self.assertRaises(ValueError):
            project(raw, ("x1", "x0"))

    def test_no_previous_candidate_preserves_all_bytes(self) -> None:
        raw = _EARLY + _RESET + b"2,v002,True,Binary\r\n"
        self.assertEqual(project(raw, ("x0", "x1"))[1], raw)
        with self.assertRaises(ValueError):
            project(raw.replace(b"v002", b"v004"), ("x0", "x1"))


if __name__ == "__main__":
    _ = unittest.main()
