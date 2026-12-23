"""Contract checks for the private Local and Ray comparison."""

import json
import unittest

from science.operations.pair import compare, workflow_report


def trial(engine: str, size: int = 2) -> list[str]:
    """Build a full schedule with a missing counter and a scheduled stop."""
    lines = ["deployment log with sensitive details"]
    for phase, offset, sides in (
        ("solo_left", 42, ("left",)),
        ("solo_right", 42, ("right",)),
        ("concurrent", 74, ("right", "left")),
        ("staggered", 93, ("left", "right")),
        ("asymmetric", 114, ("left", "right")),
        ("restart", 150, ("right",)),
        ("recovery", 182, ("left", "right")),
    ):
        for side in sides:
            lines.append(
                "SCIENCE_CAPTURE "
                + json.dumps(
                    dict(
                        phase=phase,
                        side=side,
                        generation=3,
                        offset=offset,
                        rows=size
                        * (
                            2 if phase == "asymmetric" and side == "left" else 1
                        ),
                        sha256=f"{offset * 2 + int(side == 'right'):064x}",
                        bytes=25,
                        identities=1,
                        window_observations=5,
                        links=0,
                        within_quarter_hour=phase != "staggered",
                        bronze_ns=10,
                        total_ns=30,
                    )
                )
            )
        roles = {
            name: dict(
                cpu_ns=None if phase == "restart" or name == "intake" else 20,
                peak_memory_bytes=100 if phase == "restart" else 42,
                periods=10,
                throttled_periods=1,
                missed=int(name == "intake"),
                resets=0,
                interruption_scheduled=phase == "restart"
                and name == "acquisition_left",
            )
            for name in (
                "intake",
                "acquisition_left",
                "acquisition_right",
                "vision-cpu-ingress",
                "vision-cpu-worker",
                "vision-cpu-command-worker",
                "vision-cpu-causal-worker",
            )
        }
        lines.append(
            "SCIENCE_RESOURCES "
            + json.dumps(
                dict(
                    phase=phase,
                    runtime=engine,
                    completed=True,
                    window_ns=50,
                    roles=roles,
                )
            )
        )
    return lines


class PairTest(unittest.TestCase):
    def test_workflow_reports_only_verified_progress(self) -> None:
        log = trial("rust-local", 16)
        result = workflow_report(log, "local", True)
        self.assertIn("192 / 192", result)
        self.assertIn("Studio", result)
        self.assertNotIn("sensitive", result)
        self.assertNotIn("sha256", result)
        partial = workflow_report(log[:3], "local", False)
        self.assertIn("16 / 192", partial)
        self.assertIn("FAILED", partial)
        with self.assertRaises(ValueError):
            workflow_report(log[:3], "local", True)
        with self.assertRaises(ValueError):
            workflow_report(log, "ray", True)
        with self.assertRaises(ValueError):
            workflow_report(trial("rust-local"), "local", True)

    def test_paired_aggregates(self) -> None:
        for size in (2, 16):
            pair = compare(
                trial("rust-local", size), trial("rust-ray-managed", size)
            )
            self.assertEqual(pair.rows, 12 * size)
            self.assertEqual(pair.local.total_ns.median, 30)
            self.assertEqual(pair.ray.outside_quarter_hour, 2)
            self.assertEqual(
                pair.local.overlap_lower_bound_ns,
                dict(concurrent=10, staggered=10, asymmetric=10, recovery=10),
            )
            self.assertIsNone(pair.local.roles["intake"].cpu_ns)
            self.assertEqual(pair.ray.roles["acquisition_left"].cpu_ns, 120)
            self.assertEqual(
                pair.ray.roles["acquisition_left"].peak_memory_bytes, 42
            )
            for forbidden in ("sha256", "sensitive", "generation"):
                self.assertNotIn(forbidden, pair.model_dump_json())

    def test_duration_cannot_always_establish_overlap(self) -> None:
        remote = [
            line.replace('"window_ns": 50', '"window_ns": 100')
            for line in trial("rust-ray-managed")
        ]
        pair = compare(trial("rust-local"), remote)
        self.assertEqual(pair.ray.overlap_lower_bound_ns["concurrent"], 0)

    def test_refuse_partial_duplicate_or_mixed_runs(self) -> None:
        local = trial("rust-local")
        remote = trial("rust-ray-managed")
        for other in (
            local,
            remote[:-1],
            remote + remote,
            trial("rust-ray-managed", 16),
            remote[:3] + remote[4:],
        ):
            with self.assertRaises(ValueError):
                compare(local, other)

    def test_refuse_invalid_or_unmatched_evidence(self) -> None:
        for before, after in (
            ('"bytes": 25', '"bytes": 26'),
            ('"sha256": "0', '"sha256": "1'),
            ('"bronze_ns": 10', '"bronze_ns": 31'),
            ('"completed": true', '"completed": false'),
            ('"offset": 42', '"offset": 43'),
            ('"rows": 2', '"rows": true'),
            ('"intake":', '"unexpected":'),
            ('"generation": 3', '"generation": 4'),
        ):
            with self.subTest(field=before), self.assertRaises(ValueError):
                compare(
                    trial("rust-local"),
                    [
                        line.replace(before, after)
                        for line in trial("rust-ray-managed")
                    ],
                )


if __name__ == "__main__":
    unittest.main()
