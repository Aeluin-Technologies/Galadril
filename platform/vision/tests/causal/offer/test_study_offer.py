"""Private qualification of an unambiguous single-scale scalar selection."""

import struct
import unittest
from datetime import UTC, datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
from random import Random
from unittest.mock import patch
from zoneinfo import ZoneInfo

import scalar_offer
from amarth import study
from amarth.causal.alignment import grid
from amarth.dossier import assemble, source_digest
from amarth.observations import (
    GraphRelationshipObservation,
    Observation,
    ObservationWindow,
    WindowEvidence,
    prepare_observation_window,
)
from amarth.study import Investigation, Report
from galadril_vision.causal.study_evidence import study_summary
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


def _design_window() -> ObservationWindow:
    """Supply only fixed coordinates and scalar fields for pre-fit checks."""
    start = datetime(2026, 9, 30, tzinfo=UTC)
    return ObservationWindow(
        start=start,
        end=start + timedelta(minutes=1),
        bucket=timedelta(seconds=1),
        observations=tuple(
            Observation(
                observation_id=f"state:fixed-{i}:E2E_OBSERVATION",
                graph_node_id="one",
                observed_at=start + timedelta(seconds=i),
                observation_type="E2E_OBSERVATION",
                scalar_values={"z": 0.0, "x": 1.0, "y": 2.0},
            )
            for i in range(30)
        ),
    )


def _changed_value(report: Report, kind: str) -> Report:
    """Recommit a false number while preserving every roster and method."""
    (proposal,) = report.dossier.proposals
    records = tuple(
        r.model_copy(update={"value": r.value + 0.125})
        if r.kind == kind and r.value is not None
        else r
        for r in report.records
    )
    changed = report.model_copy(update={"records": records})
    dossier = assemble(changed, report.dossier, (proposal.cohort,))
    return Report.model_validate_json(
        changed.model_copy(update={"dossier": dossier}).model_dump_json(),
        strict=True,
    )


class ReplayTest(unittest.TestCase):
    """Reuse the actual adjusted report, without exporting a new authority."""

    plan: Investigation
    window: ObservationWindow
    prior: Report
    document: str

    @classmethod
    def setUpClass(cls) -> None:
        cls.plan = _plan()
        cls.window = _window()
        cls.prior = study.investigate(cls.plan, cls.window)
        document = study_summary(
            cls.prior, cls.plan, cls.window, source_digest(cls.window), None
        )["investigation"]
        if not isinstance(document, str):
            raise TypeError("Expected a complete Vision document")
        cls.document = document

    def test_exact_native_replay_preserves_the_original_archive(self) -> None:
        with patch.object(
            scalar_offer, "investigate", wraps=study.investigate
        ) as fit:
            result = scalar_offer.replay(self.plan, self.window, self.document)
            fit.assert_called_once_with(self.plan, self.window)
        self.assertEqual(result.archive, self.document.encode())
        self.assertEqual(result.plan, self.plan.model_dump_json().encode())
        self.assertEqual(result.selection, result.roster)
        self.assertEqual(result.ticks, tuple(range(1, 60, 2)))

    def test_changed_inputs_and_documents_stop_before_dispatch(self) -> None:
        plan, window, text = self.plan, self.window, self.document
        shifted = window.model_copy(update={"end": window.end + window.bucket})
        first, *rest = window.observations
        altered = first.model_copy(
            update={"scalar_values": {**first.scalar_values, "signal": 0.0}}
        )
        other = window.model_copy(update={"observations": (altered, *rest)})
        with patch.object(scalar_offer, "investigate") as fit:
            for request, source, archive in (
                (plan, window, ""),
                (plan, window, text + " "),
                (plan, window, " " * 1_048_577),
                (plan.model_copy(update={"seed": 1}), window, text),
                (plan.model_copy(update={"scales": (1, 2)}), window, text),
                (plan, shifted, text),
                (plan, other, text),
            ):
                with self.assertRaises(ValueError):
                    scalar_offer.replay(request, source, archive)
            fit.assert_not_called()

    def test_recommitted_placebo_requires_full_provider_replay(self) -> None:
        changed = _changed_value(self.prior, "placebo")
        study.verify_selection(changed, self.window)
        with self.assertRaisesRegex(ValueError, "provider replay"):
            scalar_offer.replay(
                self.plan, self.window, changed.model_dump_json()
            )

    def test_shared_provider_error_fails_independent_projection(self) -> None:
        for kind in ("total", "robustness"):
            changed = _changed_value(self.prior, kind)
            study.verify_selection(changed, self.window)
            with (
                self.subTest(kind=kind),
                patch.object(scalar_offer, "investigate", return_value=changed),
                self.assertRaisesRegex(ValueError, "adjusted contrast"),
            ):
                scalar_offer.replay(
                    self.plan, self.window, changed.model_dump_json()
                )

    def test_projection_respects_nonunit_reverse_contrast(self) -> None:
        plan = self.plan.model_copy(
            update={"intervention": -0.5, "control": 0.75}
        )
        document = study.investigate(plan, self.window).model_dump_json()
        result = scalar_offer.replay(plan, self.window, document)
        self.assertEqual(result.archive, document.encode())

    def test_abstention_has_no_estimable_effect_to_replay(self) -> None:
        window = _design_window()
        document = study.investigate(self.plan, window).model_dump_json()
        with self.assertRaisesRegex(ValueError, "adjusted contrast"):
            scalar_offer.replay(self.plan, window, document)


class OfferTest(unittest.TestCase):
    def test_elapsed_selection_across_repeated_hour(self) -> None:
        """One instant grid must survive local rollback and fixed-offset replay."""
        zone = ZoneInfo.from_file(
            BytesIO(
                b"TZif"
                + bytes(16)
                + struct.pack(">6I", 0, 0, 0, 1, 2, 8)
                + struct.pack(">iB", 0, 1)
                + struct.pack(">iBBiBB", 3600, 0, 0, 0, 1, 4)
                + b"PRE\0PST\0"
            )
        )
        basis = _window()
        origin = datetime(1970, 1, 1, tzinfo=UTC) - timedelta(seconds=30)
        first = origin.astimezone(zone)
        last = (origin + timedelta(seconds=60)).astimezone(zone)
        self.assertEqual((first.fold, last.fold), (0, 1))
        rows = tuple(
            row.model_copy(
                update={
                    "observed_at": (
                        origin + (row.observed_at - basis.start)
                    ).astimezone(zone)
                }
            )
            for row in basis.observations
        )
        shifted = ObservationWindow(
            start=first, end=last, bucket=basis.bucket, observations=rows
        )
        self.assertIs(shifted.observations[0].observed_at.tzinfo, zone)
        self.assertFalse(shifted.matches_bounds(first.replace(fold=1), last))
        segment = WindowEvidence(
            first_sample=first, last_sample=last, samples=30, supported=False
        )
        self.assertTrue(
            shifted.matches_bounds(segment.first_sample, segment.last_sample)
        )
        with self.assertRaisesRegex(
            ValueError, "invalid discovery window bounds"
        ):
            WindowEvidence(
                first_sample=last,
                last_sample=first,
                samples=30,
                supported=False,
            )
        plan = _plan()
        ticks = list(range(1, 60, 2))
        self.assertEqual(list(grid(plan, shifted, 1).index), ticks)
        self.assertEqual(list(grid(plan, shifted, 2).index), list(range(30)))
        frame = prepare_observation_window(shifted).frame
        self.assertEqual(len(frame), 61)
        self.assertEqual(list(frame.index), list(range(61)))
        for tick in range(61):
            stamp = frame.loc[tick, "timestamp"]
            if not isinstance(stamp, datetime) or stamp.utcoffset() is None:
                self.fail("An elapsed grid label must be an aware datetime")
            self.assertEqual(
                stamp.astimezone(UTC), origin + timedelta(seconds=tick)
            )
        self.assertEqual(list(frame.dropna().index), ticks)
        source = source_digest(shifted)
        report = study.investigate(plan, shifted)
        restored = Report.model_validate_json(
            report.model_dump_json(), strict=True
        )
        study.verify_selection(restored, shifted)
        self.assertEqual(restored.dossier.source, source)
        self.assertIn(
            "investigation", study_summary(report, plan, shifted, source, None)
        )
        with self.assertRaisesRegex(ValueError, "end must follow"):
            ObservationWindow(
                start=last, end=first, bucket=basis.bucket, observations=()
            )
        wrong = rows[0].model_copy(
            update={"observed_at": rows[0].observed_at.replace(fold=1)}
        )
        with self.assertRaisesRegex(ValueError, "outside"):
            ObservationWindow(
                start=first,
                end=last,
                bucket=basis.bucket,
                observations=(wrong,),
            )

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
        self.assertEqual(
            list(grid(_plan(), shifted, 1).index), list(range(1, 60, 2))
        )
        self.assertEqual(len(prepare_observation_window(shifted).frame), 1801)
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

    def test_refuse_other_valid_scalar_designs_before_dispatch(self) -> None:
        """A valid Amarth question need not fit this exact Vision profile."""
        plan, window = _plan(), _design_window()
        z, x, y = plan.variables
        bound = z.model_copy(update={"node": "one"})
        renamed = z.model_copy(update={"feature": "E2E_OBSERVATION.signal"})
        for update in (
            {"independent_units": ("left", "right")},
            {"modifier": "z"},
            {"max_objects": 1},
            {"discovery_lag": 1},
            {"treatment": "z"},
            {"outcome": "z"},
            {"variables": (x, z, y)},
            {"variables": (bound, x, y)},
            {"variables": (renamed, x, y)},
        ):
            candidate = plan.model_copy(update=update)
            checked = Investigation.model_validate_json(
                candidate.model_dump_json(), strict=True
            )
            with (
                self.subTest(change=update),
                self.assertRaisesRegex(
                    ValueError, "^Unsupported scalar profile$"
                ),
            ):
                produce(checked, window)

    def test_refuse_changed_window_profile(self) -> None:
        plan, window = _plan(), _design_window()
        relation = GraphRelationshipObservation(
            source_node_id="one",
            target_node_id="two",
            relationship_type="RELATED",
            observed_at=window.start,
        )
        for update in (
            {"observations": window.observations[:-1]},
            {"bucket": timedelta(milliseconds=500)},
            {"relationships": (relation,)},
        ):
            with (
                self.subTest(field=tuple(update)),
                self.assertRaisesRegex(
                    ValueError, "^Unsupported scalar profile$"
                ),
            ):
                produce(plan, window.model_copy(update=update))

    def test_refuse_changed_graph_even_if_the_dag_is_valid(self) -> None:
        plan, window = _plan(), _design_window()
        (graph,) = plan.graphs
        hidden = graph.edges[0].model_copy(update={"source": "u"})
        for update in (
            {"name": "other"},
            {"latent": ("u",), "edges": (*graph.edges, hidden)},
            {"status": "invalidated"},
            {"edges": graph.edges[::-1]},
            {"edges": graph.edges[:-1]},
            {"assumptions": graph.assumptions[::-1]},
            {"assumptions": graph.assumptions[:-1]},
        ):
            revised = graph.model_copy(update=update)
            candidate = plan.model_copy(update={"graphs": (revised,)})
            checked = Investigation.model_validate_json(
                candidate.model_dump_json(), strict=True
            )
            with (
                self.subTest(change=update),
                self.assertRaisesRegex(
                    ValueError, "^Unsupported graph profile$"
                ),
            ):
                produce(checked, window)

    def test_refuse_oversized_or_substituted_protocol_bytes(self) -> None:
        """Exercise serialization faults with otherwise valid JSON documents."""
        plan, window = _plan(), _design_window()
        other = plan.model_copy(update={"intervention": 2.0})
        for fault, document in (
            ("oversized", " " * 1_048_576 + plan.model_dump_json()),
            ("changed", other.model_dump_json()),
        ):
            with (
                self.subTest(fault=fault),
                patch.object(
                    Investigation, "model_dump_json", return_value=document
                ),
                self.assertRaisesRegex(ValueError, "^Invalid protocol$"),
            ):
                produce(plan, window)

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
