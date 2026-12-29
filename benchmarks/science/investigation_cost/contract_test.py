"""Reject any change to scientific evidence when retaining predecessor bytes."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from amarth.study import Report, investigate, replay_revision
from science.investigation_cost.measure import measure_batch
from science.investigation_cost.revision import compare, history, run


class RevisionTest(unittest.TestCase):
    def test_batch_cap_precedes_any_dispatch(self) -> None:
        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            patch.object(
                pool,
                "submit",
                side_effect=AssertionError("unexpected dispatch"),
            ),
        ):
            for count in (0, 5):
                with self.assertRaises(ValueError):
                    measure_batch(pool, (history(61),) * count, True)

    def test_retention_replays_each_link_and_refits_each_new_window(
        self,
    ) -> None:
        windows = history(11)
        with (
            patch(
                "science.investigation_cost.revision.investigate",
                wraps=investigate,
            ) as fit,
            patch(
                "science.investigation_cost.revision.replay_revision",
                wraps=replay_revision,
            ) as check,
        ):
            rebuilt = run(windows, retain=False)
            self.assertEqual(fit.call_count, 15)
            self.assertEqual(check.call_count, 10)
            check.reset_mock()
            fit.reset_mock()
            retained = run(windows, retain=True)
            self.assertEqual(fit.call_count, 5)
            self.assertEqual(check.call_count, 10)
        compare(rebuilt.documents, retained.documents)
        self.assertEqual(rebuilt.documents, retained.documents)
        self.assertEqual(len(retained.documents), 5)
        reports = [
            Report.model_validate_json(raw, strict=True)
            for raw in retained.documents
        ]
        self.assertEqual(len({r.dossier.source for r in reports}), 5)
        for report in reports:
            self.assertTrue(
                any(
                    row.kind == "total" and row.status == "estimated"
                    for row in report.records
                )
            )
            self.assertTrue(
                any(
                    row.graph == "hidden" and row.status == "abstained"
                    for row in report.records
                )
            )

    def test_a_matching_last_document_cannot_hide_a_stale_middle(self) -> None:
        documents = run(history(17), retain=True).documents
        for other in (
            documents[:1] + documents[:1] + documents[2:],
            documents[1:],
            documents[:-1] + (documents[-1] + " ",),
            (),
        ):
            with self.assertRaises(ValueError):
                compare(documents, other)


if __name__ == "__main__":
    unittest.main()
