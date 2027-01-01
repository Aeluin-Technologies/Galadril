"""Cross-check the stored coordinate binding on either side of the permit."""

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from random import Random
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID

from amarth.observations import Observation, ObservationWindow
from amarth.study import Investigation
from scalar_offer import produce
from study_checkpoint import Handoff
from study_manifest import ObservationRow, StudyRow, Upload, bind_sources
from study_review import StudyReview, replay_commitment, study_candidates
from study_trial import StudyOrigin, adjusted_design

_TICK = datetime(2026, 12, 1, tzinfo=UTC)
_KIND = "E2E_OBSERVATION"


def _metadata(
    prefix: str, kind: str, values: dict[str, object]
) -> dict[str, object]:
    return {
        f"{prefix}_symbol_key": "test::" + kind,
        f"{prefix}_receipt": "signed",
        f"{prefix}_id": "instance",
        f"{prefix}_value": values,
    }


def _row(
    *,
    instant: datetime = _TICK,
    event: str = "e1",
    instance: str = "instance",
    **changes: object,
) -> tuple[object, ...]:
    values: dict[str, object] = {
        "tenant_id": "lab",
        "entity_id": "one",
        "event_id": event,
        "event_time": instant.isoformat(),
        "state_type": _KIND,
        "confidence": 0.9,
        "scalar_names": ["z", "x", "y"],
        "scalar_values": [1, 2.0, 3.0],
        **changes,
    }
    return (
        instant,
        _KIND,
        "one",
        event,
        {
            **_metadata("gol_state", "ObservationState", values),
            "gol_state_id": instance,
        },
    )


class UploadTest(TestCase):
    """The host binds promoted bytes to every selected state before replay."""

    @staticmethod
    def subject(index: int) -> bytes:
        return json.dumps(
            {
                "cohort": "alpha",
                "signal": 0.125,
                "outcome": 0.75,
                "decoy": False,
                "measurements": {"z": 1.0, "x": 2.0, "y": 3.0 + index},
            },
            separators=(",", ":"),
        ).encode()

    def setUp(self) -> None:
        self.files = tuple(
            Upload.capture(
                f"lab/raw/default/key{i}/e2e-record-{i:02d}.txt",
                self.subject(i),
            )
            for i in range(30)
        )
        self.first = "raw:" + self.files[0].key
        self.sinks = tuple(
            ("s3://lake/" + f.key, f.digest, str(f.size), str(i), self.event(i))
            for i, f in enumerate(self.files)
        )

    def scoped(self, index: int, local: str) -> str:
        root = sha256(("raw:" + self.files[index].key).encode()).hexdigest()
        return "gol:" + root + ":" + sha256(local.encode()).hexdigest()

    def event(self, index: int) -> str:
        return self.scoped(index, f"evt_{index}")

    def state(self, index: int, sender: int) -> ObservationRow:
        event = self.event(index)
        local = f"state:one:{event}:{_KIND}:{_TICK.isoformat()}"
        return ObservationRow.parse(
            _row(event=event, instance=self.scoped(sender, local)), "test"
        )

    def test_foreign_cut_stops_before_opening_a_connection(self) -> None:
        """A study cannot look up candidates from a different declared cut."""
        transfer = Handoff(
            "lab",
            "analysis",
            "rev",
            "causal",
            self.first,
            "target",
            UUID(int=1),
            "proof",
        )
        review = StudyReview(
            transfer,
            "one",
            "run",
            StudyOrigin("scope", bytes(32), 0.0),
            self.files,
        )

        async def connected(_: str) -> None:
            raise ConnectionError("attempted database lookup")

        with patch(
            "study_review.psycopg.AsyncConnection.connect", new=connected
        ):
            for tenant, entity, run, case in (
                ("other", "one", "run", review),
                ("lab", "two", "run", review),
                ("lab", "one", "other", review),
                ("lab", "one", "run", replace(review, uploads=self.files[:-1])),
                (
                    "lab",
                    "one",
                    "run",
                    replace(review, uploads=self.files[::-1]),
                ),
                (
                    "lab",
                    "one",
                    "run",
                    replace(
                        review,
                        uploads=(
                            *self.files[:-2],
                            self.files[-1],
                            self.files[-2],
                        ),
                    ),
                ),
                (
                    "lab",
                    "one",
                    "run",
                    replace(
                        review,
                        original=replace(
                            transfer,
                            source="raw:" + self.files[1].key,
                        ),
                    ),
                ),
            ):
                with self.assertRaises(ValueError):
                    asyncio.run(
                        study_candidates(tenant, entity, run, review=case)
                    )
            with self.assertRaisesRegex(
                ConnectionError, "attempted database lookup"
            ):
                asyncio.run(
                    study_candidates("lab", "one", "run", review=review)
                )

    def test_invalid_upload_cannot_authorize_measurements(self) -> None:
        original = self.subject(0)
        for malformed in (
            original.replace(b'"alpha"', b'"decoy"'),
            original.replace(b"false", b"true"),
            original.replace(b'"z":1.0', b'"z":NaN'),
            original.replace(b'"z":1.0', b'"x":1.0'),
            original.replace(b'"x":2.0', b'"x":false'),
            original.replace(b'"y":3.0', b'"w":3.0'),
        ):
            self.assertNotEqual(original, malformed)
            with self.assertRaises(ValueError):
                Upload.capture(self.files[0].key, malformed)

    def test_exact_membership_preserves_query_order(self) -> None:
        events = tuple(self.event(i) for i in reversed(range(30)))
        roots = bind_sources("lab", self.first, self.files, self.sinks, events)
        self.assertEqual(len(roots), 30)
        state = self.state(0, 0)
        self.assertEqual(
            state.observation("lab", "one", source=roots[state.event]),
            state.observation("lab", "one"),
        )

    def test_changed_measurement_with_untouched_coordinates_is_refused(
        self,
    ) -> None:
        roots = bind_sources(
            "lab",
            self.first,
            self.files,
            self.sinks,
            tuple(self.event(i) for i in range(30)),
        )
        event = self.event(0)
        instance = self.scoped(
            0, f"state:one:{event}:{_KIND}:{_TICK.isoformat()}"
        )
        changed = ObservationRow.parse(
            _row(
                event=event,
                instance=instance,
                scalar_values=[1.0, 2.0, 3.0000000000000004],
            ),
            "test",
        )
        with self.assertRaisesRegex(ValueError, "measurement"):
            changed.observation("lab", "one", source=roots[event])

    def test_foreign_instance_or_scope_is_not_an_authorized_source(
        self,
    ) -> None:
        state = self.state(0, 1)
        with self.assertRaises(ValueError):
            state.observation("lab", "one", source=self.files[0])
        with self.assertRaises(ValueError):
            self.state(0, 0).observation("lab", "one", source=self.files[1])

    def test_ambiguous_or_substituted_receipt_refused(self) -> None:
        events = tuple(self.event(i) for i in range(30))
        first, second = self.sinks[:2]
        rest = self.sinks[2:]
        for changed in (
            self.sinks[:-1],
            (first, first, *rest),
            ((*first[:3], *second[3:]), (*second[:3], *first[3:]), *rest),
            ((first[0], second[1], *first[2:]), second, *rest),
            ((first[0], first[1], "2", *first[3:]), second, *rest),
            ((first[0].replace("00.txt", "33.txt"), *first[1:]), second, *rest),
        ):
            with self.assertRaises(ValueError):
                bind_sources("lab", self.first, self.files, changed, events)
        for roster in (
            events[:-1],
            (*events[:-1], events[0]),
            (*events[:-1], "unrelated"),
        ):
            with self.assertRaises(ValueError):
                bind_sources("lab", self.first, self.files, self.sinks, roster)
        for tenant, command in (
            ("elsewhere", self.first),
            ("lab", "raw:" + self.files[1].key),
        ):
            with self.assertRaises(ValueError):
                bind_sources(tenant, command, self.files, self.sinks, events)


class ManifestTest(TestCase):
    """The host cannot use an unsigned coordinate to override signed evidence."""

    def test_exact_scalar_projection(self) -> None:
        row = ObservationRow.parse(_row(), "test")
        effect = row.read.request()
        self.assertEqual(effect["operation"], "read")
        self.assertEqual(effect["destination"], "causal_state")
        self.assertEqual(effect["instanceId"], "instance")
        original = row.observation("lab", "one")
        self.assertEqual(original.observation_id, "state:e1:E2E_OBSERVATION")
        self.assertEqual(original.observed_at, _TICK)
        self.assertEqual(
            original.scalar_values, {"z": 1, "x": 2, "y": 3, "confidence": 0.9}
        )

    def test_original_binary64_study_survives_private_wire_copy(self) -> None:
        """Check the real Rust consumer with the fixed 30-row Vision profile."""
        points: list[Observation] = []
        for index in range(30):
            rng = Random(3781 + index)
            z = rng.gauss(0, 1)
            x = z / 2 + rng.gauss(0, 1)
            y = x + z + rng.gauss(0, 0.01)
            sent = [z, x, y]
            stamp = _TICK + timedelta(seconds=index * 2 + 1)
            raw = _row(scalar_values=sent, instant=stamp, event=f"e{index}")
            row = ObservationRow.parse(raw, "test")
            points.append(row.observation("lab", "one"))
            self.assertEqual(row.read.admitted()["scalar_values"], sent)
            self.assertEqual(
                row.read.request()["proposal"], row.read.admitted()
            )

        window = ObservationWindow(
            start=_TICK,
            end=_TICK + timedelta(minutes=30),
            bucket=timedelta(seconds=1),
            observations=tuple(points),
        )
        plan = Investigation.model_validate(adjusted_design())
        original = produce(plan, window).take()
        digest = asyncio.run(
            replay_commitment(window, original.archive.decode())
        )
        fields = {
            "source": sha256(original.source).hexdigest(),
            "plan": sha256(original.plan).hexdigest(),
            "archive": sha256(original.archive).hexdigest(),
            "roster": sha256(b"".join(original.roster)).hexdigest(),
            "selection": sha256(b"".join(original.selection)).hexdigest(),
        }
        receipt = json.dumps(
            {"fields": fields, "type": "Receipt"},
            sort_keys=True,
            separators=(",", ":"),
        )
        self.assertEqual(digest, sha256(receipt.encode()).digest())

    def test_receipt_proposal_keeps_every_scalar_including_unread_data(
        self,
    ) -> None:
        """Only scope fields are consumed, but the complete proposal is signed."""
        for index in range(30):
            signal = ((index * 7) % 13 + 1) / 14
            outcome = (((index - 1) * 7) % 13 + 1) / 14
            rng = Random(3781 + index)
            z = rng.gauss(0, 1)
            x = z / 2 + rng.gauss(0, 1)
            y = x + z + rng.gauss(0, 0.01)
            sent = [z, x, y, signal]
            residuals = [signal * 0.05, 1.0 - outcome, 1.0e-16, 5e-324]
            raw = _row(
                confidence=outcome,
                scalar_names=["z", "x", "y", "signal"],
                scalar_values=sent,
                resolution_scores=residuals,
                metadata={"ticket": 9223372036854775807, "selected": None},
            )
            row = ObservationRow.parse(raw, "test")
            admitted = row.read.admitted()
            self.assertEqual(admitted["scalar_values"], sent)
            self.assertEqual(admitted["confidence"], outcome)
            self.assertNotIn("metadata", admitted)
            self.assertNotIn("resolution_scores", admitted)
            self.assertEqual(
                row.read.request()["proposal"],
                {
                    **admitted,
                    "resolution_scores": residuals,
                    "metadata": {
                        "ticket": 9223372036854775807,
                        "selected": None,
                    },
                },
            )

    def test_missing_signed_projection_field_stops_before_transport(
        self,
    ) -> None:
        """Do not ask Gateway to authorize a key missing in the signed value."""
        raw = (
            *_row()[:-1],
            _metadata("gol_state", "ObservationState", {"event_id": "e1"}),
        )
        with self.assertRaises(ValueError):
            ObservationRow.parse(raw, "test")

    def test_wrong_input_never_reaches_estimation(self) -> None:
        for bad in (
            _row(tenant_id="other"),
            _row(entity_id="two"),
            _row(event_id="late"),
            _row(event_time=_TICK.replace(tzinfo=None).isoformat()),
            _row(state_type="other"),
            _row(scalar_values=[1.0, 2.0]),
            _row(scalar_values=[True, 2.0, 3.0]),
            _row(scalar_names=["z", "z", "y"]),
            _row(scalar_names=["z", "confidence", "y"]),
            _row(confidence=float("inf")),
        ):
            with self.assertRaises(ValueError):
                ObservationRow.parse(bad, "test").observation("lab", "one")
        with self.assertRaises(ValueError):
            ObservationRow.parse(_row(), "other")

    def test_study_checks_original_window_and_cache(self) -> None:
        end = _TICK + timedelta(minutes=15)
        props: dict[str, object] = {
            "target": "entity:one",
            "cache_key": "a" * 64,
            "status": "success",
            "window_start": _TICK.isoformat(),
            "window_end": end.isoformat(),
            "observation_count": "30",
            "investigation": "the exact report",
        }

        def read(**changes: object) -> str:
            metadata = _metadata("gol", "CausalRun", {**props, **changes})
            row = StudyRow.parse((_TICK, end, metadata), "test")
            return row.document(
                "one",
                "a" * 64,
                "instance",
                sha256(b"the exact report").digest(),
            )

        self.assertEqual(read(), "the exact report")
        for changed in (
            {"target": "entity:other"},
            {"window_end": _TICK.isoformat()},
            {"observation_count": "29"},
            {"status": "skipped"},
            {"cache_key": "b" * 64},
            {"investigation": ""},
            {"investigation": "another valid report on this key"},
        ):
            with self.assertRaises(ValueError):
                read(**changed)


if __name__ == "__main__":
    import unittest

    unittest.main()
