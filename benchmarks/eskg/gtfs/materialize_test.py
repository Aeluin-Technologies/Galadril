"""Controls for the read-only raw GTFS seed and mapping projection."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from eskg.gtfs.materialize import Data, Rule, triples
from eskg.gtfs.queries import SolutionBag, bind, result_hash
from eskg.gtfs.seed import parse_rows


class SeedTest(unittest.TestCase):
    def test_spilled_result_preserves_unbound_values_and_duplicates(
        self,
    ) -> None:
        rows = [b"[null]", b"[1]", b"[]", b"[1]"] * 10
        with TemporaryDirectory() as work:
            with SolutionBag(Path(work), limit=17) as bag:
                for row in rows:
                    bag.add(row)
                self.assertEqual(bag.digest(), result_hash(rows))
                self.assertEqual(bag.count, 40)
            self.assertEqual(list(Path(work).iterdir()), [])

    def test_query_parameters_and_bags(self) -> None:
        self.assertIn(
            '"2019-01-15"^^xsd:date',
            bind("%DATE%^^xsd:date", "1", "r", "2019-01-15"),
        )
        with self.assertRaises(ValueError):
            bind("%INJECT%", "1", "r", "2019-01-15")
        with self.assertRaises(ValueError):
            bind("%AGENCYID%", "a }", "r", "2019-01-15")
        self.assertEqual(result_hash([b"a", b"b"]), result_hash([b"b", b"a"]))
        self.assertNotEqual(result_hash([b"a", b"a"]), result_hash([b"a"]))

    def test_mysql_literal_escaping_and_null(self) -> None:
        self.assertEqual(
            list(parse_rows(r"('a,b','d\'e',2.3,NULL),('()',1,'NULL','');")),
            [("a,b", "d'e", "2.3", None), ("()", "1", "NULL", "")],
        )

    def test_invalid_or_truncated_insert_bodies(self) -> None:
        for bad in (
            "(1)",
            "(1); DROP TABLE x;",
            "(');",
            "(1,);",
            "(NULL),;",
            "(f());",
        ):
            with self.assertRaises(ValueError):
                list(parse_rows(bad))

    def test_subject_encoding_join_multiplicity_and_null(self) -> None:
        maps = (
            Rule("A", "http://a/{key}", "<urn:p>", reference="label"),
            Rule(
                "B",
                "http://b/{key}",
                "<urn:q>",
                target="A",
                child="id",
                parent="id",
            ),
        )
        data: Data = {
            "A": [
                {"id": "1", "key": "x y", "label": None},
                {"id": "1", "key": "z", "label": "line\n"},
            ],
            "B": [
                {"id": "1", "key": "b"},
                {"id": None, "key": "missing"},
                {"id": "1", "key": "b"},
            ],
        }
        self.assertCountEqual(
            triples(data, maps),
            [
                '<http://a/z> <urn:p> "line\\n" .',
                "<http://b/b> <urn:q> <http://a/x%20y> .",
                "<http://b/b> <urn:q> <http://a/z> .",
            ],
        )


if __name__ == "__main__":
    unittest.main()
