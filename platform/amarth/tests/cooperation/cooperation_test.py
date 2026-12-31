"""Contract checks for bounded private scientific reviews."""

from datetime import UTC, datetime, timedelta
from itertools import product
from json import dumps
from unittest import TestCase, main

from amarth.cooperation.evidence import Comparison, Evidence, residuals
from amarth.cooperation.impact import replay, withdraw
from amarth.cooperation.revisions import (
    Budget,
    Candidate,
    Cycle,
    Decision,
    Generation,
)
from amarth.observations import Observation, ObservationWindow
from amarth.study import (
    Investigation,
    investigate,
    plan_revision,
    review_follow_up,
)


def digest(number: int) -> str:
    """Make deterministic test fingerprints."""
    return f"{number:064x}"


def generation(number: int) -> Generation:
    """One already verified GOL generation."""
    return Generation(
        specification=digest(number),
        certificate=digest(100 + number),
        actions=("model.solve",),
    )


def start(attempts: int = 8, depth: int = 8, propagation: int = 8) -> Cycle:
    """Open one finite review under a fixed admission."""
    return Cycle(
        baseline=generation(0),
        budget=Budget(attempts=attempts, depth=depth, propagation=propagation),
    )


def submit(cycle: Cycle, number: int) -> Cycle:
    """Propose a new structure without claiming approval."""
    return cycle.append(
        Candidate(
            parent=cycle.head.specification,
            proposed=generation(number),
            evidence=digest(200 + number),
            change="structural",
        )
    )


def record(cycle: Cycle, kind: str) -> Cycle:
    """Attach the external review to this exact branch."""
    return cycle.append(
        Decision.model_validate(
            dict(
                kind=kind,
                predecessor=cycle.commitment,
                receipt=digest(300 + len(cycle.events)),
                qualified_actions=next(
                    (
                        event.proposed.actions
                        for event in reversed(cycle.events)
                        if isinstance(event, Candidate)
                    ),
                    (),
                )
                if kind == "qualified"
                else (),
            )
        )
    )


class TerminationTest(TestCase):
    """Compare exhaustive proposals with a first-repeat reference."""

    def test_histories(self) -> None:
        for path in product(range(4), repeat=4):
            cycle = start()
            seen = [0]
            for item in path:
                pending = submit(cycle, item)
                if item in seen:
                    expected = (
                        "converged" if seen[-1] == item else "oscillation"
                    )
                    self.assertEqual(pending.status, expected)
                    with self.assertRaises(ValueError):
                        submit(pending, 9)
                    break
                seen.append(item)
                self.assertEqual(pending.status, "candidate")
                cycle = record(record(pending, "qualified"), "approved")
                self.assertEqual(cycle.head, generation(item))
            self.assertEqual(
                cycle, Cycle.model_validate_json(cycle.model_dump_json())
            )

    def test_no_promotion(self) -> None:
        candidate = submit(start(), 1)
        for invalid in ("approved", "published"):
            with self.assertRaises(ValueError):
                record(candidate, invalid)
        approved = record(record(candidate, "qualified"), "approved")
        self.assertEqual(approved.status, "approved")
        self.assertEqual(record(approved, "published").status, "published")
        denied = record(candidate, "rejected")
        self.assertEqual(denied.head, generation(0))
        self.assertEqual(submit(denied, 1).status, "duplicate")
        self.assertEqual(record(candidate, "abstained").status, "abstained")

    def test_no_partial_qualification(self) -> None:
        candidate = submit(start(), 1)
        for roster in ((), ("model.forecast",), ("model.solve", "model.extra")):
            with self.assertRaises(ValueError):
                candidate.append(
                    Decision(
                        kind="qualified",
                        predecessor=candidate.commitment,
                        receipt=digest(7),
                        qualified_actions=roster,
                    )
                )
        self.assertEqual(
            submit(
                record(
                    record(submit(start(attempts=1), 1), "qualified"),
                    "approved",
                ),
                2,
            ).status,
            "attempt_limit",
        )

    def test_bounds(self) -> None:
        self.assertEqual(
            record(submit(start(attempts=1), 1), "rejected").status,
            "attempt_limit",
        )
        for initial, stop in (
            (start(depth=1), "depth_limit"),
            (start(propagation=1), "propagation_limit"),
        ):
            approved = record(
                record(submit(initial, 1), "qualified"), "approved"
            )
            self.assertEqual(submit(approved, 2).status, stop)


def certificate(old: bool) -> bytes:
    actions = ["base.feed", "model.solve"] if old else ["model.solve"]
    return dumps(
        dict(
            format="gol.science.v1",
            sha256=digest(int(old)),
            order=actions,
            predecessors={
                action: actions[:i] for i, action in enumerate(actions)
            },
            obligations={a: [a] for a in actions},
            dependents={
                "model": ["model.solve"],
                **({"base": actions} if old else {}),
            },
        )
    ).encode()


class InvalidationTest(TestCase):
    def test_withdrawal(self) -> None:
        old, new = certificate(True), certificate(False)
        original = replay(old, old)
        successor = replay(new, new)
        with self.assertRaises(ValueError):
            replay(old, new)
        for missing, after in (("other", successor), ("base", original)):
            with self.assertRaises(ValueError):
                withdraw(original, missing, after)
        self.assertEqual(
            original.invalidated_by("base"), ("base.feed", "model.solve")
        )
        reviewed = withdraw(original, "base", successor)
        self.assertEqual(reviewed.invalidated, ("base.feed", "model.solve"))
        self.assertEqual(reviewed.candidate.proposed.actions, ("model.solve",))
        self.assertEqual(
            reviewed.candidate.parent, original.generation.specification
        )
        self.assertEqual(original, replay(old, old))
        cycle = Cycle(
            baseline=original.generation,
            budget=Budget(attempts=2, depth=1, propagation=2),
        ).append(reviewed.candidate)
        with self.assertRaises(ValueError):
            record(cycle, "approved")
        with self.assertRaises(ValueError):
            cycle.append(
                Decision(
                    kind="qualified", predecessor=digest(4), receipt=digest(3)
                )
            )
        self.assertEqual(
            record(record(cycle, "qualified"), "approved").head,
            successor.generation,
        )


class ComparisonTest(TestCase):
    def test_replayed_follow_up(self) -> None:
        """Retain competing hypotheses even when neither delivers an estimate."""
        plan = Investigation.model_validate(
            {
                "version": 1,
                "control": 0.0,
                "intervention": 1.0,
                "variables": [
                    {"name": name, "feature": f"sensor.{name}"} for name in "xy"
                ],
                "treatment": "x",
                "outcome": "y",
                "graphs": [
                    {"name": name, "edges": [{"source": a, "target": b}]}
                    for name, a, b in (
                        ("forward", "x", "y"),
                        ("reverse", "y", "x"),
                    )
                ],
            }
        )
        step = timedelta(seconds=1)
        origin = datetime(2026, 1, 1, tzinfo=UTC)
        window = ObservationWindow(
            start=origin,
            end=origin + 8 * step,
            bucket=step,
            observations=tuple(
                Observation(
                    observation_id=str(i),
                    graph_node_id="id",
                    observed_at=origin + i * step,
                    observation_type="sensor",
                    scalar_values={"x": float(i), "y": float(i * i)},
                )
                for i in range(8)
            ),
        )
        parent = investigate(plan, window).model_dump_json()
        key = digest(1)
        successor = plan.model_copy(update={"previous_run": key})
        guide = plan_revision(successor, 1.0, parent)
        child = investigate(
            successor,
            window,
            predecessor=guide.predecessor,
            revision_plan=guide,
        )
        review = review_follow_up(key, parent, child.model_dump_json())
        self.assertEqual(len(review.report.dossier.proposals), 2)
        self.assertTrue(
            any(row.status == "abstained" for row in review.report.records)
        )
        self.assertEqual(len(review.requests), 1)
        outcome = Evidence(
            artifact=digest(2),
            kind="simulation",
            outcome="reported",
            validity=digest(3),
        )
        comparison = Comparison(autonomous=outcome, alternatives=())
        linked = comparison.with_review(review)
        self.assertEqual(linked.investigation, child.dossier.commitment)
        self.assertEqual(linked.autonomous, comparison.autonomous)
        self.assertNotEqual(
            linked.propose(generation(0), generation(1), "parametric").evidence,
            comparison.propose(
                generation(0), generation(1), "parametric"
            ).evidence,
        )
        with self.assertRaises(ValueError):
            Comparison(
                autonomous=outcome, alternatives=(), investigation=digest(9)
            ).with_review(review)
        with self.assertRaises(ValueError):
            Comparison(
                autonomous=outcome,
                alternatives=(
                    Evidence(
                        artifact=digest(2),
                        kind="observation",
                        outcome="reported",
                        validity=digest(3),
                    ),
                ),
            )

    def test_retention_and_overlap(self) -> None:
        def entry(source: int, assumption: int) -> Evidence:
            return Evidence(
                artifact=digest(source + assumption),
                kind="estimate",
                outcome="negative",
                validity=digest(1),
                sources=(digest(source),),
                assumptions=(digest(assumption),),
            )

        review = Comparison(
            autonomous=entry(1, 2),
            alternatives=(
                entry(1, 3),
                entry(4, 2),
                entry(3, 4),
                Evidence(
                    artifact=digest(8),
                    kind="hypothesis",
                    outcome="abstained",
                    validity=digest(6),
                ),
            ),
        )
        self.assertEqual(
            review.information(),
            ("shared", "shared", "disjoint_declared", "unknown"),
        )
        self.assertEqual(
            review, Comparison.model_validate_json(review.model_dump_json())
        )
        self.assertEqual(residuals((3.0, 4.0), (1.0, 5.0)), (2.0, -1.0))
        for bad in ((), (2.0,), (float("nan"), 1.0)):
            with self.assertRaises(ValueError):
                residuals((3.0, 4.0), bad)


if __name__ == "__main__":
    main()
