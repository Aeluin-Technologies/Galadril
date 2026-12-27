"""Cross-check Madrid map repairs against complete RDF recomputation."""

import unittest
from dataclasses import replace

from eskg.gtfs.control import rebuild, repair
from eskg.gtfs.materialize import Data, Rule


class ControlTest(unittest.TestCase):
    def test_change_only_on_parent_and_shared_references(self) -> None:
        maps = (
            Rule("A", "urn:a:{key}", "<urn:p>", reference="label"),
            Rule(
                "B",
                "urn:b:{key}",
                "<urn:q>",
                target="A",
                child="id",
                parent="id",
            ),
            Rule("C", "urn:c:{key}", "<urn:o>", template="urn:v:{key}"),
        )
        base: Data = {
            "A": [{"id": "1", "key": "x y", "label": None}],
            "B": [{"id": "1", "key": "b"}, {"id": None, "key": "missing"}],
            "C": [{"key": "✓"}],
        }
        after: Data = {
            **base,
            "A": [
                {"id": "1", "key": "a", "label": 'line\n"'},
                {"id": "1", "key": "z", "label": "line"},
            ],
        }
        prior = rebuild(base, maps)
        for data in (base, after, {**base, "A": []}):
            repaired, dirty = repair(base, data, maps, prior)
            self.assertEqual(repaired, rebuild(data, maps))
            self.assertEqual(dirty, 0 if data == base else 2)
        damaged = replace(prior[2], sha256="0" * 64)
        failed, _ = repair(base, after, maps, (*prior[:2], damaged))
        self.assertNotEqual(failed, rebuild(after, maps))


if __name__ == "__main__":
    unittest.main()
