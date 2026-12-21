"""Cross-check the reader and image inventories against the pinned catalog."""

import unittest
from pathlib import Path

from inventory import Catalog, names, render

_ROOT = Path(__file__).parent


class MatrixTest(unittest.TestCase):
    def test_generated_names_are_bounded_and_unique(self) -> None:
        catalog = Catalog.model_validate_json(
            (_ROOT / "catalog.json").read_bytes()
        )
        first, second = catalog.components[:2]
        for entries in (
            catalog.components[:0],
            [first, first],
            [second, first],
            [first] * 513,
        ):
            with self.assertRaises(ValueError):
                names(entries)
        generated = render(catalog)
        self.assertNotIn(first.description, generated)
        self.assertNotIn("saslPassword", generated)
        self.assertIn("kafka-source", generated)

    def test_gateway_and_image_contract(self) -> None:
        catalog = Catalog.model_validate_json(
            (_ROOT / "catalog.json").read_bytes()
        )
        self.assertEqual(len(names(catalog.components)), 393)
        self.assertEqual(len(names(catalog.kamelets)), 94)
        components = set(names(catalog.components))
        templates = set(names(catalog.kamelets))
        self.assertTrue(components.isdisjoint(templates))
        self.assertTrue({"direct", "kamelet", "kafka"} <= components)
        seen: set[str] = set()
        rows = (_ROOT / "readers.tsv").read_text().splitlines()
        for row in rows[1:]:
            driver, family, match, jvm, native, simulated, real = row.split(
                "\t"
            )
            self.assertNotIn(driver, seen)
            seen.add(driver)
            self.assertNotIn(driver, templates)
            self.assertEqual(match, "scheme" if driver in components else "-")
            self.assertTrue(family.isalpha())
            self.assertEqual(jvm, "yes")
            self.assertIn(native, ("yes", "no"))
            self.assertIn(simulated, ("both", "none"))
            if simulated == "both":
                self.assertEqual(native, "yes")
            self.assertEqual(real, "none")
        self.assertEqual(len(seen), 39)
        self.assertIn("plugin", seen)
        for engine in ("jvm", "native"):
            schemes = (_ROOT / f"{engine}.txt").read_text().splitlines()
            self.assertEqual(schemes, sorted(set(schemes)))
            self.assertTrue(set(schemes) <= components)
            self.assertTrue({"direct", "kamelet", "kafka"} <= set(schemes))


if __name__ == "__main__":
    unittest.main()
