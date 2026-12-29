"""Contract checks for the fixed-width blind register input."""

import unittest
from dataclasses import fields, replace
from hashlib import sha256

from science.cooperation.adapt_input import Frame, decode

_UID = bytes(range(16))
_AUDITS = b"\x00\x01" * 6
_HEADER = _UID + bytes((1, 0, 32)) + _AUDITS
_PAIR = bytes((7, 15, 31, 6, 14, 30, 29))
_RECORD = _HEADER + _PAIR * 144


class _DerivedBytes(bytes):
    """Distinguish a raw byte string from an overloaded input type."""


class InputTest(unittest.TestCase):
    def test_require_exact_builtin_bytes_and_one_record(self) -> None:
        for raw in (b"", _RECORD[:-1], _RECORD + b"\0", _RECORD * 2):
            with self.subTest(length=len(raw)), self.assertRaises(ValueError):
                decode(raw)
        with self.assertRaises(ValueError):
            decode(_DerivedBytes(_RECORD))

    def test_header_domains_are_separate(self) -> None:
        for index, invalid in ((16, 2), (17, 33), (18, 33)):
            with self.subTest(index=index), self.assertRaises(ValueError):
                decode(
                    _RECORD[:index] + bytes((invalid,)) + _RECORD[index + 1 :]
                )
        for index in range(19, 31):
            with self.subTest(index=index), self.assertRaises(ValueError):
                decode(_RECORD[:index] + b"\x02" + _RECORD[index + 1 :])

    def test_both_receipt_roles_are_checked_for_each_layout(self) -> None:
        for layout in (0, 1):
            raw = _UID + bytes((layout,)) + _RECORD[17:]
            for base in (31, 31 + 12 * 21, 31 + 24 * 21, 1039 - 7):
                for column, limit in enumerate((8, 16, 32, 8, 16, 32, 32)):
                    index = base + column
                    with (
                        self.subTest(layout=layout, index=index),
                        self.assertRaises(ValueError),
                    ):
                        decode(raw[:index] + bytes((limit,)) + raw[index + 1 :])

    def test_frame_cannot_add_labels_or_change_identifier_shape(self) -> None:
        frame = decode(_RECORD)
        for labels in (
            frame.audits[:-1],
            (*frame.audits, 1),
            (False,) * 12,
            (2,) * 12,
        ):
            with self.assertRaises(ValueError):
                replace(frame, audits=labels)
        for uid in ("", "f" * 31, "A" * 32, "z" * 32):
            with self.assertRaises(ValueError):
                replace(frame, uid=uid)

    def test_orientation_labels_are_never_part_of_the_projection(self) -> None:
        frame = decode(_RECORD)
        self.assertEqual(
            tuple(f.name for f in fields(Frame)),
            ("uid", "audits", "projection"),
        )
        self.assertEqual(frame.uid, _UID.hex())
        self.assertEqual(frame.audits, tuple(_AUDITS))
        self.assertEqual(frame.projection.audits, (0, 32))
        self.assertEqual(frame.projection.layout, 1)
        swapped = decode(_RECORD[:19] + bytes(12) + _RECORD[31:])
        self.assertEqual(swapped.projection, frame.projection)
        self.assertNotEqual(swapped.audits, frame.audits)
        other = decode(_UID + bytes((0,)) + _RECORD[17:])
        self.assertEqual(other.projection.layout, 0)
        self.assertEqual(other.projection.sources, frame.projection.sources)

    def test_endpoints_source_and_audit_cut_keep_their_positions(self) -> None:
        raw = bytearray(_RECORD)
        for offset, value in (
            (31, 1),
            (38, 2),
            (45, 3),
            (31 + 11 * 21, 4),
            (31 + 12 * 21, 5),
            (31 + 24 * 21, 6),
            (1039 - 7, 0),
        ):
            raw[offset] = value
        left, right = decode(bytes(raw)).projection.sources
        self.assertEqual(tuple(p.intake[0] for p in left[0]), (1, 2, 3))
        self.assertEqual((left[11][0].intake[0], left[12][0].intake[0]), (4, 5))
        self.assertEqual(right[0][0].intake[0], 6)
        self.assertEqual(right[-1][-1].intake, (0, 15, 31))
        self.assertEqual(right[-1][-1].receipt, (6, 14, 30, 29))

    def test_repeated_codes_have_unique_position_bound_aliases(self) -> None:
        aliases = [
            pair.alias
            for source in decode(_RECORD).projection.sources
            for row in source
            for pair in row
        ]
        self.assertEqual(len(set(aliases)), 144)
        expected = [
            sha256(b"paired-v1" + _UID + bytes((source, row, pair))).hexdigest()
            for source in range(2)
            for row in range(24)
            for pair in range(3)
        ]
        self.assertEqual(aliases, expected)
        other = decode(bytes(16) + _RECORD[16:])
        self.assertNotIn(other.projection.sources[0][0][0].alias, aliases)


if __name__ == "__main__":
    unittest.main()
