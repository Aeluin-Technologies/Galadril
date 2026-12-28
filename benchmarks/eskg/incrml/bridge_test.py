"""A future key may neither displace a selected baseline nor conceal removal."""

import unittest

from eskg.incrml.bridge import transcript
from eskg.incrml.materialize import Snapshot


class BridgeTest(unittest.TestCase):
    def test_latest_uses_event_time_instead_of_file_order(self) -> None:
        from eskg.incrml.bridge import latest

        source = Snapshot(
            7,
            {
                b"x\x002023-07-07T04:05:00Z": b"new",
                b"x\x002023-07-07T04:00:00Z": b"old",
            },
        )
        self.assertEqual(latest(source).records, {b"x": b"new"})
        with self.assertRaises(ValueError):
            latest(Snapshot(7, {b"x\x00bad": b"invalid"}))

    def test_only_a_tie_at_the_final_maximum_is_ambiguous(self) -> None:
        from eskg.incrml.bridge import latest

        tied = {
            b"x\x002023-07-07T04:00Z": b"one",
            b"x\x002023-07-07T04:00:00Z": b"two",
        }
        later = {b"x\x002023-07-07T05:00Z": b"three"}
        for records in (tied | later, later | tied):
            self.assertEqual(
                latest(Snapshot(7, records)).records, {b"x": b"three"}
            )
        with self.assertRaises(ValueError):
            latest(Snapshot(7, tied))

    def test_board_identity_outlives_message(self) -> None:
        from eskg.incrml.traffic import Boards

        parser = Boards(by_board=True)
        first: dict[bytes, bytes] = {}
        second: dict[bytes, bytes] = {}
        body = b"<rssverkeersdata><rss_bord><abbameldanaam>x</abbameldanaam><inDienst>1</inDienst><bevestigde_boodschap><laatst_gewijzigd>t</laatst_gewijzigd></bevestigde_boodschap></rss_bord></rssverkeersdata>"
        parser.project(body, first)
        parser.project(body.replace(b">t<", b">u<"), second)
        self.assertEqual(first.keys(), second.keys())
        self.assertNotEqual(first, second)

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
