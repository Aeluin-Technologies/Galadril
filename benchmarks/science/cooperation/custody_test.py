"""Only the committed validation family may be opened by this runner."""

import unittest
from hashlib import sha256

from science.cooperation.custody import coordinates, read_seed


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

    def test_no_test_or_partial_release(self) -> None:
        for name in ("test", "validation.1", "200", "0", "1000"):
            with self.assertRaises(ValueError):
                coordinates(name)
        for label in ("2", "100"):
            family, count, _ = coordinates(label)
            self.assertEqual((family, count), ("development", int(label)))


if __name__ == "__main__":
    unittest.main()
