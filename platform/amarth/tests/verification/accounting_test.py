"""Audit one known decision table without accessing any historical response."""

from fractions import Fraction
from unittest import TestCase, main

from amarth.reassessment.authority import Scope
from verification.accounting import Study, audit

_SCOPE = Scope("test", "fixed", "sharp", 1, "b" * 64)


class CostTest(TestCase):
    """Use exact checks for disclosure prices on finite control inputs."""

    def test_equal(self) -> None:
        """Six equal positives require all six confirmations regardless of order."""
        report = audit(Study(_SCOPE, (1,) * 6))
        self.assertEqual(report["full"], "refuted")
        self.assertEqual(report["uniform"], "6")

    def test_nonintegral(self) -> None:
        """A single opposite sign makes non-rejection certain once both signs appear."""
        report = audit(Study(_SCOPE, (1, 1, -1, 1, 1, 1)))
        self.assertEqual(report["full"], "not_refuted")
        self.assertEqual(
            report["uniform"], str(Fraction(2 + 2 + 3 + 4 + 5 + 6, 6))
        )

    def test_zero(self) -> None:
        """Zero gaps carry no charge and cannot reveal the orientation."""
        report = audit(Study(_SCOPE, (0, 0, 0)))
        self.assertEqual(report["full_disclosures"], 0)
        self.assertEqual(report["uniform"], "0")
        self.assertEqual(report["reference_size"], 8)
        self.assertEqual(report["full"], "not_refuted")


if __name__ == "__main__":
    main()
