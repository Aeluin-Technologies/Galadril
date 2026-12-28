"""Admission controls run without importing any third-party scientific code."""

import unittest
from unittest.mock import patch

from science.amarth_inference.audit import ananke_reference


class AnankeAdmissionTest(unittest.TestCase):
    """Distinguish malformed panel questions and unavailable providers."""

    def test_invalid_queries_never_load_the_provider(self) -> None:
        """Reject booleans, invalid bit patterns, aliases and foreign axes."""
        invalid = (
            (-1, 0, 1),
            (64, 0, 1),
            (0, -1, 1),
            (1, 2, 3),
            (9, 0, 0),
            (True, 0, 1),
            (1, False, 2),
            (1, 2, True),
        )
        with patch.object(
            ananke_reference, "_provider", side_effect=AssertionError
        ):
            for question in invalid:
                with (
                    self.subTest(question=question),
                    self.assertRaises(ValueError),
                ):
                    ananke_reference.identify(*question)

    def test_missing_provider_is_never_an_obstruction(self) -> None:
        """Both a bow and a graph of isolates require an actual decision."""
        with patch.object(
            ananke_reference, "_provider", side_effect=ImportError
        ):
            for mask in (0, 9):
                with self.subTest(mask=mask), self.assertRaises(ImportError):
                    ananke_reference.identify(mask, 0, 1)


if __name__ == "__main__":
    unittest.main()
