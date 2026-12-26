"""Selection, poisoning and denominator tests for the timed protocol."""

from decimal import Decimal
from unittest import TestCase, main

from science.amarth_eval.diagnosis import calibrate, metrics, projection, train
from science.amarth_eval.timed import open_labels
from science.causrca.reader import recording
from science.contracts import Observation


def _row(i: int, timestamp: str, state: str) -> Observation:
    return Observation(i, timestamp, (("x0", state),))


class DiagnosisTest(TestCase):
    def test_denominators_and_hit_conventions(self) -> None:
        scored = metrics(((("x0", "x2"), ("x0", "x1", "x2")), (("x0",), ())))
        self.assertEqual(scored["runs"], 2)
        self.assertEqual(scored["abstentions"], 1)
        self.assertEqual(scored["Accuracy@1"], 0.5)
        self.assertEqual(scored["Prec@1"], 0.0)
        self.assertEqual(scored["MAP@1"], 1.0)
        self.assertIsNone(metrics(((("x0",), ()),))["MAP@1"])

    def test_post_cutoff_poison_is_rejected(self) -> None:
        case = recording("real_op/dataset_real_op_31410.csv")
        ordinary = (_row(0, "0", "False"), _row(1, "1", "True"))
        reference = train(((case, ordinary),))
        self.assertEqual(
            projection(reference, ordinary, Decimal(1)), b"1 1 1 1000\n"
        )
        with self.assertRaises(ValueError):
            projection(
                reference, (*ordinary, _row(2, "1.001", "False")), Decimal(1)
            )
        with self.assertRaises(ValueError):
            train(((case, ordinary), (case, ordinary)))
        for suffix in ("8", "9"):
            wrong = recording(f"real_op/dataset_real_op_3141{suffix}.csv")
            with self.assertRaises(ValueError):
                train(((wrong, ordinary),))

    def test_held_out_key_changes_cannot_train_calibrator(self) -> None:
        val = recording(
            "dig_twin/exp_probe/exp_6/run_1/faultDataset_probe_exp6_run_1.csv"
        )
        test = recording(
            "dig_twin/exp_probe/exp_7/run_1/faultDataset_probe_exp7_run_1.csv"
        )
        frozen = ((test, ("x0",)), (val, ("x0",)))
        order: list[str] = []

        def key(selection: str) -> tuple[str, ...]:
            order.append(selection)
            return ("x0",)

        p, first = open_labels(frozen, key)
        self.assertEqual(order, [val.selection, test.selection])
        p2, second = open_labels(
            frozen,
            lambda selection: (
                ("x0",) if selection == val.selection else ("x1",)
            ),
        )
        self.assertEqual(p, p2)
        self.assertNotEqual(first, second)
        self.assertEqual(tuple((r, pred) for r, _, pred in second), frozen)
        self.assertEqual(calibrate(((val, ("x0",), ("x0",)),)), 0.75)
        with self.assertRaises(ValueError):
            calibrate(((test, ("x0",), ("x0",)),))
        with self.assertRaises(ValueError):
            calibrate(((val, ("x0",), ("x0",)),) * 2)


if __name__ == "__main__":
    main()
