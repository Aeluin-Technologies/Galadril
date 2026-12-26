"""Synthetic in-process Metal instrumentation tests."""

import sys
import unittest

from meter.metal import allocated_bytes


class MetalTest(unittest.TestCase):
    def test_device_or_explicit_refusal(self) -> None:
        if sys.platform == "darwin":
            self.assertGreaterEqual(allocated_bytes(), 0)
        else:
            with self.assertRaises(RuntimeError):
                allocated_bytes()


if __name__ == "__main__":
    unittest.main()
