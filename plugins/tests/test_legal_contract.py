"""Verifies the request constraints shared by the legal tool adapters."""

import unittest
from datetime import date

from galadril_plugins.recours_contentieux_administratif.research.legal import (
    DecisionSearch,
    NormRead,
)
from pydantic import ValidationError


class LegalContractTest(unittest.TestCase):
    """Exercises criteria, date ordering and mutually exclusive identifiers."""

    def test_accepts_each_independent_filter_without_a_query(self) -> None:
        filters = (
            {"solution": ["REJET"]},
            {"seat": ["Paris"]},
            {"formation": ["civil"]},
            {"publication": ["published"]},
            {"legal_domain": ["civil"]},
            {"legal_instrument": ["code civil"]},
            {"legal_article": ["1240"]},
            {"date_from": "2025-01-01"},
            {"date_to": "2025-12-31"},
        )
        for evidence in filters:
            with self.subTest(evidence=evidence):
                request = DecisionSearch.model_validate(
                    {"query": " \t\n", **evidence}
                )

                self.assertEqual(request.query, "")

    def test_requires_query_or_a_filter(self) -> None:
        with self.assertRaisesRegex(ValidationError, "narrow the corpus"):
            DecisionSearch(query=" \t", search_in=("judgment",))

        self.assertEqual(DecisionSearch(query="injury").query, "injury")

    def test_requires_ordered_dates_and_compatible_sort(self) -> None:
        start = date(2025, 1, 1)
        end = date(2025, 12, 31)

        accepted = DecisionSearch(date_from=start, date_to=end, sort="date_asc")

        self.assertEqual(accepted.date_to, end)
        with self.assertRaisesRegex(ValidationError, "date_from must precede"):
            DecisionSearch(date_from=end, date_to=start)
        with self.assertRaisesRegex(
            ValidationError, "non-semantic search mode"
        ):
            DecisionSearch(query="injury", mode="semantic", sort="date_desc")

    def test_norm_read_requires_one_target(self) -> None:
        accepted = NormRead(code="civil", article="1240")

        self.assertEqual(accepted.article, "1240")
        with self.assertRaisesRegex(ValidationError, "exactly one"):
            NormRead()
        with self.assertRaisesRegex(ValidationError, "exactly one"):
            NormRead(text_id="example", code="civil")
        with self.assertRaisesRegex(ValidationError, "article in the URL"):
            NormRead(url="https://example.invalid/norm", article="1240")


if __name__ == "__main__":
    unittest.main()
