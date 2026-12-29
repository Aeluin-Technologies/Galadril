"""Finite diagnosis under bounded reading errors and incomplete graph support."""

from dataclasses import dataclass
from enum import StrEnum
from typing import NamedTuple

from science.causrca_eval.checks import Rivals


class Readings(NamedTuple):
    """Three simulated source slots for one membership question."""

    controller: bool | None
    instrument: bool | None
    maintenance: bool | None


class Outside(StrEnum):
    """Possible omitted mechanisms indexed by their answer signature."""

    WITH_CHANNEL = "omitted_with_channel"
    WITHOUT_CHANNEL = "omitted_without_channel"
    UNSPECIFIED = "unmodeled"


class FollowUp(StrEnum):
    """Investigation requests, with no transition to an established cause."""

    AUDIT_GRAPH = "audit_graph_and_telemetry"
    RECHECK = "obtain_independent_readings"
    DISTINGUISH = "distinguish_remaining_mechanisms"
    VERIFY_SCOPE = "check_for_omitted_cofaults"


@dataclass(frozen=True, slots=True)
class Decision:
    """Surviving cases and optional lead for review under the stated bound."""

    named: Rivals
    outside: tuple[Outside, ...]
    membership: bool | None
    review: str | None
    follow_up: FollowUp


def challenge(rivals: Rivals, frozen: tuple[str, ...]) -> str | None:
    """Challenge the old minimax lead or a previously untested explanation."""
    universe = {channel for rival in rivals for channel in rival}
    if not universe.issuperset(frozen):
        raise ValueError("inspection outside the active parent universe")
    return next(iter(frozen), min(universe, default=None))


def _compatible(readings: Readings) -> tuple[bool, ...]:
    return tuple(
        value
        for value in (True, False)
        if sum(r is not None and r != value for r in readings) <= 1
    )


def inspect(
    rivals: Rivals,
    question: str | None,
    readings: Readings,
    *,
    open_world: bool,
) -> Decision:
    """Retain every hypothesis allowing at most one incorrect returned value.

    Missing readings impose no constraint. With an open graph each feasible
    answer can arise outside the named family. A singleton review requires
    independent support for the sole named member under the error bound.
    """
    if question is None:
        if rivals or any(r is not None for r in readings):
            raise ValueError("a named family or reading requires a question")
        outside = (Outside.UNSPECIFIED,) if open_world else ()
        return Decision((), outside, None, None, FollowUp.AUDIT_GRAPH)

    possible = _compatible(readings)
    named = tuple(r for r in rivals if (question in r) in possible)
    outside = (
        tuple(
            Outside.WITH_CHANNEL if answer else Outside.WITHOUT_CHANNEL
            for answer in possible
        )
        if open_world
        else ()
    )
    supported = set(possible) if open_world else {question in r for r in named}
    membership = next(iter(supported)) if len(supported) == 1 else None
    review = (
        question if possible == (True,) and named == ((question,),) else None
    )

    if not named:
        follow_up = FollowUp.AUDIT_GRAPH
    elif len(possible) > 1:
        follow_up = FollowUp.RECHECK
    elif review is None:
        follow_up = FollowUp.DISTINGUISH
    else:
        follow_up = FollowUp.VERIFY_SCOPE
    return Decision(named, outside, membership, review, follow_up)


class MembershipSource(StrEnum):
    """Descriptive attribution for the original conditional determination."""

    UNDETERMINED = "undetermined"
    PRIOR_ONLY = "prior_only"
    CORROBORATED = "prior_and_inspection"
    INSPECTION = "inspection_only"


def membership_source(
    rivals: Rivals,
    question: str | None,
    readings: Readings,
    *,
    open_world: bool,
) -> MembershipSource:
    """Distinguish model support from a decisive panel without changing a grade.

    Compare the frozen answer with the same model under complete nonresponse.
    A corroboration requires both the model alone and the bounded error
    constraint alone to imply the answer. A contradiction that eliminates
    every named possibility in a closed family is still undetermined.
    """
    observed = inspect(rivals, question, readings, open_world=open_world)
    if observed.membership is None:
        return MembershipSource.UNDETERMINED
    prior = inspect(
        rivals, question, Readings(None, None, None), open_world=open_world
    )
    if prior.membership is None:
        return MembershipSource.INSPECTION
    if _compatible(readings) == (observed.membership,):
        return MembershipSource.CORROBORATED
    return MembershipSource.PRIOR_ONLY
