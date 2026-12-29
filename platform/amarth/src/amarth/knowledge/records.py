"""Parse authorized assertion snapshots and constrain directional hypotheses."""

import re
from typing import Annotated, Literal

from amarth.knowledge.classes import Arrow
from pydantic import BaseModel, ConfigDict, Field

type Token = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")]
type Kind = Literal["edge", "candidate", "relation", "invariant", "observe"]


class Record(BaseModel):
    """Retain the complete immutable evidence coordinates of a released claim."""

    model_config = ConfigDict(
        frozen=True, strict=True, extra="forbid", hide_input_in_errors=True
    )
    revision: Annotated[int, Field(ge=1, le=8)]
    key: Token
    operation: Literal["put"]
    predicate: Kind
    subject: Token
    object: Token
    context: Token
    sign: Literal["pos", "neg"]
    begin: Annotated[int, Field(ge=1, le=100)]
    end: Annotated[int, Field(ge=2, le=101)]
    source: Token

    @property
    def pair(self) -> Arrow:
        """Return ordered arguments without coercing relations into arrows."""
        return self.subject, self.object


def _integer(raw: str) -> int:
    if re.fullmatch(r"[1-9][0-9]{0,2}", raw) is None:
        raise ValueError("Invalid snapshot coordinate")
    return int(raw)


def _record(line: str) -> Record:
    rev, key, op, kind, left, right, context, sign, lo, hi, source = line.split(
        "\t"
    )
    row = Record.model_validate(
        dict(
            revision=_integer(rev),
            key=key,
            operation=op,
            predicate=kind,
            subject=left,
            object=right,
            context=context,
            sign=sign,
            begin=_integer(lo),
            end=_integer(hi),
            source=source,
        )
    )
    if row.begin >= row.end or source == "none":
        raise ValueError("Invalid evidence interval or source")
    return row


type Snapshot = tuple[Record, ...]


def parse(data: bytes) -> Snapshot:
    """Decode canonical current rows only. Prior rights checks belong to the host."""
    if not data:
        return ()
    if len(data) > 16_384 or not data.endswith(b"\n") or data.count(b"\n") > 64:
        raise ValueError("Invalid snapshot size")
    rows = tuple(
        _record(line) for line in data[:-1].decode("ascii").split("\n")
    )
    if [r.key for r in rows] != sorted({r.key for r in rows}):
        raise ValueError("Ambiguous snapshot order")
    return rows


class Scope(BaseModel):
    """A fixed one-hop source, receiver and asset class in this test profile."""

    model_config = ConfigDict(
        frozen=True, strict=True, extra="forbid", hide_input_in_errors=True
    )
    target: Token
    origin: Token
    profile: Token

    def includes(self, row: Record) -> bool:
        """Scope even currently ineffective competitors and negative evidence."""
        if row.predicate in ("relation", "invariant"):
            return row.pair == (self.origin, self.target)
        return row.context in (self.target, self.origin)


def _support(
    rows: Snapshot, pins: Snapshot, kind: Kind, pair: Arrow, context: str
) -> tuple[bool, bool]:
    selected = tuple(
        r
        for r in rows
        if r.predicate == kind and r.pair == pair and r.context == context
    )
    present = any(r.sign == "pos" and r in pins for r in selected)
    opposed = any(r.sign == "neg" for r in selected)
    return present and not opposed, present and opposed


def restrictions(
    scope: Scope, rows: Snapshot, pins: Snapshot
) -> tuple[tuple[Arrow, ...], bool]:
    """Admit only exact reviewed positive premises with no current contest.

    A cross-context direction additionally needs the typed source-receiver
    link and a separate invariance declaration for the receiving mechanism.
    A negative assertion never supplies a reverse direction.
    """
    relation, contested = _support(
        rows, pins, "relation", (scope.origin, scope.target), scope.profile
    )
    accepted: set[Arrow] = set()
    for claim in rows:
        if (
            claim.predicate != "edge"
            or claim.sign != "pos"
            or claim not in pins
        ):
            continue
        if claim.context == scope.origin:
            stable, challenged = _support(
                rows,
                pins,
                "invariant",
                (scope.origin, scope.target),
                claim.object,
            )
            contested |= relation and challenged
            if not (relation and stable):
                continue
        _, challenged = _support(rows, pins, "edge", claim.pair, claim.context)
        opposite = any(
            row.predicate == "edge"
            and row.context == claim.context
            and row.sign == "pos"
            and row.pair == (claim.object, claim.subject)
            for row in rows
        )
        contested |= challenged or opposite
        accepted.add(claim.pair)
    return tuple(sorted(accepted)), contested
