"""Fixed controls for two independent readers of the same synthetic archive."""

import unittest
from subprocess import CompletedProcess, TimeoutExpired
from unittest.mock import patch

from science.causal_memory.delivery import read_flat, read_journal

_FIRST = b"1\ta\tput\tedge\tx\ty\tday\tpos\t1\t51\talpha\n"
_OTHER = b"1\tb\tput\tedge\tx\ty\tday\tneg\t1\t101\tbeta\n"
_REVISED = b"2\ta\tput\trelation\tz\ty\tnight\tneg\t41\t101\tgamma\n"
_DROP = b"3\ta\tdrop\trelation\tz\ty\tnight\tneg\t41\t101\tdelta\n"
_HISTORY = _FIRST + _OTHER + _REVISED + _DROP


def _frame(cut: int, tick: int, source: str = "none") -> bytes:
    return f"{cut}\t{tick}\t{source}\n".encode("ascii") + _HISTORY


class DeliveryTest(unittest.TestCase):
    """Check independent oracles rather than agreement alone."""

    def test_select_latest_before_filtering_and_keep_opposing_rows(
        self,
    ) -> None:
        for reader in (read_flat, read_journal):
            for cut, tick, expected in (
                (1, 50, _FIRST + _OTHER),
                (1, 51, _OTHER),
                (2, 40, _OTHER),
                (2, 41, _REVISED + _OTHER),
                (3, 100, _OTHER),
            ):
                with self.subTest(reader=reader.__name__, cut=cut, tick=tick):
                    self.assertEqual(reader(_frame(cut, tick)), expected)
            self.assertEqual(reader(b"1\t51\tnone\n" + _FIRST), b"")

    def test_refuse_all_consumed_sources_without_future_influence(self) -> None:
        for reader in (read_flat, read_journal):
            self.assertEqual(reader(_frame(1, 1, "gamma")), _FIRST + _OTHER)
            self.assertEqual(reader(_frame(2, 41, "delta")), _REVISED + _OTHER)
            for cut, source in (
                (1, "beta"),
                (2, "alpha"),
                (3, "gamma"),
                (3, "delta"),
            ):
                with self.assertRaises(PermissionError):
                    _ = reader(_frame(cut, 1, source))

    def test_validate_the_full_frame_even_after_the_cut(self) -> None:
        frame = _frame(1, 50)
        for malformed in (
            frame[:-1],
            frame.replace(b"101", b"0101"),
            frame.replace(b"3\ta", b"4\ta"),
            frame.replace(b"delta", b"gamma"),
            frame.replace(b"drop\trelation", b"drop\tedge"),
            frame.replace(_FIRST + _OTHER, _OTHER + _FIRST),
            frame + _FIRST.replace(b"1\ta", b"4\ta"),
            _frame(4, 1),
            _frame(1, 101),
        ):
            with self.assertRaises(ValueError):
                _ = read_flat(malformed)
            with self.assertRaises(PermissionError):
                _ = read_journal(malformed)

    def test_technical_failures_never_look_like_a_scientific_refusal(
        self,
    ) -> None:
        command = ["peer"]
        with patch("subprocess.run", side_effect=TimeoutExpired(command, 1)):
            with self.assertRaises(RuntimeError):
                _ = read_journal(_frame(1, 1))
        failure = CompletedProcess(command, 2, b"private", b"private")
        with patch("subprocess.run", return_value=failure):
            with self.assertRaises(RuntimeError) as raised:
                _ = read_journal(_frame(1, 1))
            self.assertNotIn("private", str(raised.exception))


if __name__ == "__main__":
    _ = unittest.main()
