"""Contracts for the scale-100 transport join."""

import unittest
from io import BytesIO

from eskg.gtfs.formats import join, stop_visits, trip_routes


class FormatsTest(unittest.TestCase):
    def test_exact_join_and_multiplicity(self) -> None:
        trips = trip_routes(
            b"<Category><Record><trip_id>T</trip_id><route_id>R</route_id></Record></Category>"
        )
        for visits in range(1, 21):
            payload = (
                b"["
                + b",".join([b'{"trip_id":"T","stop_id":"S"}'] * visits)
                + b"]"
            )
            self.assertEqual(
                join({"R"}, trips, {"S"}, stop_visits(BytesIO(payload))),
                {"R": visits},
            )

    def test_invalid_key_or_missing_parent_fails(self) -> None:
        for missing in (
            b"{}",
            b'{"trip_id":"T","stop_id":null}',
            b'{"trip_id":"T","stop_id":1}',
        ):
            with self.assertRaises(ValueError):
                list(stop_visits(BytesIO(b"[" + missing + b"]")))
        with self.assertRaises(ValueError):
            join({"R"}, {"T": "R"}, {"S"}, iter([("T", "wrong")]))
        with self.assertRaises(ValueError):
            join({"R"}, {"T": "wrong"}, {"S"}, iter([("T", "S")]))

    def test_xml_keys_unambiguous(self) -> None:
        row = b"<Record><trip_id>T</trip_id><route_id>R</route_id></Record>"
        for bad in (
            row * 2,
            row.replace(b"</trip_id>", b"</trip_id><trip_id>B</trip_id>"),
            b"<Record/>",
        ):
            with self.assertRaises(ValueError):
                trip_routes(b"<Category>" + bad + b"</Category>")


if __name__ == "__main__":
    unittest.main()
