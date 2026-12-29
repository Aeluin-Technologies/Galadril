"""Check the replay worker against independent arithmetic and fixed limits."""

import math
import resource
import runpy
import subprocess
import unittest
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from socket import SHUT_WR, socketpair
from types import SimpleNamespace
from unittest.mock import call, patch

from pydantic import TypeAdapter
from science.allocation.generator import generate
from science.cooperation.isolation import (
    REPLY,
    Panel,
    Reply,
    Result,
    run,
    unpack,
    validate_batch,
)
from science.cooperation.projection import Projected

_EXPOSURES = (0.0, 1.0) * 12
_OUTCOMES = (1.0, 4.0, 2.0, 3.0) * 6


class CommandTest(unittest.TestCase):
    """Cover both the worker command and its channel under test instrumentation."""

    def test_require_one_token_per_reply_and_set_limits(self) -> None:
        panels = (
            Panel("a" * 64, {"A": _EXPOSURES}, _OUTCOMES),
            Panel("b" * 64, {}, _OUTCOMES),
        )
        packet = b"".join(panel.wire + b"\n" for panel in panels)
        for tokens in (b"GG", b"GX", b"G", b""):
            output = BytesIO()
            parent, child = socketpair()
            with (
                self.subTest(tokens=tokens),
                parent,
                child,
                patch("resource.setrlimit") as limits,
                patch("sys.stdin", SimpleNamespace(buffer=BytesIO(packet))),
                patch("sys.stdout", SimpleNamespace(buffer=output)),
                patch("sys.argv", ["isolated_fit", "A", str(child.detach())]),
            ):
                parent.settimeout(2)
                parent.sendall(tokens)
                parent.shutdown(SHUT_WR)
                if tokens == b"GG":
                    runpy.run_module(
                        "science.cooperation.isolated_fit", run_name="__main__"
                    )
                    batch = validate_batch(
                        panels,
                        "A",
                        sha256(packet).hexdigest(),
                        output.getvalue(),
                        1,
                    )
                    self.assertEqual(
                        tuple(r.status for r in batch.results),
                        ("conditional", "provider_error"),
                    )
                else:
                    with self.assertRaisesRegex(ValueError, "execution token"):
                        runpy.run_module(
                            "science.cooperation.isolated_fit",
                            run_name="__main__",
                        )
                    self.assertFalse(output.getvalue())
                for _ in range(tokens.count(b"G")):
                    self.assertEqual(parent.recv(1), b"K")
                self.assertEqual(parent.recv(1), b"")
                self.assertEqual(
                    limits.call_args_list,
                    [
                        call(resource.RLIMIT_CPU, (180, 180)),
                        call(resource.RLIMIT_AS, (8 * 1024**3, 8 * 1024**3)),
                    ],
                )


class FrameTest(unittest.TestCase):
    """Bind the complete blind projection to the immutable common input."""

    def setUp(self) -> None:
        trial = generate(b"public development tests only!!!", "development", 0)
        self.frame = replace(
            Projected.blind(trial.visible), layout=1, audits=(3, 31)
        )
        self.raw = TypeAdapter(Projected).dump_json(self.frame)
        self.source = sha256(self.raw).hexdigest()

    def test_round_trip_complete_projection_and_legacy_null(self) -> None:
        panel = Panel(self.source, {"A": _EXPOSURES}, _OUTCOMES, self.raw)
        payload = panel.wire + b"\n"
        self.assertEqual(unpack(payload, "A"), (panel,))
        self.assertEqual(panel.projection, self.raw)
        self.assertTrue(
            panel.wire.endswith(
                TypeAdapter(str).dump_json(self.raw.decode("utf-8")) + b"]"
            )
        )
        legacy = Panel("a" * 64, {}, _OUTCOMES)
        self.assertTrue(legacy.wire.endswith(b",null]"))
        with self.assertRaises(ValueError):
            unpack(payload + legacy.wire + b"\n", "A")

    def test_scheduler_revalidates_digest_and_reply(self) -> None:
        panel = Panel(self.source, {"A": _EXPOSURES}, _OUTCOMES, self.raw)
        digest = sha256(panel.wire + b"\n").hexdigest()
        result = Result(self.source, "conditional", 2.0, 2.0, 1, 1)
        reply = Reply(digest, "A", (result,), 1, 1)
        raw = REPLY.dump_json(reply)
        batch = validate_batch((panel,), "A", digest, raw, 10)
        self.assertEqual(
            (batch.results, batch.digest, batch.wall_ns),
            ((result,), digest, 10),
        )
        bad = replace(reply, digest="b" * 64)
        forged = replace(
            reply, results=(replace(result, estimate=3.0, direct=3.0),)
        )
        for supplied, wire, wall in (
            (bad.digest, REPLY.dump_json(bad), 10),
            (digest, REPLY.dump_json(forged), 10),
            (digest, raw, 0),
            (digest, raw, 300_000_000_001),
            (digest, b" " * 65537, 10),
        ):
            with self.assertRaises(ValueError):
                validate_batch((panel,), "A", supplied, wire, wall)

    def test_reject_changed_layout_or_audit_under_same_source(self) -> None:
        for frame in (
            replace(self.frame, layout=0),
            replace(self.frame, audits=(3, 30)),
        ):
            with self.assertRaises(ValueError):
                Panel(
                    self.source,
                    {},
                    _OUTCOMES,
                    TypeAdapter(Projected).dump_json(frame),
                )
        panel = Panel(self.source, {}, _OUTCOMES, self.raw)
        changed = panel.wire.replace(b"[3,31]", b"[3,30]")
        self.assertNotEqual(changed, panel.wire)
        with self.assertRaises(ValueError):
            unpack(changed + b"\n", "A")

    def test_reject_invalid_or_noncanonical_even_when_rehashed(self) -> None:
        for raw in (
            self.raw + b" ",
            self.raw.replace(b'"layout":1', b'"layout":2'),
            self.raw.replace(b'"layout":1', b'"layout":true'),
            self.raw.replace(b"[3,31]", b"[3,33]"),
            self.raw[:-1] + b',"responses":[]}',
            self.raw[:-1] + b',"layout":1}',
            b"\xff",
        ):
            self.assertNotEqual(raw, self.raw)
            with self.assertRaises(ValueError):
                Panel(sha256(raw).hexdigest(), {}, _OUTCOMES, raw)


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

    def _reply(
        self, panels: tuple[Panel, ...], results: tuple[Result, ...]
    ) -> None:
        packet = b"".join(panel.wire + b"\n" for panel in panels)
        reply = Reply(sha256(packet).hexdigest(), "A", results, 1, 1)
        child = subprocess.CompletedProcess(
            ["worker"], 0, REPLY.dump_json(reply)
        )
        with patch("subprocess.run", return_value=child):
            self.assertEqual(run(panels, "A").results, results)

    def test_committed_reply_semantics(self) -> None:
        source = "a" * 64
        supported = Result(source, "conditional", 2.0, 2.0, 1, 1)
        constant = Result(source, "no_overlap", None, None, 0, 0)
        tied = replace(constant, status="unresolved")
        absent = replace(constant, status="provider_error")
        near = (math.nextafter(0.5, 0), math.nextafter(0.5, 1)) * 12
        for scores, expected in (
            ({"B": _EXPOSURES}, absent),
            ({"A": (0.0,) * 24}, constant),
            ({"A": (1.0,) * 24}, constant),
            ({"A": (0.5,) + (1.0,) * 23}, tied),
            ({"A": (*_EXPOSURES[:-1], 0.5)}, tied),
            ({"A": near}, supported),
        ):
            panel = Panel(source, scores, _OUTCOMES)
            self._reply((panel,), (expected,))
            for other in (supported, constant, tied, absent):
                if other != expected:
                    with (
                        self.subTest(
                            expected=expected.status, actual=other.status
                        ),
                        self.assertRaises(ValueError),
                    ):
                        self._reply((panel,), (other,))

    def test_unrepresentable_mean_invalidates_reply(self) -> None:
        panel = Panel("a" * 64, {"A": _EXPOSURES}, (1e308,) * 24)
        result = Result(panel.source, "conditional", 0.0, 0.0, 1, 1)
        with self.assertRaisesRegex(ValueError, "Unrepresentable"):
            self._reply((panel,), (result,))

    def test_both_estimates_must_match_each_panel(self) -> None:
        panels = (
            Panel("a" * 64, {"A": _EXPOSURES}, _OUTCOMES),
            Panel(
                "b" * 64,
                {"A": (1.0,) + (0.0,) * 23, "B": _EXPOSURES},
                (7.0,) + (4.0,) * 23,
            ),
        )
        first = Result(panels[0].source, "conditional", 2.0, 2.0, 1, 1)
        second = Result(panels[1].source, "conditional", 3.0, 3.0, 1, 1)
        self._reply(panels, (first, second))
        for a, b in (
            (2.0, 2.0),
            (-3.0, -3.0),
            (3.0 + 1.25e-9, 3.0 + 0.75e-9),
            (3.0 + 0.75e-9, 3.0 + 1.25e-9),
        ):
            forged = replace(second, estimate=a, direct=b)
            with self.subTest(a=a, b=b), self.assertRaises(ValueError):
                self._reply(panels, (first, forged))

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
