"""Exercise the physical rotation and cleanup of a partially completed wave."""

import os
import socket
import subprocess
import unittest
from unittest.mock import patch

from science.cooperation.isolation import Panel
from science.cooperation.rotation import rotating


def _panels() -> tuple[Panel, ...]:
    return tuple(
        Panel(
            f"{i:064x}",
            {"A": (0.0, 1.0) * 12, "B": (0.5,) * 24},
            (1.0, 4.0, 2.0, 3.0) * 6,
        )
        for i in range(3)
    )


class _Stalled:
    """Hold the inherited descriptor open but never acknowledge a command."""

    def __init__(self, fd: int) -> None:
        self.socket = socket.socket(fileno=os.dup(fd))
        self.killed = False
        self.reaped = False

    def poll(self) -> int | None:
        return None

    def kill(self) -> None:
        self.killed = True
        self.socket.close()

    def wait(self) -> int:
        self.reaped = True
        return -9


class RotationTest(unittest.TestCase):
    def test_real_workers_acknowledge_in_environment_order(self) -> None:
        order: list[tuple[int, str]] = []
        reports = rotating(
            _panels(),
            ("A", "B"),
            record=lambda i, name: order.append((i, name)),
        )
        self.assertEqual(
            order, [(0, "A"), (0, "B"), (1, "B"), (1, "A"), (2, "A"), (2, "B")]
        )
        self.assertEqual(tuple(reports), ("A", "B"))
        self.assertEqual(reports["A"].digest, reports["B"].digest)
        self.assertEqual(
            tuple(r.status for r in reports["A"].results), ("conditional",) * 3
        )
        self.assertEqual(
            tuple(r.status for r in reports["B"].results), ("unresolved",) * 3
        )

    def test_deadline_and_partial_launch_reap_every_child(self) -> None:
        self._failure(False)
        self._failure(True)

    def _failure(self, fail_second: bool) -> None:
        children: list[_Stalled] = []
        order: list[tuple[int, str]] = []

        def launch(args: list[str], **_kwargs: object) -> _Stalled:
            if fail_second and children:
                raise OSError("second launch failed")
            child = _Stalled(int(args[2]))
            children.append(child)
            return child

        with (
            self.subTest(fail_second=fail_second),
            patch("subprocess.Popen", side_effect=launch),
            patch("science.cooperation.rotation._LIMIT_NS", 250_000_000),
            self.assertRaises(
                OSError if fail_second else subprocess.TimeoutExpired
            ),
        ):
            rotating(
                _panels(),
                ("A", "B"),
                record=lambda i, name: order.append((i, name)),
            )
        self.assertEqual(order, [])
        self.assertEqual(len(children), 1 if fail_second else 2)
        for child in children:
            self.assertTrue(child.killed and child.reaped)
            self.assertEqual(child.socket.fileno(), -1)

    def test_reject_unsolicited_ack_before_recording(self) -> None:
        def launch(args: list[str], **_kwargs: object) -> _Stalled:
            child = _Stalled(int(args[2]))
            child.socket.sendall(b"K")
            return child

        order: list[tuple[int, str]] = []
        with (
            patch("subprocess.Popen", side_effect=launch),
            patch("science.cooperation.rotation._LIMIT_NS", 250_000_000),
            self.assertRaises(ValueError),
        ):
            rotating(
                _panels(),
                ("A",),
                record=lambda i, name: order.append((i, name)),
            )
        self.assertEqual(order, [])

    def test_reject_ambiguous_orders_before_launch(self) -> None:
        panels = _panels()
        with patch(
            "subprocess.Popen", side_effect=AssertionError("unexpected launch")
        ):
            for names in (
                (),
                ("A", "A"),
                ("!bad",),
                tuple(chr(65 + i) for i in range(13)),
            ):
                with self.assertRaises(ValueError):
                    rotating(panels, names)
            with self.assertRaises(ValueError):
                rotating(panels[:1] * 2, ("A",))


if __name__ == "__main__":
    unittest.main()
