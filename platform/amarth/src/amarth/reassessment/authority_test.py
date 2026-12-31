"""Contract checks for scoped reads, releases and lineage comparisons."""

import unittest
from dataclasses import dataclass, field, replace

from amarth.reassessment.authority import (
    Action,
    Evidence,
    Scope,
    authorize,
    validate_evidence,
)

_SCOPE = Scope("tenant", "case", "effect", 1, "a" * 64)
_METHOD = "baseline"
_FIRST = Evidence(
    _SCOPE, _METHOD, "b" * 64, frozenset({"c" * 64}), frozenset({"d" * 64})
)
_NEXT = Evidence(
    _SCOPE, "alternative", "e" * 64, frozenset({"f" * 64}), frozenset()
)


@dataclass
class _Policy:
    allow: bool = True
    calls: list[tuple[Scope, str, Action]] = field(default_factory=list)

    def permits(self, scope: Scope, method: str, action: Action) -> bool:
        self.calls.append((scope, method, action))
        return self.allow


class _Unavailable:
    def permits(self, scope: Scope, method: str, action: Action) -> bool:
        raise TimeoutError("unavailable")


class AuthorityTest(unittest.TestCase):
    """Check that neither permission nor independent evidence is inferred."""

    def test_release_checks_current_authority_after_permitted_read(
        self,
    ) -> None:
        policy = _Policy()
        authorize(policy, _SCOPE, _METHOD, Action.READ)
        policy.allow = False
        with self.assertRaises(PermissionError):
            authorize(policy, _SCOPE, _METHOD, Action.RELEASE)
        with self.assertRaises(PermissionError):
            authorize(policy, _SCOPE, _METHOD, Action.READ)
        self.assertEqual(
            policy.calls,
            [
                (_SCOPE, _METHOD, Action.READ),
                (_SCOPE, _METHOD, Action.RELEASE),
                (_SCOPE, _METHOD, Action.READ),
            ],
        )

    def test_backend_failures_propagate(self) -> None:
        for action in Action:
            with self.assertRaises(TimeoutError):
                authorize(_Unavailable(), _SCOPE, _METHOD, action)

    def test_invalid_method_never_reaches_authority(self) -> None:
        policy = _Policy()
        for method in ("", " x", "x\n", "x" * 257):
            with self.assertRaises(ValueError):
                authorize(policy, _SCOPE, method, Action.READ)
            with self.assertRaises(ValueError):
                replace(_FIRST, method=method)
        self.assertFalse(policy.calls)

    def test_reject_invalid_scope_and_references(self) -> None:
        for revision in (-1, True, 2**63):
            with self.assertRaises(ValueError):
                replace(_SCOPE, revision=revision)
        with self.assertRaises(ValueError):
            replace(_SCOPE, tenant="")
        with self.assertRaises(ValueError):
            replace(_SCOPE, investigation=" invalid")
        with self.assertRaises(ValueError):
            replace(_SCOPE, estimand="outcome\x00")
        for value in ("", "a" * 63, "A" * 64, "g" * 64, "1" * 65):
            with self.assertRaises(ValueError):
                replace(_SCOPE, snapshot=value)
            with self.assertRaises(ValueError):
                replace(_FIRST, digest=value)
            with self.assertRaises(ValueError):
                replace(_FIRST, roots=frozenset({value}))
            with self.assertRaises(ValueError):
                replace(_FIRST, ancestors=frozenset({value}))

    def test_require_bounded_nonempty_provenance(self) -> None:
        many = frozenset(f"{i:064x}" for i in range(1025))
        with self.assertRaises(ValueError):
            replace(_FIRST, roots=frozenset())
        with self.assertRaises(ValueError):
            replace(_FIRST, roots=many)
        with self.assertRaises(ValueError):
            replace(_FIRST, ancestors=many)

    def test_context_must_match_every_entry(self) -> None:
        for scope in (
            replace(_SCOPE, tenant="other"),
            replace(_SCOPE, investigation="other"),
            replace(_SCOPE, estimand="other"),
            replace(_SCOPE, revision=2),
            replace(_SCOPE, snapshot="0" * 64),
        ):
            with self.assertRaises(ValueError):
                validate_evidence(scope, _METHOD, _FIRST, ())
            with self.assertRaises(ValueError):
                validate_evidence(
                    _SCOPE,
                    _NEXT.method,
                    _NEXT,
                    (replace(_FIRST, scope=scope),),
                )
        with self.assertRaises(ValueError):
            validate_evidence(_SCOPE, _NEXT.method, _FIRST, ())

    def test_distinguish_disjoint_from_paired_comparisons(self) -> None:
        self.assertTrue(validate_evidence(_SCOPE, _METHOD, _FIRST, ()))
        self.assertTrue(
            validate_evidence(_SCOPE, _NEXT.method, _NEXT, (_FIRST,))
        )
        for paired in (
            replace(_NEXT, roots=_FIRST.roots),
            replace(_NEXT, ancestors=_FIRST.ancestors),
            replace(_NEXT, roots=_FIRST.ancestors),
            replace(_NEXT, ancestors=_FIRST.roots),
        ):
            self.assertFalse(
                validate_evidence(_SCOPE, paired.method, paired, (_FIRST,))
            )

    def test_refuse_direct_and_transitive_self_confirmation(self) -> None:
        for digest in (_NEXT.digest, _FIRST.digest):
            with self.assertRaises(ValueError):
                linked = replace(_NEXT, roots=frozenset({digest}))
                validate_evidence(_SCOPE, linked.method, linked, (_FIRST,))
            with self.assertRaises(ValueError):
                linked = replace(_NEXT, ancestors=frozenset({digest}))
                validate_evidence(_SCOPE, linked.method, linked, (_FIRST,))
        for digest in (_FIRST.digest, *_FIRST.roots, *_FIRST.ancestors):
            with self.assertRaises(ValueError):
                linked = replace(_NEXT, digest=digest)
                validate_evidence(_SCOPE, linked.method, linked, (_FIRST,))

    def test_validate_previous_history_before_comparison(self) -> None:
        for invalid in (
            _FIRST,
            replace(_FIRST, digest="1" * 64, roots=frozenset({_FIRST.digest})),
        ):
            with self.assertRaises(ValueError):
                validate_evidence(
                    _SCOPE, _NEXT.method, _NEXT, (_FIRST, invalid)
                )


if __name__ == "__main__":
    unittest.main()
