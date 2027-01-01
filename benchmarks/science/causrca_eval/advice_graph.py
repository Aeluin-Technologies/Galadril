"""Use expert candidates to reorder an existing causRCA diagnostic ranking."""

from collections.abc import Callable

from amarth.knowledge.records import Record, parse

from science.causrca import alias
from science.causrca.channels import CHANNELS
from science.causrca_eval.checks import Graph, alarm_parents

_CHANNELS = frozenset(map(alias, CHANNELS))
_ALARMS = frozenset(alias(k) for k, kind in CHANNELS.items() if kind == "Alarm")


def _release(arcs: Graph, reader: Callable[[bytes], bytes]) -> set[str]:
    """Bind the complete release to the requested arcs and relative cut."""
    rows = "".join(
        f"1\tc{i:02d}\tput\tcandidate\t{a}\t{b}\talarm\tpos\t1\t2\texpert\n"
        for i, (a, b) in enumerate(arcs)
    ).encode("ascii")
    released = reader(b"1\t1\tnone\n" + rows)
    if type(released) is not bytes or released != rows:
        raise ValueError("Incomplete or altered expert history")
    snapshot = parse(released)
    for i, (claim, (parent, alarm)) in enumerate(
        zip(snapshot, arcs, strict=True)
    ):
        expected = Record(
            revision=1,
            key=f"c{i:02d}",
            operation="put",
            predicate="candidate",
            subject=parent,
            object=alarm,
            context="alarm",
            sign="pos",
            begin=1,
            end=2,
            source="expert",
        )
        if claim != expected:
            raise ValueError("Unexpected expert candidate")
    return {claim.subject for claim in snapshot}


def promote(
    ranking: tuple[str, ...],
    alarms: frozenset[str] | None,
    graph: Graph,
    reader: Callable[[bytes], bytes],
) -> tuple[str, ...]:
    """Move already ranked direct candidates first, preserving both orders.

    Args:
        ranking: Distinct causRCA aliases in diagnostic order.
        alarms: Active alarm aliases, or None for an ambiguous state.
        graph: Expert multigraph, including potentially repeated arcs.
        reader: One complete authorized history read for this case only.

    Returns:
        A permutation of the input. Unknown or absent alarms and empty
        candidate sets leave it unchanged without requesting a release.
        Candidates describe expert advice and do not establish fault status.

    Raises:
        ValueError: Invalid channels, duplicated ranks, more than 64 distinct
            candidate arcs, or a mismatch with the requested history.
        PermissionError: The reader refused access.
        RuntimeError: Journal transport failure.
    """
    if len(set(ranking)) != len(ranking) or not _CHANNELS.issuperset(ranking):
        raise ValueError("Invalid diagnostic ranking")
    active = alarms if alarms is not None else frozenset[str]()
    if not active.issubset(_ALARMS):
        raise ValueError("Invalid active alarm")
    groups = alarm_parents(active, graph)
    if not any(groups):
        return ranking
    if sum(map(len, groups)) > 64:
        raise ValueError("Expert history exceeds the release limit")
    arcs = tuple(
        (parent, alarm)
        for alarm, parents in zip(sorted(active), groups, strict=True)
        for parent in sorted(parents)
    )
    candidates = _release(arcs, reader)
    first = tuple(node for node in ranking if node in candidates)
    return first + tuple(node for node in ranking if node not in candidates)
