"""Project removal impact from the host's freshly recompiled GOL certificate."""

from hashlib import sha256
from typing import Annotated, Literal

from amarth.intervention import Contract, Digest
from pydantic import BaseModel, ConfigDict, Field

from .revisions import Action, Candidate, Generation

type Plugin = Annotated[str, Field(min_length=1, max_length=96)]


class _Certificate(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", hide_input_in_errors=True
    )
    format: Literal["gol.science.v1"]
    sha256: Digest
    order: tuple[Action, ...]
    predecessors: dict[Action, tuple[Action, ...]]
    obligations: dict[Action, tuple[str, ...]]
    dependents: dict[Plugin, tuple[Action, ...]]


class Impact(Contract):
    """Immutable projection of compiler-owned dependency information."""

    generation: Generation
    dependents: tuple[tuple[Plugin, tuple[Action, ...]], ...]

    def invalidated_by(self, plugin: str) -> tuple[str, ...]:
        """Resolve affected actions immediately, even when a successor cannot compile."""
        affected = dict(self.dependents).get(plugin)
        if affected is None:
            raise ValueError("Unknown contributor")
        return affected


class Withdrawal(Contract):
    """Invalidate the old footprint now and propose full successor requalification."""

    invalidated: tuple[Action, ...]
    candidate: Candidate


def replay(archived: bytes, recompiled: bytes) -> Impact:
    """Require exact compiler output from an independent, authorized host replay.

    Never accept a caller's certificate as the second argument. Equality does
    not authenticate the compiler, tenant, pins or the caller's authority.
    """
    if len(recompiled) > 32 * 1024 * 1024 or archived != recompiled:
        raise ValueError("Mismatched or oversized GOL certificate")
    item = _Certificate.model_validate_json(recompiled)
    generation = Generation(
        specification=item.sha256,
        certificate=sha256(recompiled).hexdigest(),
        actions=item.order,
    )
    roster = set(item.order)
    if (
        roster != item.predecessors.keys()
        or roster != item.obligations.keys()
        or any(not roster.issuperset(deps) for deps in item.dependents.values())
    ):
        raise ValueError("Inconsistent GOL certificate roster")
    return Impact(
        generation=generation, dependents=tuple(sorted(item.dependents.items()))
    )


def withdraw(before: Impact, plugin: str, after: Impact) -> Withdrawal:
    """Require plugin removal and retain the invalidation evidence for qualification."""
    invalidated = before.invalidated_by(plugin)
    if (
        plugin in dict(after.dependents)
        or before.generation.specification == after.generation.specification
    ):
        raise ValueError("Expected a new generation without the contributor")
    proof = sha256(
        bytes.fromhex(before.generation.certificate)
        + bytes.fromhex(after.generation.certificate)
        + plugin.encode()
    )
    return Withdrawal(
        invalidated=invalidated,
        candidate=Candidate(
            parent=before.generation.specification,
            proposed=after.generation,
            evidence=proof.hexdigest(),
            change="withdrawal",
        ),
    )
