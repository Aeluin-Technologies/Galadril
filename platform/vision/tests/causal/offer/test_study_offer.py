"""Private qualification of an unambiguous single-scale scalar selection."""

import struct
import unittest
from datetime import UTC, datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
from random import Random
from unittest.mock import patch
from zoneinfo import ZoneInfo

from amarth import study
from amarth.causal.alignment import grid
from amarth.dossier import source_digest
from amarth.observations import Observation, ObservationWindow
from amarth.study import Investigation, Report
from scalar_offer import produce


def _plan() -> Investigation:
    return Investigation.model_validate(
        {
            "version": 1,
            "control": 0,
            "intervention": 1,
            "treatment": "x",
            "outcome": "y",
            "variables": [
                {"name": name, "feature": f"E2E_OBSERVATION.{name}"}
                for name in "zxy"
            ],
            "graphs": [
                {
                    "name": "adjusted",
                    "edges": [
                        {"source": u, "target": v}
                        for u, v in ("zx", "zy", "xy")
                    ],
                    "assumptions": [
                        "linear_additive",
                        "independent_errors",
                        "causal_sufficiency",
                    ],
                }
            ],
        }
    )


def _window() -> ObservationWindow:
    start = datetime(2026, 9, 30, tzinfo=UTC)
    rows: list[Observation] = []
    rng = Random(2319)
    for i in range(30):
        z = rng.gauss(0, 1)
        x = z / 2 + rng.gauss(0, 1)
        rows.append(
            Observation(
                observation_id=f"state:event-{i}:E2E_OBSERVATION",
                graph_node_id="one",
                observed_at=start + timedelta(seconds=2 * i + 1),
                observation_type="E2E_OBSERVATION",
                scalar_values={"z": z, "x": x, "y": x + z + rng.gauss(0, 0.1)},
            )
        )
    return ObservationWindow(
        start=start,
        end=start + timedelta(minutes=30),
        bucket=timedelta(seconds=1),
        observations=tuple(rows),
    )


class OfferTest(unittest.TestCase):
    def test_refuse_shared_zone_with_a_clock_jump(self) -> None:
        # Minimal TZif v1 transition at epoch zero from UTC to UTC+01.
        # This keeps the test independent of the worker's installed tzdata.
        zone = ZoneInfo.from_file(
            BytesIO(
                b"TZif"
                + bytes(16)
                + struct.pack(">6I", 0, 0, 0, 1, 2, 8)
                + struct.pack(">iB", 0, 1)
                + struct.pack(">iBBiBB", 0, 0, 0, 3600, 1, 4)
                + b"STD\0DST\0"
            )
        )
        origin = datetime(1970, 1, 1, tzinfo=UTC) - timedelta(seconds=30)
        window = _window()
        rows = tuple(
            row.model_copy(
                update={
                    "observed_at": (
                        origin + (row.observed_at - window.start)
                    ).astimezone(zone)
                }
            )
            for row in window.observations
        )
        shifted = ObservationWindow(
            start=origin.astimezone(zone),
            end=(origin + timedelta(minutes=30)).astimezone(zone),
            bucket=window.bucket,
            observations=rows,
        )
        after = rows[15].observed_at
        self.assertEqual(after - shifted.start, timedelta(seconds=3631))
        self.assertEqual(after.astimezone(UTC) - origin, timedelta(seconds=31))
        with self.assertRaisesRegex(ValueError, "UTC"):
            produce(_plan(), shifted)

    def test_require_zero_offset_at_each_boundary_and_observation(self) -> None:
        window = _window()
        offset = timezone(timedelta(hours=1))
        first, *tail = window.observations
        changed = first.model_copy(
            update={"observed_at": first.observed_at.astimezone(offset)}
        )
        for update in (
            {"start": window.start.astimezone(offset)},
            {"end": window.end.astimezone(offset)},
            {"observations": (changed, *tail)},
        ):
            with (
                self.subTest(field=tuple(update)),
                self.assertRaisesRegex(ValueError, "UTC"),
            ):
                produce(_plan(), window.model_copy(update=update))

    def test_refuse_non_bijective_selection_even_with_a_valid_report(
        self,
    ) -> None:
        window = _window()
        first, second, *tail = window.observations
        for reason, changes in (
            ("identifier", {"observation_id": first.observation_id}),
            (
                "bucket",
                {"observed_at": first.observed_at + timedelta(milliseconds=50)},
            ),
            ("entity", {"graph_node_id": "different"}),
            ("incomplete", {"scalar_values": {"z": 0.0, "x": 1.0}}),
        ):
            changed = second.model_copy(update=changes)
            candidate = window.model_copy(
                update={"observations": (first, changed, *tail)}
            )
            with (
                self.subTest(reason=reason),
                self.assertRaisesRegex(ValueError, reason),
            ):
                produce(_plan(), candidate)

    def test_refuse_multiple_scales_before_fitting(self) -> None:
        with self.assertRaisesRegex(ValueError, "profile"):
            produce(_plan().model_copy(update={"scales": (1, 2)}), _window())

    def test_refuse_competing_graphs_revisions_lags_and_truncation(
        self,
    ) -> None:
        plan = _plan()
        (graph,) = plan.graphs
        rival = graph.model_copy(update={"name": "rival"})
        z, x, y = plan.variables
        lagged = z.model_copy(update={"lag": 1})
        for update in (
            {"graphs": (graph, rival)},
            {"graphs": ()},
            {"previous_run": "a" * 64},
            {"variables": (lagged, x, y)},
            {"max_samples": 16},
        ):
            with self.assertRaisesRegex(ValueError, "profile"):
                produce(plan.model_copy(update=update), _window())

    def test_selection_rejects_swaps_before_dispatch(self) -> None:
        window = _window()
        first, second, *tail = window.observations
        with self.assertRaisesRegex(ValueError, "bucket"):
            produce(
                _plan(),
                window.model_copy(
                    update={"observations": (second, first, *tail)}
                ),
            )

    def test_independent_gate_detects_error_shared_by_fit_and_native_replay(
        self,
    ) -> None:
        # Move the grid origin while keeping the original roster, plan,
        # schedule, complete-case count and all measured values.
        def shifted(
            plan: Investigation, window: ObservationWindow, scale: int
        ) -> object:
            earlier = window.model_copy(
                update={"start": window.start - window.bucket}
            )
            return grid(plan, earlier, scale)

        with (
            patch.object(study, "grid", new=shifted),
            self.assertRaisesRegex(ValueError, "independent selection"),
        ):
            produce(_plan(), _window())

    def test_real_provider_result_maps_each_elapsed_tick_to_one_occurrence(
        self,
    ) -> None:
        plan, window = _plan(), _window()
        offer = produce(plan, window)
        proof = offer.take()
        with self.assertRaisesRegex(ValueError, "consumed"):
            offer.take()
        self.assertEqual(proof.plan, plan.model_dump_json().encode())
        self.assertEqual(
            sha256(proof.source).hexdigest(), source_digest(window)
        )
        report = Report.model_validate_json(proof.archive, strict=True)
        self.assertEqual(report.plan, plan)
        self.assertEqual(report.dossier.source, source_digest(window))
        (proposal,) = report.dossier.proposals
        (verdict,) = proposal.verdicts
        self.assertEqual(
            (verdict.identification, verdict.estimation),
            ("identified", "estimated"),
        )
        self.assertEqual(proposal.structure, "assumed")
        self.assertEqual(len(proof.roster), 30)
        self.assertEqual(len(set(proof.roster)), 30)
        self.assertTrue(
            all(len(item) == 32 and any(item) for item in proof.roster)
        )
        header = b"amarth.scalar.roster.v1\0"
        self.assertTrue(proof.source.startswith(header))
        start = len(header)
        for index, key in enumerate(proof.roster):
            length = int.from_bytes(proof.source[start : start + 8], "big")
            end = start + 8 + length
            self.assertEqual(
                key,
                sha256(
                    b"vision.scalar.occurrence.v1\0"
                    + index.to_bytes(8, "big")
                    + proof.source[start:end]
                ).digest(),
            )
            start = end
        self.assertEqual(start, len(proof.source))
        self.assertEqual(proof.selection, proof.roster)
        self.assertEqual(proof.ticks, tuple(range(1, 60, 2)))
        self.assertEqual(proposal.cohort.samples, len(proof.selection))
        self.assertEqual(
            proposal.cohort.positions,
            sha256(struct.pack("<30q", *proof.ticks)).hexdigest(),
        )
        ticks = struct.pack("<30q", *proof.ticks)
        rows = b"".join(
            struct.pack("<ddd", *(row.scalar_values[name] for name in "zxy"))
            for row in window.observations
        )
        self.assertEqual(report.evidence, sha256(ticks + rows).hexdigest())


if __name__ == "__main__":
    unittest.main()
