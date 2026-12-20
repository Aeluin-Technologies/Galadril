"""Exercise the same Kotlin Dryer entry point as the production gate."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from kotlin_dryer import check

_SOURCE = """fun subtotal(prices: List<Int>): Int {
    val amounts = prices.filter { it > 0 }
    val total = amounts.sum()
    return total + 1
}
"""


class DryerControls(TestCase):
    """Distinguish duplicate functions, independent logic and invalid evidence."""

    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.left = Path(directory.name) / "Left.kt"
        self.right = Path(directory.name) / "Right.kt"
        self.left.write_text(_SOURCE, encoding="utf-8")

    def test_renamed_clone_fails_with_both_locations(self) -> None:
        clone = _SOURCE.replace("subtotal", "count").replace("prices", "values")
        self.right.write_text(
            clone.replace("amounts", "items"), encoding="utf-8"
        )
        with self.assertRaisesRegex(
            ValueError, r"1\.000.*Left\.kt:1-5.*Right\.kt:1-5"
        ):
            check([self.left, self.right])

    def test_methods_and_expression_bodies_in_one_file(self) -> None:
        self.left.write_text(
            """class Billing {
    fun first(values: List<Int>) =
        values.filter { it > 0 }
            .map { it * 2 }
            .sum()

    fun second(costs: List<Int>) =
        costs.filter { it > 0 }
            .map { it * 2 }
            .sum()
}
""",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, r"Left\.kt:2-5.*Left\.kt:7-10"):
            check([self.left])

    def test_independent_functions_pass(self) -> None:
        self.right.write_text(
            """fun lookup(key: String): String {
    if (key.isEmpty()) {
        return "missing"
    }
    return key.trim()
}
""",
            encoding="utf-8",
        )
        self.assertEqual(check([self.left, self.right]), 2)

    def test_unparseable_source_fails_even_alongside_valid_source(self) -> None:
        self.right.write_text("fun broken( {", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Right.kt"):
            check([self.left, self.right])

    def test_empty_scope_fails(self) -> None:
        self.left.write_text(
            "interface Api { fun run(): Int\n}\n", encoding="utf-8"
        )
        with self.assertRaisesRegex(ValueError, "no eligible"):
            check([self.left])
