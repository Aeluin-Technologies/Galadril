"""Ensure independent SF10 answer comparisons fail closed."""

import unittest

from eskg.snb.bi.reference import decode, matches


class ReferenceTest(unittest.TestCase):
    """Preserve ordering, integer identity, arity, variants and float tolerance."""

    def test_strict_order(self) -> None:
        expected = [(1, 0.1), (2, 0.2)]
        self.assertTrue(matches(expected, [(1, 0.100001), (2, 0.2)]))
        for actual in (
            list(reversed(expected)),
            [(True, 0.1), (2, 0.2)],
            [(1, 0.1001), (2, 0.2)],
            [(1, 0.1)],
            [(1,), (2,)],
        ):
            self.assertFalse(matches(expected, actual))
        self.assertFalse(matches([(2**60,)], [(2**60 + 1,)]))

    def test_reference_structure(self) -> None:
        line = '15|15a|{"person":"2"}|[{"weight":1.0}]'
        self.assertEqual(decode(line), ("15a", {"person": "2"}, [(1.0,)]))
        for altered in (
            line.replace("15a", "15c"),
            line.replace("15|", "16|"),
            line.replace('"2"', "2"),
            line.replace("1.0", "NaN"),
            line.replace("weight", "score"),
        ):
            with self.assertRaises(ValueError):
                decode(altered)


if __name__ == "__main__":
    unittest.main()
