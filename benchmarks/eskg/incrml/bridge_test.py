"""A future key may neither displace a selected baseline nor conceal removal."""

import unittest

from eskg.incrml.bridge import transcript
from eskg.incrml.materialize import Snapshot


class BridgeTest(unittest.TestCase):
    def test_select_once_and_track_changes(self) -> None:
        base = {bytes([i]): b"base" for i in range(16)}
        changed = dict(base)
        changed[bytes([0])] = b"new"
        changed.pop(bytes([1]))
        changed[b"new key"] = b"base"
        frames = (Snapshot(0, base), Snapshot(1, changed), Snapshot(2, {}))
        rows = transcript(frames).decode().splitlines()
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[1].split()[:2], ["65535", "0"])
        present, different = map(int, rows[2].split()[:2])
        self.assertEqual(present.bit_count(), 15)
        self.assertEqual(different.bit_count(), 1)
        self.assertEqual(rows[3].split()[:2], ["0", "0"])
        with self.assertRaises(ValueError):
            transcript((Snapshot(0, {}),))


if __name__ == "__main__":
    unittest.main()
