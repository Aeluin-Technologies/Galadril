"""Paired qualification and safe fallback of a conditional contrast."""

import unittest
from dataclasses import replace
from hashlib import sha256
from unittest.mock import patch

from amarth.reassessment.authority import Action, Evidence, Scope
from amarth.reassessment.calibration import (
    Calibration,
    Method,
    Observation,
    calibrate,
)
from amarth.reassessment.selection import (
    Analysis,
    Basis,
    Disposition,
    investigate,
)


def _sha(value: str) -> str:
    return sha256(value.encode()).hexdigest()


_SCOPE = Scope("tenant", "case", "total", 3, _sha("snapshot"))
_ROUTE = Method("challenge", 2)
_BASE = Method("A", 0)


def _result(method: Method, point: float | None) -> Analysis:
    return Analysis(
        Evidence(
            _SCOPE,
            method.name,
            _sha(method.name),
            frozenset({_sha("sample")}),
            frozenset(),
        ),
        point,
        None,
        measurement=_sha("roster" + method.name),
    )


class _Source:
    def __init__(self) -> None:
        self.basis = Basis.REVISED_MEASUREMENT
        self.revoke = False
        self.valid = True
        self.first = _result(_BASE, -0.3)
        self.events: list[str] = []
        self.proposal = _result(_ROUTE, 0.4)
        self.denied: tuple[str, Action] | None = None

    def permits(self, scope: Scope, method: str, action: Action) -> bool:
        return scope == _SCOPE and self.denied != (method, action)

    def analyze(self, scope: Scope, method: Method) -> Analysis:
        self.events.append(method.name)
        if method == _BASE:
            return self.first
        return self.proposal

    def admissible(self, scope: Scope, method: Method) -> bool:
        return method == _BASE or self.valid

    def examine(self, initial: Analysis, review: Analysis) -> Basis:
        return self.basis

    def independent(self, first: Evidence, second: Evidence) -> bool:
        return True

    def withdrawn(self, evidence: Evidence) -> bool:
        return self.revoke and len(self.events) > 1


def _policy(gain: float) -> Calibration:
    return calibrate(
        _SCOPE,
        _sha("domain"),
        _BASE,
        (_ROUTE,),
        tuple(
            Observation(_sha(str(i)), True, ((gain, gain),)) for i in range(120)
        ),
    )


class SelectionTest(unittest.TestCase):
    """No implicit access, statistical pooling, or recovery by voting."""

    def test_interval_requires_a_finite_enclosed_estimate(self) -> None:
        result = _result(_BASE, 0.25)
        for point, bounds in (
            (None, (0.0, 0.5)),
            (0.25, (0.5, 0.0)),
            (0.25, (0.0, float("inf"))),
            (0.25, (0.0, 0.125)),
        ):
            with self.assertRaisesRegex(ValueError, "invalid uncertainty"):
                replace(result, point=point, interval=bounds)
        with self.assertRaisesRegex(ValueError, "Nonfinite estimate"):
            replace(result, point=float("nan"), interval=(0.0, 0.5))
        self.assertEqual(
            replace(result, interval=(0.25, 0.25)).interval, (0.25, 0.25)
        )

    def test_design_rejections_precede_snapshot_checks(self) -> None:
        row = Observation(_sha("1"), True, ())
        with self.assertRaisesRegex(ValueError, "Incomplete paired"):
            calibrate(_SCOPE, _sha("domain"), _BASE, (_ROUTE,), (row, row))
        with self.assertRaisesRegex(ValueError, "positive cost"):
            calibrate(_SCOPE, _sha("domain"), _BASE, (_BASE,), (row, row))
        with self.assertRaisesRegex(ValueError, "Invalid calibration design"):
            calibrate(_SCOPE, _sha("domain"), _BASE, (), (row, row))

    def test_dispute_or_schema_mismatch_precedes_abstention(self) -> None:
        for basis, shifted in (
            (Basis.DISPUTED, False),
            (Basis.COMPARABLE, True),
        ):
            source = _Source()
            source.basis = basis
            source.proposal = replace(
                source.proposal, point=None, shifted_schema=shifted
            )
            result = investigate(
                _SCOPE, _BASE, source, source, _policy(0.5), _sha("domain"), 2
            )
            self.assertIsNone(result.final)
            self.assertEqual(result.disposition, Disposition.DISPUTED)

    def test_touching_intervals_and_equal_repaired_points(self) -> None:
        source = _Source()
        source.first = replace(source.first, interval=(-0.4, -0.3))
        source.proposal = replace(
            source.proposal, point=-0.3, interval=(-0.3, 0.0)
        )
        with patch.object(source, "independent", side_effect=AssertionError):
            result = investigate(
                _SCOPE, _BASE, source, source, _policy(0.5), _sha("domain"), 2
            )
        self.assertEqual(result.disposition, Disposition.AGREEMENT)
        self.assertEqual(result.final, source.proposal)

    def test_all_rechecks_precede_release_even_after_withdrawal(self) -> None:
        source = _Source()
        source.revoke = True
        events: list[tuple[str, Action]] = []

        def permit(scope: Scope, method: str, action: Action) -> bool:
            events.append((method, action))
            return scope == _SCOPE

        with patch.object(source, "permits", new=permit):
            run = investigate(
                _SCOPE, _BASE, source, source, _policy(0.5), _sha("domain"), 2
            )
        self.assertEqual(run.disposition, Disposition.INVALIDATED)
        self.assertEqual(
            events,
            [
                (_BASE.name, Action.READ),
                (_BASE.name, Action.READ),
                (_ROUTE.name, Action.READ),
                (_ROUTE.name, Action.READ),
                (_BASE.name, Action.READ),
                (_ROUTE.name, Action.READ),
                (_BASE.name, Action.RELEASE),
                (_ROUTE.name, Action.RELEASE),
            ],
        )

    def test_retains_standalone_without_verified_gain_or_budget(self) -> None:
        for gain, budget in ((0.0, 3), (-0.5, 3), (0.5, 0)):
            with self.subTest(gain=gain, budget=budget):
                source = _Source()
                run = investigate(
                    _SCOPE,
                    _BASE,
                    source,
                    source,
                    _policy(gain),
                    _sha("domain"),
                    budget,
                )
                self.assertEqual(source.events, ["A"])
                self.assertEqual(run.initial, run.final)
                self.assertIsNone(run.review)

    def test_keeps_the_original_and_never_averages_a_revision(self) -> None:
        source = _Source()
        result = investigate(
            _SCOPE, _BASE, source, source, _policy(0.5), _sha("domain"), 2
        )
        self.assertEqual(source.events, ["A", "challenge"])
        self.assertEqual(result.initial.point, -0.3)
        self.assertEqual(result.final, source.proposal)
        self.assertEqual(result.disposition, Disposition.REVISED)
        self.assertFalse(result.corroborated)

    def test_expired_domain_is_ineligible(self) -> None:
        source = _Source()
        result = investigate(
            _SCOPE, _BASE, source, source, _policy(0.5), _sha("drift"), 9
        )
        self.assertEqual(result.initial, result.final)
        self.assertEqual(source.events, ["A"])

    def test_shared_sample_agreement_adds_no_independent_support(self) -> None:
        source = _Source()
        source.proposal = replace(
            source.proposal, point=-0.3, measurement=source.first.measurement
        )
        run = investigate(
            _SCOPE, _BASE, source, source, _policy(0.5), _sha("domain"), 2
        )
        self.assertFalse(run.corroborated)
        self.assertEqual(run.initial, run.final)

    def test_an_abstaining_challenger_cannot_displace_a_result(self) -> None:
        source = _Source()
        source.proposal = replace(source.proposal, point=None)
        run = investigate(
            _SCOPE, _BASE, source, source, _policy(0.5), _sha("domain"), 2
        )
        self.assertEqual(run.initial, run.final)

    def test_recheck_all_rights_before_release(self) -> None:
        for method in (_BASE, _ROUTE):
            source = _Source()
            source.denied = (method.name, Action.RELEASE)
            with self.assertRaises(PermissionError):
                investigate(
                    _SCOPE,
                    _BASE,
                    source,
                    source,
                    _policy(0.5),
                    _sha("domain"),
                    2,
                )

    def test_refusal_withdrawal_and_unresolved_conflict(self) -> None:
        source = _Source()
        source.valid = False
        result = investigate(
            _SCOPE, _BASE, source, source, _policy(0.5), _sha("domain"), 3
        )
        self.assertEqual(source.events, ["A"])
        self.assertEqual(result.initial, result.final)
        source = _Source()
        source.revoke = True
        result = investigate(
            _SCOPE, _BASE, source, source, _policy(0.5), _sha("domain"), 2
        )
        self.assertIsNone(result.final)
        self.assertEqual(result.disposition, Disposition.INVALIDATED)
        source = _Source()
        source.basis = Basis.COMPARABLE
        run = investigate(
            _SCOPE, _BASE, source, source, _policy(0.5), _sha("domain"), 2
        )
        self.assertIsNone(run.final)
        self.assertEqual(run.disposition, Disposition.DISPUTED)

    def test_disjoint_intervals_require_review_even_for_a_repair(self) -> None:
        source = _Source()
        source.first = replace(source.first, interval=(-0.4, -0.2))
        source.proposal = replace(source.proposal, interval=(0.2, 0.5))
        run = investigate(
            _SCOPE, _BASE, source, source, _policy(0.5), _sha("domain"), 2
        )
        self.assertIsNone(run.final)
        self.assertEqual(run.disposition, Disposition.DISPUTED)

    def test_separate_provenance_and_agreement_can_corroborate(self) -> None:
        source = _Source()
        source.basis = Basis.COMPARABLE
        source.first = replace(source.first, interval=(-0.4, -0.2))
        evidence = replace(
            source.proposal.evidence, roots=frozenset({_sha("other")})
        )
        source.proposal = replace(
            source.proposal,
            point=-0.35,
            interval=(-0.5, -0.25),
            evidence=evidence,
        )
        run = investigate(
            _SCOPE, _BASE, source, source, _policy(0.5), _sha("domain"), 2
        )
        self.assertTrue(run.corroborated)
        self.assertEqual(run.initial, run.final)

    def test_no_cross_fit_leak_or_contamination(self) -> None:
        for scope in (
            replace(_SCOPE, tenant="other"),
            replace(_SCOPE, snapshot=_sha("3")),
        ):
            self.assertIsNone(
                _policy(0.5).choose(
                    scope,
                    _sha("domain"),
                    _BASE,
                    2,
                    supported=True,
                    shifted_schema=False,
                )
            )
        row = Observation(_sha("1"), True, ((1.0, 1.0),))
        with self.assertRaises(ValueError):
            calibrate(_SCOPE, _sha("domain"), _BASE, (_ROUTE,), (row, row))
        with self.assertRaises(ValueError):
            calibrate(_SCOPE, _sha("domain"), _BASE, (_ROUTE, _ROUTE), (row,))
        with self.assertRaises(ValueError):
            Observation(_sha("1"), True, ((float("nan"), 1.0),))

    def test_auxiliary_deterioration_vetoes_apparent_gain(self) -> None:
        rows = tuple(
            Observation(_sha(str(i)), True, ((0.7, -0.1),)) for i in range(120)
        )
        policy = calibrate(_SCOPE, _sha("domain"), _BASE, (_ROUTE,), rows)
        source = _Source()
        run = investigate(
            _SCOPE, _BASE, source, source, policy, _sha("domain"), 2
        )
        self.assertEqual(source.events, ["A"])
        self.assertEqual(run.initial, run.final)

    def test_invalidation_remains_effective_within_the_same_revision(
        self,
    ) -> None:
        source = _Source()
        with patch.object(source, "withdrawn", side_effect=[True, False]):
            run = investigate(
                _SCOPE, _BASE, source, source, _policy(0.5), _sha("domain"), 3
            )
        self.assertIsNone(run.final)
        self.assertEqual(source.events, ["A"])

    def test_strata_cost_and_failed_support_are_not_interchangeable(
        self,
    ) -> None:
        cheap = Method("low", 1)
        rows = tuple(
            Observation(_sha(str(i)), False, ((0.8, 0.5), (0.7, 0.6)), True)
            for i in range(120)
        )
        policy = calibrate(_SCOPE, _sha("domain"), _BASE, (_ROUTE, cheap), rows)
        for supported in (True, False):
            for shifted in (True, False):
                expected = cheap if shifted and not supported else None
                self.assertEqual(
                    policy.choose(
                        _SCOPE,
                        _sha("domain"),
                        _BASE,
                        2,
                        supported=supported,
                        shifted_schema=shifted,
                    ),
                    expected,
                )
        source = _Source()
        source.first = replace(source.first, point=None, shifted_schema=True)
        source.proposal = replace(source.proposal, shifted_schema=True)
        policy = calibrate(
            _SCOPE,
            _sha("domain"),
            _BASE,
            (_ROUTE,),
            tuple(replace(r, gains=r.gains[:1]) for r in rows),
        )
        run = investigate(
            _SCOPE, _BASE, source, source, policy, _sha("domain"), 3
        )
        self.assertEqual(run.disposition, Disposition.COMPLETED)
        self.assertEqual(run.final, source.proposal)


if __name__ == "__main__":
    unittest.main()
