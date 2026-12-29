"""Only the committed validation family may be opened by this runner."""

import unittest
from hashlib import sha256

from science.cooperation.custody import coordinates, read_seed, replication


class CustodyTest(unittest.TestCase):
    def test_commitment_is_checked_before_release(self) -> None:
        key = bytes(range(32))
        digest = sha256(key).hexdigest()
        line = key.hex().encode() + b"\n"
        self.assertEqual(read_seed(line, digest), key)
        for substituted in (
            b"",
            line[:-1],
            line.upper(),
            line * 2,
            b"0" * 64 + b"\n",
        ):
            with self.assertRaises(ValueError):
                read_seed(substituted, digest)

    def test_replication_rejects_reuse_and_noncanonical_seeds(self) -> None:
        """Keep the original runner closed and reject any uncommitted panel."""
        with self.assertRaises(ValueError):
            coordinates("replicate_validation")
        for raw in (b"", b"0" * 64 + b"\n", b"a" * 64 + b"\n\n"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                replication(raw)

    def test_smoke_is_unavailable_to_the_interval_runner(self) -> None:
        for label in ("1", "2", "smoke", "01", " 1", "2\n"):
            with self.subTest(label=label), self.assertRaises(ValueError):
                coordinates(label)

    def test_no_test_or_partial_release(self) -> None:
        for name in ("test", "validation.1", "200", "0", "1000"):
            with self.assertRaises(ValueError):
                coordinates(name)
        self.assertEqual(
            coordinates("100"),
            ("development", 100, b"public development tests only!!!"),
        )


if __name__ == "__main__":
    unittest.main()
