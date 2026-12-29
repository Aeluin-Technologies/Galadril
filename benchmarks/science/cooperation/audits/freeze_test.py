"""Reject score substitutions, projection reorderings and changed cuts."""

import unittest
from dataclasses import replace

from science.allocation.generator import generate
from science.cooperation.audits.freeze import fixture, freeze
from science.cooperation.projection import Projected


class FreezeTest(unittest.TestCase):
    """Use only the first public synthetic frame for rejection controls."""

    def test_digest_and_binding(self) -> None:
        frame = Projected.blind(
            generate(
                b"public development tests only!!!", "development", 0
            ).visible
        )
        raw = fixture()
        with self.assertRaisesRegex(ValueError, "Unregistered"):
            freeze((frame,) * 100, raw + b" ")
        with self.assertRaisesRegex(ValueError, "Challenged"):
            freeze((replace(frame, layout=1 - frame.layout),) * 100, raw)
        with self.assertRaisesRegex(ValueError, "Challenged|historical"):
            freeze((frame,) * 100, raw)


if __name__ == "__main__":
    unittest.main()
