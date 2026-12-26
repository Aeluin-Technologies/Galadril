"""Private matched pilot. Ranking adapters must never receive grader inputs."""

from __future__ import annotations

import hashlib
import math
from collections import Counter
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from grader import Arm, Outcome, Score, grade, pilot, schedule, selected
from measure import History
from representation.views import Session, Time, Turn, Unit, View, project


class Variant(StrEnum):
    """Prespecified representations. No automatic switching."""

    P0 = "session"
    P1 = "half"
    P2 = "literal"
    SORTED = "sorted"
    ASOF = "asof"


@dataclass(frozen=True, slots=True, repr=False)
class Response:
    """Private terminal ordinals and authorized context boundaries."""

    outcome: Outcome
    order: tuple[int, ...]
    prefix_lengths: tuple[int, ...]
    aliases: int = 0
    tie_changed: bool = False


class Methods(Protocol):
    """One fresh scope per call, no outcome or source labels."""

    def admission(self) -> AbstractContextManager[None]:
        """Include representation construction in each consumer's budget."""
        ...

    def execute(
        self, arm: Arm, view: View, query: str, *, control: bool
    ) -> Response:
        """A trusted adapter projects only permitted fields into isolated workers."""
        ...


@dataclass(frozen=True, slots=True, repr=False)
class Case:
    """Internal diagnostics retained until the full registered cohort is closed."""

    variant: Variant
    category: str
    scores: dict[Arm, Score]
    outcomes: dict[Arm, Outcome]
    control: Outcome | None
    control_score: Score | None
    commitment: bytes
    aliases: int
    tie_changed: bool


def masked(source: History) -> History:
    """Replace all annotations and raw identifiers for the pilot replay."""
    copy = source.model_copy(deep=True)
    copy.question_id = "masked_abs"
    copy.question_type = "masked"
    copy.answer = "masked"
    copy.haystack_session_ids = [
        str(i) for i in range(len(copy.haystack_sessions))
    ]
    copy.answer_session_ids = []
    for turns in copy.haystack_sessions:
        for turn in turns:
            turn.has_answer = not turn.has_answer
    return copy


def representation(source: History, variant: Variant) -> View:
    """Filter before assigning opaque ordinals, indexing or counting candidates."""
    sessions = tuple(
        Session(
            stamp=date,
            turns=tuple(Turn(role=t.role, content=t.content) for t in turns),
        )
        for date, turns in zip(
            source.haystack_dates, source.haystack_sessions, strict=True
        )
    )
    return project(
        sessions,
        source.question_date,
        time={Variant.SORTED: Time.SORTED, Variant.ASOF: Time.ASOF}.get(
            variant, Time.RELEASE
        ),
        unit=Unit.HALF if variant == Variant.P1 else Unit.SESSION,
        enrich=variant == Variant.P2,
    )


def _covered(
    source: History, view: View, limits: tuple[int, ...]
) -> frozenset[int]:
    covered: set[int] = set()
    for i, (piece, limit) in enumerate(zip(view.pieces, limits, strict=True)):
        if type(limit) is not int or not 0 <= limit <= len(piece.anchor_text):
            raise ValueError("Invalid evidence boundary")
        turns = source.haystack_sessions[view.origins[piece.parent]]
        end = 0
        for turn in turns[piece.first : piece.end]:
            end += len(" ".join(turn.content.split()))
            if turn.has_answer and turn.content.strip() and end <= limit:
                covered.add(i)
            end += 1
    return frozenset(covered)


def run_history(
    source: History, position: int, variant: Variant, methods: Methods
) -> Case:
    """Execute every scheduled arm before the grader examines answer annotations."""
    if len(source.haystack_session_ids) != len(source.haystack_sessions):
        raise ValueError("Misaligned source")
    with methods.admission():
        query = " ".join(source.question.split())
        rejected = False
        try:
            view = representation(source, variant)
            size = (
                sum(len(t.encode()) + 1 for t in (*view.texts, query))
                + len(str(len(view.pieces)))
                + 1
            )
            rejected = (
                not 0 < len(query) <= 2048
                or any(len(t) > 16384 for t in view.texts)
                or size > 16 * 2**20
            )
        except ValueError:
            view = View((), ())
            rejected = True

    def request(arm: Arm, *, control: bool = False) -> Response:
        if rejected or not view.pieces:
            return Response(
                Outcome.CAP if rejected else Outcome.NO_INPUT, (), ()
            )
        return methods.execute(arm, view, query, control=control)

    responses = {arm: request(arm) for arm in schedule(position)}
    control = (
        request(Arm.OFFICIAL, control=True) if variant == Variant.P2 else None
    )
    origins = tuple(view.origins[p.parent] for p in view.pieces)
    gold = frozenset(
        i
        for i, key in enumerate(source.haystack_session_ids)
        if key in source.answer_session_ids
    )
    abstain = source.question_id.endswith("_abs")
    if not abstain and (
        not gold
        or len(gold) != len(set(source.answer_session_ids))
        or not set(source.answer_session_ids)
        <= set(source.haystack_session_ids)
    ):
        raise ValueError("Invalid reference mapping")
    digest = hashlib.sha256(repr((view.texts, view.triples, query)).encode())

    def assess(arm: Arm, result: Response) -> Score | None:
        digest.update(
            repr(
                (
                    arm,
                    result.outcome,
                    result.order,
                    result.prefix_lengths,
                    result.aliases,
                    result.tie_changed,
                )
            ).encode()
        )
        selected(arm, result.outcome, result.order, origins)
        if result.outcome in (Outcome.GRAPH, Outcome.FALLBACK, Outcome.OK):
            covered = _covered(source, view, result.prefix_lengths)
        else:
            covered = frozenset()
        return (
            None
            if abstain
            else grade(
                arm, result.outcome, result.order, origins, gold, covered
            )
        )

    scores = {
        arm: score
        for arm, result in responses.items()
        if (score := assess(arm, result)) is not None
    }
    control_score = assess(Arm.OFFICIAL, control) if control else None
    return Case(
        variant,
        source.question_type,
        scores,
        {arm: r.outcome for arm, r in responses.items()},
        control.outcome if control else None,
        control_score,
        digest.digest(),
        responses[Arm.OFFICIAL].aliases,
        responses[Arm.OFFICIAL].tie_changed,
    )


@dataclass(frozen=True, slots=True)
class Summary:
    """Aggregate data only. Private per-history commitments stay in the grader."""

    answerable: int
    abstentions: int
    joint_coverage: int
    averages: dict[str, Score]
    counts: dict[str, dict[str, int]]
    aliases: int
    tie_changes: int
    categories: dict[str, dict[str, Score]]
    category_sizes: dict[str, int]


def _average(scores: list[Score]) -> Score:
    if not scores:
        raise ValueError("No answerable cases")
    return Score(
        *(
            math.fsum(getattr(score, key) for score in scores) / len(scores)
            for key in ("recall", "joint", "mrr", "ndcg", "context")
        )
    )


class Campaign:
    """Collect a fixed roster without releasing partial estimates."""

    def __init__(self, roster: tuple[int, ...], variant: Variant) -> None:
        if (
            not roster
            or len(set(roster)) != len(roster)
            or any(not 0 <= i < 500 for i in roster)
        ):
            raise ValueError("Invalid roster")
        self.roster = roster
        self.variant = variant
        self.rows: dict[int, Case] = {}

    def add(self, position: int, row: Case) -> None:
        """Admit each planned position exactly once."""
        if (
            position not in self.roster
            or position in self.rows
            or row.variant != self.variant
            or set(row.outcomes) != set(Arm)
            or (row.scores and set(row.scores) != set(Arm))
            or ((row.control is not None) != (self.variant == Variant.P2))
        ):
            raise ValueError("Unexpected history or methods")
        self.rows[position] = row

    def summary(self) -> Summary:
        """Retain measured failures and separate abstention workload."""
        if self.roster not in (pilot(), tuple(range(500))):
            raise ValueError("Unregistered cohort")
        if len(self.rows) != len(self.roster):
            raise ValueError("Incomplete campaign")
        rows = [self.rows[i] for i in sorted(self.roster)]
        valid = [row for row in rows if row.scores]
        if len(rows) == 500 and len(valid) != 470:
            raise ValueError("Incorrect release denominator")
        if len(valid) < 5:
            raise ValueError("Insufficient independent histories")
        cells = Counter(r.category for r in valid)
        if len(rows) < 500 or min(cells.values()) < 8:
            cells.clear()
        means = {
            arm.value: _average([r.scores[arm] for r in valid]) for arm in Arm
        }
        counts = {
            arm.value: dict(Counter(r.outcomes[arm].value for r in rows))
            for arm in Arm
        }
        if self.variant == Variant.P2:
            means["text_only"] = _average(
                [r.control_score for r in valid if r.control_score is not None]
            )
            counts["text_only"] = dict(
                Counter(r.control.value for r in rows if r.control is not None)
            )
        success = {Outcome.OK, Outcome.GRAPH, Outcome.FALLBACK}
        return Summary(
            len(valid),
            len(rows) - len(valid),
            sum(all(v in success for v in r.outcomes.values()) for r in valid),
            means,
            counts,
            sum(r.aliases for r in rows),
            sum(r.tie_changed for r in rows),
            {
                category: {
                    arm.value: _average(
                        [r.scores[arm] for r in valid if r.category == category]
                    )
                    for arm in Arm
                }
                for category in sorted(cells)
            },
            dict(cells),
        )


def replay(
    source: History,
    position: int,
    variant: Variant,
    fresh: Callable[[], Methods],
) -> Case:
    """Compare two complete private traces before admitting the pilot case."""
    actual = run_history(source, position, variant, fresh())
    check = run_history(masked(source), position, variant, fresh())
    if actual.commitment != check.commitment:
        raise ValueError("Annotation replay mismatch")
    return actual
