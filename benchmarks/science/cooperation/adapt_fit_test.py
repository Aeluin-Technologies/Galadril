"""Contract checks for the bounded paired fit action using inert bytes."""

import unittest
from hashlib import sha256
from math import inf, nan
from struct import pack
from time import perf_counter_ns

from paired_effect import Estimate
from science.cooperation.adapt_fit import decode, fit_row


def _seal(raw: bytes) -> bytes:
    return f"{sha256(raw).hexdigest()}\n{raw.hex()}\n".encode("ascii")


def _batch() -> bytes:
    fields = pack(">168d", *([0.0] * 12 + [0.5] * 156))
    return b"".join(i.to_bytes(16) + fields for i in range(1000))


class FitTest(unittest.TestCase):
    """Reject ambiguous encodings, incomplete rosters and invalid measurements."""

    def test_bad_envelope(self) -> None:
        raw = _batch()
        wire = _seal(raw)
        for candidate in (
            wire[:-1],
            wire + b"\n",
            wire[:64].upper() + wire[64:],
            wire[:64] + b" " + wire[65:],
            wire[:65] + wire[65:].upper(),
            wire[:65] + b"ff" + wire[67:],
            _seal(raw[:-1360]),
            _seal(raw + bytes(1360)),
            _seal(raw[:1360] + raw[:-1360]),
        ):
            with self.assertRaises(ValueError):
                _ = decode(candidate)

    def test_invalid_floats(self) -> None:
        raw = _batch()
        for offset, value in (
            (16, inf),
            (104, nan),
            (112, -0.01),
            (1352, 1.01),
        ):
            with self.assertRaises(ValueError):
                _ = decode(
                    _seal(raw[:offset] + pack(">d", value) + raw[offset + 8 :])
                )

    def test_rotation_and_hard_tie(self) -> None:
        """Log each independent invocation without opening a real outcome."""
        raw = _batch()
        values = [i / 16 for i in range(13)]
        values[10] = 0.5
        raw = (
            raw[:112]
            + b"".join(pack(">12d", *([p] * 12)) for p in values)
            + raw[1360:]
        )
        digest, panels = decode(_seal(raw))
        self.assertEqual(digest, sha256(raw).hexdigest())
        self.assertEqual(len(panels), 1000)
        self.assertEqual(panels[-1].uid, (999).to_bytes(16).hex())
        calls: list[tuple[float, float]] = []

        def capture(
            q: tuple[float, ...], d: tuple[float, ...], eta: float
        ) -> Estimate:
            self.assertEqual(q, (q[0],) * 12)
            self.assertEqual(d, (0.0,) * 12)
            calls.append((q[0], eta))
            return Estimate(0.0, -1.0, 1.0, 0.5)

        totals: dict[str, int] = {}
        estimates = fit_row(
            panels[0], 17, totals, perf_counter_ns() + 10**10, capture
        )
        expected = [(p, 0.0) for p in values] + [
            (0.0, 0.0),
            (0.5, 0.5),
            (0.5, 1.0),
        ]
        self.assertEqual(calls, expected[1:] + expected[:1])
        self.assertEqual(
            tuple(estimates),
            (
                "first",
                "limited",
                "history",
                "challenge",
                "critical",
                "current",
                "draws",
                "conditional",
                "exact",
                "calibrated",
                "adaptive",
                "without_li",
                "without_history",
                "hard",
                "semi",
                "joint",
            ),
        )
        self.assertEqual(set(totals), set(estimates))
        self.assertEqual(totals["semi"], estimates["semi"]["cpu_ns"])

        with self.assertRaises(TimeoutError):
            _ = fit_row(panels[0], 0, totals, 0, capture)
        totals["first"] = 600_000_000_001
        with self.assertRaises(TimeoutError):
            _ = fit_row(
                panels[0], 0, totals, perf_counter_ns() + 10**10, capture
            )


if __name__ == "__main__":
    _ = unittest.main()
