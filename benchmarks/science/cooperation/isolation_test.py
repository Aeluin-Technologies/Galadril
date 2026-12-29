"""Check the replay worker against independent arithmetic and fixed limits."""

import math
import subprocess
import unittest
from dataclasses import replace
from hashlib import sha256
from unittest.mock import patch

from science.cooperation.isolation import (
    REPLY,
    Panel,
    Reply,
    Result,
    run,
    unpack,
)

_EXPOSURES = (0.0, 1.0) * 12
_OUTCOMES = (1.0, 4.0, 2.0, 3.0) * 6


class IsolationTest(unittest.TestCase):
    def test_equal_input_and_explicit_refusals(self) -> None:
        scores = {"A": _EXPOSURES, "B": (0.5,) * 24}
        first = Panel("a" * 64, scores, _OUTCOMES)
        scores.clear()
        first.scores.clear()
        second = Panel("b" * 64, {"A": (0.0,) * 24}, _OUTCOMES)
        control = run((first, second), "A")
        alternative = run(
            (
                Panel(
                    first.source,
                    dict(reversed(tuple(first.scores.items()))),
                    _OUTCOMES,
                ),
                second,
            ),
            "B",
        )
        self.assertEqual(control.digest, alternative.digest)
        self.assertEqual(len(control.digest), 64)
        fitted, constant = control.results
        self.assertEqual(fitted.status, "conditional")
        self.assertIsNotNone(fitted.estimate)
        self.assertIsNotNone(fitted.direct)
        if fitted.estimate is None or fitted.direct is None:
            self.fail("Missing complete-cohort estimate")
        self.assertAlmostEqual(fitted.estimate, 2.0, delta=1e-9)
        self.assertAlmostEqual(fitted.direct, 2.0, delta=1e-9)
        self.assertGreater(min(fitted.amarth_ns, fitted.direct_ns), 0)
        tied, omitted = alternative.results
        self.assertEqual(
            (constant.status, tied.status, omitted.status),
            ("no_overlap", "unresolved", "provider_error"),
        )
        for refusal in (constant, tied, omitted):
            self.assertEqual(
                (
                    refusal.estimate,
                    refusal.direct,
                    refusal.amarth_ns,
                    refusal.direct_ns,
                ),
                (None, None, 0, 0),
            )
        for report in (control, alternative):
            report.costs.clear()
            for field in ("cpu_ns", "wall_ns", "rss_kib"):
                self.assertGreater(report.costs[field], 0)
            self.assertLessEqual(report.costs["cpu_ns"], 180_000_000_000)
            self.assertLessEqual(report.costs["wall_ns"], 300_000_000_000)

    def test_reject_invalid_or_oversized_packets_before_dispatch(self) -> None:
        with patch(
            "subprocess.run", side_effect=AssertionError("unexpected dispatch")
        ):
            panels = tuple(
                Panel(f"{i:064x}", {}, _OUTCOMES) for i in range(201)
            )
            for bad in ((), panels, panels[:1] * 2):
                with self.assertRaises(ValueError):
                    run(bad, "A")
            for key in ("", "a0", "é", "a" * 33):
                with self.assertRaises(ValueError):
                    run(panels[:1], key)
                with self.assertRaises(ValueError):
                    Panel(panels[0].source, {key: _EXPOSURES}, _OUTCOMES)
            keys = tuple(
                "a" * (i // 26 + 1) + chr(97 + i % 26) for i in range(65)
            )
            with self.assertRaises(ValueError):
                Panel(
                    panels[0].source, dict.fromkeys(keys, _EXPOSURES), _OUTCOMES
                )
            disjoint = tuple(
                Panel(p.source, {k: _EXPOSURES}, _OUTCOMES)
                for p, k in zip(panels[:65], keys, strict=True)
            )
            with self.assertRaises(ValueError):
                run(disjoint, keys[0])
            for bad_row in (
                _EXPOSURES[1:],
                (math.nan,) * 24,
                (-0.1,) * 24,
                (1.1,) * 24,
            ):
                with self.assertRaises(ValueError):
                    Panel(panels[0].source, {"A": bad_row}, _OUTCOMES)
            for bad_y in (_OUTCOMES[1:], (math.inf,) * 24):
                with self.assertRaises(ValueError):
                    Panel(panels[0].source, {}, bad_y)

    def test_refuse_substitution_even_at_valid_size(self) -> None:
        panel = Panel("a" * 64, {}, _OUTCOMES)
        packet = panel.wire + b"\n"
        self.assertEqual(unpack(packet, "A"), (panel,))
        with self.assertRaises(ValueError):
            unpack(packet[:-1] + b" \n", "A")
        missing = Result(panel.source, "provider_error", None, None, 0, 0)
        valid = Reply(sha256(packet).hexdigest(), "A", (missing,), 1, 1)
        for reply in (
            replace(valid, digest="b" * 64),
            replace(valid, selector="B"),
            replace(valid, results=()),
            replace(valid, results=(replace(missing, source="b" * 64),)),
            replace(valid, results=(replace(missing, status="no_overlap"),)),
            replace(valid, cpu_ns=180_000_000_001),
            replace(valid, rss_kib=8 * 1024 * 1024 + 1),
        ):
            with (
                self.subTest(reply=reply),
                patch(
                    "subprocess.run",
                    return_value=subprocess.CompletedProcess(
                        ["worker"], 0, REPLY.dump_json(reply)
                    ),
                ),
                self.assertRaises(ValueError),
            ):
                run((panel,), "A")

    def test_truncated_reply_invalidates_the_entire_selector(self) -> None:
        panel = Panel("a" * 64, {}, _OUTCOMES)
        with (
            patch(
                "subprocess.run",
                return_value=subprocess.CompletedProcess(["worker"], 0, b"{}"),
            ),
            self.assertRaises(ValueError),
        ):
            run((panel,), "A")


if __name__ == "__main__":
    unittest.main()
