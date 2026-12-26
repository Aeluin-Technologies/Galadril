"""No indicator of station identity, time period or truth reaches the worker."""

from datetime import datetime, timedelta
from unittest import TestCase, main

from science.amarth_eval.river import check_pin, decode, encode
from science.river_eval import Series


class ReplayTest(TestCase):
    def test_histories_and_orientation(self) -> None:
        matrix = decode(b"1 2 1\n1 2 2\n3 3 2\n")
        self.assertEqual(matrix, ((0, 0, 0), (1, 0, 0), (0, 0, 0)))
        for malformed in (
            b"1 2 0\n",
            b"1 2 4\n",
            b"1 2 1\n1 2 1\n",
            b"4 2 1\n",
        ):
            with self.assertRaises(ValueError):
                decode(malformed)

    def test_shift_and_cadence(self) -> None:
        def series(year: int, step: int) -> Series:
            times = tuple(
                (datetime(year, 1, 1) + timedelta(hours=i * step)).isoformat()
                for i in range(64)
            )
            return Series(timestamps=times, values=((1.0, 2.0, 3.0),) * 64)

        self.assertEqual(encode(series(2023, 6)), encode(series(2024, 6)))
        with self.assertRaises(ValueError):
            encode(series(2023, 12))
        with self.assertRaises(ValueError):
            check_pin(b"poison", "0" * 64)


if __name__ == "__main__":
    main()
