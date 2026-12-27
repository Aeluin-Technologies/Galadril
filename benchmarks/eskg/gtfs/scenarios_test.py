"""Independent change-count, replay and source-completeness controls."""

import unittest
from dataclasses import replace

from eskg.gtfs.scenarios import (
    FORMATS,
    RATES,
    TABLES,
    Change,
    Feed,
    Fixture,
    Operation,
    PartialInput,
    SignedInput,
    apply_delivery,
    delivery,
    edits,
    matrix,
    profiles,
    reconcile,
    select,
    verify_delivery,
)


def _shared(n: int) -> Fixture:
    return Fixture(
        routes=tuple(f"línea-{i}" for i in range(n)),
        calendar=(("service", "0"),),
        trips=tuple((f"t{i}", f"línea-{i}", "service") for i in range(n)),
    )


class MadridTest(unittest.TestCase):
    def test_inventory(self) -> None:
        self.assertEqual(len(set(matrix())), 3 * 10 * 7 * 4 * 3)
        self.assertEqual({case.scale for case in matrix()}, {1, 10, 100})
        self.assertEqual(len(TABLES), 10)
        for column in zip(*profiles()[5:], strict=True):
            self.assertCountEqual(column, FORMATS)

    def test_all_rates_and_operations(self) -> None:
        for count in (1, 2, 3, 10, 50, 100):
            base = _shared(count)
            for op in Operation:
                for rate in RATES:
                    case = edits(base, op, rate)
                    expected = (
                        (1 if op == Operation.MODIFY else count) * rate + 50
                    ) // 100
                    self.assertEqual(case.selected, expected)
                    self.assertEqual(
                        case.degenerate, op == Operation.MIXED and expected < 3
                    )
                    for feed in Feed:
                        observed = reconcile(base, case, feed)
                        self.assertEqual(observed.rows(), case.after.rows())
                    if rate == 0:
                        self.assertEqual(case.after, base)
                    if op == Operation.DELETE and rate == 100:
                        self.assertEqual(case.after, Fixture((), (), ()))

    def test_generated_projection_conservation(self) -> None:
        base = _shared(100)
        for rate in RATES:
            created = edits(base, Operation.CREATE, rate).after
            deleted = edits(base, Operation.DELETE, rate).after
            self.assertEqual(len(created.trips), 100 + rate)
            self.assertEqual(len(deleted.trips), 100 - rate)
            self.assertLessEqual(base.rows(), created.rows())
            self.assertLessEqual(deleted.rows(), base.rows())
            self.assertEqual(
                set(created.routes), {r for _, r, _ in created.trips}
            )
            self.assertEqual(
                set(deleted.routes), {r for _, r, _ in deleted.trips}
            )

    def test_shared_pre_state_and_mixed_family_cloning(self) -> None:
        base = _shared(9)
        first = edits(base, Operation.MIXED, 100)
        ordered = select(base.routes, Operation.MIXED, 100)
        self.assertEqual(len(first.after.routes), 9)
        self.assertEqual(
            set(base.routes) - set(first.after.routes), set(ordered[2::3])
        )
        self.assertEqual(len(first.after.calendar), 2)
        services = dict(first.after.calendar)
        for _, route, service in first.after.trips:
            self.assertEqual(
                services[service], "1" if route in ordered[1::3] else "0"
            )
        self.assertEqual(
            first.after,
            edits(
                replace(base, routes=base.routes[::-1]), Operation.MIXED, 100
            ).after,
        )

    def test_unscoped_absence_cannot_delete(self) -> None:
        base = _shared(3)
        case = edits(base, Operation.DELETE, 100)
        self.assertEqual(case.partial(base), base)
        self.assertEqual(reconcile(base, case, Feed.PARTIAL), case.after)

    def test_signed_receipt_has_no_expected_snapshot(self) -> None:
        base = _shared(9)
        case = edits(base, Operation.DELETE, 100)
        receipt = delivery(case, Feed.EXPLICIT)
        self.assertEqual(receipt, SignedInput(case.events))
        self.assertFalse(hasattr(receipt, "after"))
        observed = apply_delivery(base, receipt)
        verify_delivery(base, case, Feed.EXPLICIT, observed)

    def test_partial_early_deletion_is_rejected_even_with_correct_final(
        self,
    ) -> None:
        base = _shared(9)
        case = edits(base, Operation.DELETE, 100)
        receipt = delivery(case, Feed.PARTIAL)
        self.assertEqual(receipt, PartialInput((), case.after))
        result = apply_delivery(base, receipt)
        self.assertEqual(result.intermediate, base.rows())
        self.assertEqual(result.final.rows(), case.after.rows())
        for wrong in (None, case.after.rows()):
            with self.assertRaises(ValueError):
                verify_delivery(
                    base,
                    case,
                    Feed.PARTIAL,
                    replace(result, intermediate=wrong),
                )

    def test_partial_missing_upsert_cannot_hide_behind_checkpoint(self) -> None:
        base = _shared(9)
        case = edits(base, Operation.CREATE, 100)
        result = apply_delivery(base, PartialInput((), case.after))
        self.assertEqual(result.final.rows(), case.after.rows())
        with self.assertRaises(ValueError):
            verify_delivery(base, case, Feed.PARTIAL, result)

    def test_invalid_inputs_and_bad_evidence(self) -> None:
        base = _shared(3)
        for rate in (-1, 2, 101):
            with self.assertRaises(ValueError):
                edits(base, Operation.DELETE, rate)
        with self.assertRaises(ValueError):
            edits(replace(base, calendar=()), Operation.DELETE, 0)
        with self.assertRaises(ValueError):
            edits(replace(base, routes=("a", "a")), Operation.DELETE, 100)
        with self.assertRaises(ValueError):
            reconcile(
                base, Change(Fixture((), (), ()), (), 0, False), Feed.EXPLICIT
            )


if __name__ == "__main__":
    unittest.main()
