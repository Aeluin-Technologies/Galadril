"""Check historical discharge comparisons and both real delivery paths."""

import math
import unittest
from unittest.mock import patch

from science.causal_memory import transfer_record
from science.causal_memory.delivery import read_flat, read_journal
from science.causal_memory.transfer_record import deliver, order

_LOWER = b"1\tlower\tput\tobserve\tx\ty\tflow\tpos\t1\t2\tprior\n"
_HIGHER = b"1\tlower\tput\tobserve\ty\tx\tflow\tpos\t1\t2\tprior\n"


class TransferRecordTest(unittest.TestCase):
    """Keep unknown, refused and reversed observations distinct."""

    def test_exact_ties_and_empty_histories_abstain(self) -> None:
        self.assertEqual(order((), ()), -1)
        self.assertEqual(order((1.0, 3.0), (2.0, 2.0)), -1)
        self.assertEqual(order((1e16, 1.0, -1e16), (0.0, 1.0, 0.0)), -1)

    def test_reversal_and_adjacent_floats(self) -> None:
        low = (1.0,)
        high = (math.nextafter(1.0, math.inf),)
        self.assertEqual(order(low, high), 1)
        self.assertEqual(order(high, low), 0)

    def test_invalid_windows_and_non_binary_signs(self) -> None:
        for bad in ((), (math.inf,), (-math.inf,), (math.nan,), (True,)):
            with self.assertRaises(ValueError):
                _ = order(bad, (1.0,))
            with self.assertRaises(ValueError):
                _ = order((1.0,), bad)
        for sign in (-1, 2, True, False):
            with self.assertRaises(ValueError):
                _ = deliver(sign)

    def test_both_real_readers_receive_only_the_positive_observation(
        self,
    ) -> None:
        for expected, row in ((1, _LOWER), (0, _HIGHER)):
            payload = b"1\t1\tnone\n" + row

            with (
                patch.object(
                    transfer_record, "read_flat", wraps=read_flat
                ) as f,
                patch.object(
                    transfer_record, "read_journal", wraps=read_journal
                ) as j,
            ):
                sign, flat, journal = deliver(expected)
            f.assert_called_once_with(payload)
            j.assert_called_once_with(payload)
            self.assertEqual(sign, expected)
            self.assertGreaterEqual(flat, 0)
            self.assertGreaterEqual(journal, 0)

    def test_one_missing_release_blocks_the_order(self) -> None:
        for reader in ("read_flat", "read_journal"):
            with patch.object(transfer_record, reader, return_value=b""):
                with self.assertRaises(ValueError):
                    _ = deliver(0)

    def test_unrepresentable_total_is_invalid(self) -> None:
        with self.assertRaises(ValueError):
            _ = order((1e308, 1e308), (1.0, 1.0))

    def test_denial_is_never_an_order_or_an_abstention(self) -> None:
        def deny(frame: bytes) -> bytes:
            return read_journal(frame.replace(b"\tnone\n", b"\tprior\n"))

        with patch.object(transfer_record, "read_journal", new=deny):
            with self.assertRaises(PermissionError):
                _ = deliver(1)

    def test_even_matching_wrong_or_absent_rows_fail(self) -> None:
        for response in (b"", _HIGHER, _LOWER.replace(b"observe", b"edge")):
            with (
                patch.object(
                    transfer_record, "read_flat", return_value=response
                ),
                patch.object(
                    transfer_record, "read_journal", return_value=response
                ),
                self.assertRaises(ValueError),
            ):
                _ = deliver(1)


if __name__ == "__main__":
    _ = unittest.main()
