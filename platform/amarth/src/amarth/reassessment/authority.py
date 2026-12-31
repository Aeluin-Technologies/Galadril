"""Experimental authorization and documented lineage for reassessment.

The trusted upstream adapter must authenticate the tenant and caller, verify
the immutable snapshot, bind each result digest to its scope and method,
and attest complete canonical source roots and transitive ancestry. It must
supply the entire comparison history. Hash syntax alone establishes none of
these properties. This module issues no credentials or certificates.
"""

from abc import abstractmethod
from dataclasses import dataclass
from enum import Enum
from re import compile
from typing import Protocol

_SHA256 = compile("[0-9a-f]{64}")
_MAX_REFERENCES = 1024
_MAX_HISTORY = 256


def require_exact_type(value: object, expected: type[object]) -> None:
    """Reject implicit conversions or subtypes at the domain boundary."""
    if type(value) is not expected:
        raise ValueError("Invalid reassessment field type")


def require_identifier(value: str) -> None:
    """Require a bounded, unpadded identifier with preserved spelling."""
    require_exact_type(value, str)
    if not 1 <= len(value) <= 256 or not value.isprintable():
        raise ValueError("Invalid reassessment identifier")
    if value.strip() != value:
        raise ValueError("Unexpected identifier padding")


def require_digest(value: str) -> None:
    """Reject noncanonical SHA-256 references without authenticating them."""
    require_exact_type(value, str)
    if _SHA256.fullmatch(value) is None:
        raise ValueError("Expected a lowercase SHA-256 reference")


def _references(values: frozenset[str]) -> None:
    require_exact_type(values, frozenset)
    if len(values) > _MAX_REFERENCES:
        raise ValueError("Too many evidence references")
    for value in values:
        require_digest(value)


@dataclass(frozen=True, slots=True)
class Scope:
    """Exact authorization context for one version of an estimand.

    Identifiers preserve case and spelling. Revisions are nonnegative signed
    64-bit integers. The snapshot pins the upstream observation cut.
    """

    tenant: str
    investigation: str
    estimand: str
    revision: int
    snapshot: str

    def __post_init__(self) -> None:
        for value in (self.tenant, self.investigation, self.estimand):
            require_identifier(value)
        require_exact_type(self.revision, int)
        if not 0 <= self.revision < 2**63:
            raise ValueError("Invalid investigation revision")
        require_digest(self.snapshot)


class Action(Enum):
    """Separate consultation from disclosure of its result."""

    READ = "read"
    RELEASE = "release"


class Authority(Protocol):
    """Caller-bound port for a live upstream authorization decision."""

    @abstractmethod
    def permits(self, scope: Scope, method: str, action: Action) -> bool:
        """Check current permission for this exact scope, method and action."""


@dataclass(frozen=True, slots=True)
class Evidence:
    """Digest of a conclusion and its upstream-attested lineage.

    Roots identify the underlying observations. Ancestors include the full
    transitive closure of intermediate derivations. Each set admits at most
    1024 entries. Omitted or aliased dependencies defeat overlap detection.
    """

    scope: Scope
    method: str
    digest: str
    roots: frozenset[str]
    ancestors: frozenset[str]

    def __post_init__(self) -> None:
        require_exact_type(self.scope, Scope)
        require_identifier(self.method)
        require_digest(self.digest)
        _references(self.roots)
        _references(self.ancestors)
        if not self.roots:
            raise ValueError("Evidence requires source roots")
        if self.digest in self.roots or self.digest in self.ancestors:
            raise ValueError("Self-referential evidence")


def authorize(
    authority: Authority, scope: Scope, method: str, action: Action
) -> None:
    """Request a fresh decision before reading or releasing a result.

    The caller must bind both checks to the same context. The publishing
    service must fence revocations at commit. A successful check alone
    cannot prevent an intervening change of authority.

    Raises:
        ValueError: The requested context or action is malformed.
        PermissionError: The port did not explicitly grant the operation.
            Backend exceptions propagate unchanged.
    """
    require_exact_type(scope, Scope)
    require_identifier(method)
    require_exact_type(action, Action)
    if authority.permits(scope, method, action) is not True:
        raise PermissionError("Reassessment action denied")


def validate_evidence(
    scope: Scope,
    method: str,
    evidence: Evidence,
    prior: tuple[Evidence, ...],
) -> bool:
    """Compare a candidate with up to 256 earlier conclusions.

    Returns:
        True if the documented lineage is disjoint from all earlier inputs.
        False permits paired comparison on overlapping inputs. Neither result
        certifies statistical independence, causal validity or authorization.

    Raises:
        ValueError: Scope, method or history is invalid, a conclusion recurs,
            or a conclusion occurs in the lineage of any compared result.
    """
    require_exact_type(scope, Scope)
    require_identifier(method)
    require_exact_type(evidence, Evidence)
    require_exact_type(prior, tuple)
    if evidence.method != method or len(prior) > _MAX_HISTORY:
        raise ValueError("Incompatible method or history size")

    _validate_lineage(scope, prior, evidence)
    inputs = evidence.roots | evidence.ancestors
    return all(
        inputs.isdisjoint(entry.roots) and inputs.isdisjoint(entry.ancestors)
        for entry in prior
    )


def _validate_lineage(
    scope: Scope, prior: tuple[Evidence, ...], evidence: Evidence
) -> None:
    """Reject reused conclusions before comparing possible shared inputs."""
    conclusions: set[str] = set()
    for entry in (*prior, evidence):
        require_exact_type(entry, Evidence)
        if entry.scope != scope:
            raise ValueError("Evidence belongs to another scope")
        if entry.digest in conclusions:
            raise ValueError("Repeated conclusion")
        conclusions.add(entry.digest)

    # Check both directions, including dependencies within the history.
    for entry in (*prior, evidence):
        if not conclusions.isdisjoint(entry.roots):
            raise ValueError("Conclusion reused as a source")
        if not conclusions.isdisjoint(entry.ancestors):
            raise ValueError("Conclusion reused as an ancestor")
