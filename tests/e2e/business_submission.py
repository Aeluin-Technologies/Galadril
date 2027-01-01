"""Validate outputs from an authenticated generation, never a hand-written answer file."""

import json
import re
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Annotated, Literal, Self

from business_references import MandateItem, resolve
from evidence_budget import EvidenceBudget
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

type Key = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
type Label = Annotated[str, Field(min_length=1, max_length=512)]


def trial_numbers(selection: str | None) -> tuple[int, ...]:
    """Run isolated jobs on time-limited executors without changing the judge."""
    if selection is None:
        return (1, 2, 3)
    if selection not in {"1", "2", "3"}:
        raise ValueError("Invalid trial identifier")
    return (int(selection),)


class Contract(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        hide_input_in_errors=True,
        str_strip_whitespace=False,
    )


class Event(Contract):
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    statement: Label
    sources: list[Key] = Field(min_length=1, max_length=12)


def _justified(value: str) -> bool:
    return bool(value.strip()) and not re.search(
        r"(?i)(?:[a-f0-9]{64}|(?<!\w)[MD]\d{2,3}(?!\w))", value
    )


class Assessment(Event):
    """Keep author-assigned evidentiary force distinct from the event type."""

    kind: Literal[
        "filing", "hearing", "decision", "notification", "appeal", "other"
    ]
    status: Literal[
        "alleged", "contested", "documented", "corroborated", "inferred"
    ]
    rationale: Label
    channel: str = Field(max_length=100)
    receipt_on: str = Field(pattern=r"^(?:\d{4}-\d{2}-\d{2})?$")

    @model_validator(mode="after")
    def review(self) -> Self:
        """A sender's timestamp cannot silently become proof of delivery."""
        if (
            not _justified(self.rationale)
            or (self.status == "corroborated" and len(set(self.sources)) < 2)
            or (self.channel and not self.channel.strip())
            or (
                self.receipt_on
                and date.fromisoformat(self.receipt_on)
                < date.fromisoformat(self.date)
            )
        ):
            raise ValueError("Invalid assessment or receipt")
        return self


class _Submission[Occurrence: Event](Contract):
    """Bind the frozen retrieval order to the live sourced events."""

    ranking: list[Key] = Field(min_length=1, max_length=50)
    events: list[Occurrence] = Field(min_length=1, max_length=64)


class Submission(_Submission[Event]):
    """Basic retrieval contract independent of litigation-specific assessments."""


class Ground(Contract):
    """Separate issue, force, applicability, effect and the author's choice."""

    topic: Literal[
        "venue", "admissibility", "power", "procedure", "merits", "relief"
    ]
    status: Literal["serious", "weak", "alternative", "irrelevant"]
    point: str = Field(
        pattern=r"^(?:(?:admissibility|external|internal|ancillary):[1-9][0-9]?)?$"
    )
    disposition: Literal["retain", "dismiss", "defer"]
    conditions: Label
    operance: Label
    incidence: Label
    gap: str = Field(max_length=512)
    argument: Label
    objection: Label
    sources: list[Key] = Field(min_length=1, max_length=12)
    against: list[Key] = Field(max_length=12)

    @model_validator(mode="after")
    def review(self) -> Self:
        """No withdrawn argument or contrary material becomes support by default."""
        section = self.point.partition(":")[0]
        if (
            bool(self.point) != (self.disposition == "retain")
            or (
                section == "admissibility"
                and self.topic not in ("venue", "admissibility")
            )
            or (section == "ancillary" and self.topic != "relief")
            or not set(self.against) <= set(self.sources)
            or len(self.against) != len(set(self.against))
            or not all(
                _justified(x)
                for x in (
                    self.conditions,
                    self.operance,
                    self.incidence,
                    self.argument,
                    self.objection,
                )
            )
        ):
            raise ValueError("Invalid assessment of argument")
        return self


class Placement(Contract):
    """An offset into an authenticated proposal, before trusted typesetting."""

    section: Literal["admissibility", "external", "internal", "ancillary"]
    paragraph: int = Field(ge=1, le=12)
    authority: str = Field(pattern=r"^(LEGIARTI|CETATEXT|JURITEXT)[0-9]{12}$")
    offset: int = Field(ge=0, lt=18000)


def bind_placements(
    grounds: list[Ground], placements: object, eligible: set[str]
) -> dict[str, tuple[str, ...]]:
    """Bind printed authorities to unique retained propositions, never by common files."""
    indexed: dict[str, list[str]] = {}
    for use in TypeAdapter(list[Placement]).validate_python(placements):
        if use.authority not in eligible:
            raise ValueError("Authority is outside the verified directory")
        key = f"{use.section}:{use.paragraph}"
        indexed.setdefault(key, []).append(use.authority)
    retained = [g.point for g in grounds if g.point]
    if (
        not indexed
        or set(indexed) != set(retained)
        or len(indexed) != len(retained)
    ):
        raise ValueError("Unbound or ambiguous proposition")
    return {key: tuple(dict.fromkeys(notes)) for key, notes in indexed.items()}


class Exhibit(Contract):
    digest: Key
    title: Label


class Owner(Contract):
    """Owner-entered identifying fields excluded from the generation contract."""

    claimant: Label
    respondent: Label
    court: Label
    court_address: Label
    seat: Label | None = None
    claimant_representative: Label | None = None
    respondent_representative: Label | None = None

    def fields(self) -> dict[str, str]:
        """Keep host identity separate even when called on a completed draft."""
        return {
            "claimant": self.claimant,
            "respondent": self.respondent,
            "court": self.court,
            "court_address": self.court_address,
            **{
                name: value
                for name, value in (
                    ("seat", self.seat),
                    ("claimant_representative", self.claimant_representative),
                    (
                        "respondent_representative",
                        self.respondent_representative,
                    ),
                )
                if value is not None
            },
        }


class Draft(_Submission[Assessment], Owner):
    """Only proposed data. Authorization, identities and links belong to Gateway."""

    title: Label
    narrative: str = Field(min_length=1, max_length=8192)
    contested: Label
    decision_date: date
    grounds: list[Ground] = Field(min_length=1, max_length=12)
    exhibits: list[Exhibit] = Field(min_length=1, max_length=24)
    review_note: str | None = Field(default=None, max_length=18000, repr=False)
    discussion: str = Field(min_length=100, max_length=18000)
    relief: str = Field(min_length=1, max_length=1500)

    def confidential_review(self) -> dict[str, object]:
        """Retain every assessment, including dismissed points, outside the court packet."""
        return {
            "audience": "owner_only",
            "assessments": [
                item.model_dump(mode="json") for item in self.events
            ],
            "risks": [item.model_dump(mode="json") for item in self.grounds],
            "review_note": self.review_note,
        }


def model_output(
    text: str,
    mail: tuple[str, ...] = (),
    documents: tuple[str, ...] = (),
    *,
    additional: tuple[str, ...] = (),
    owner: Owner | None = None,
    titles: dict[str, str] | None = None,
    labels: dict[str, str] | None = None,
    mandate: tuple[MandateItem, ...] | None = None,
) -> Draft:
    """Parse only the assistant's final answer and report no model content on failure."""
    payload = text.strip()
    if payload.startswith("```json\n") and payload.endswith("\n```"):
        payload = payload[8:-4]
    try:
        value = TypeAdapter(object).validate_json(payload)
        return Draft.model_validate_json(
            json.dumps(
                resolve(
                    value,
                    mail,
                    documents,
                    additional=additional,
                    owner=owner.fields() if owner else None,
                    titles=titles,
                    labels=labels,
                    mandate=mandate,
                )
            )
        )
    except ValueError:
        raise ValueError("Invalid generated submission") from None


def close_trial(
    budget: EvidenceBudget,
    answer: Submission | Draft,
    *,
    documents: tuple[str, ...] = (),
    additional: tuple[str, ...] = (),
) -> tuple[str, ...]:
    """Seal after checking membership of all sources and chronological ordering."""
    budget.require_admitted(additional)
    selected = set(answer.ranking) | set(additional)
    if (
        selected.intersection(documents)
        or len(set(documents)) != len(documents)
        or len(documents) > 120
    ):
        raise ValueError("Invalid source selection")
    selected.update(documents)
    if any(
        len(set(item.sources)) != len(item.sources)
        for item in [
            *answer.events,
            *(answer.grounds if isinstance(answer, Draft) else []),
        ]
    ):
        raise ValueError("Repeated source")
    days = [date.fromisoformat(event.date) for event in answer.events]
    if days != sorted(days) or any(
        not selected.issuperset(event.sources) for event in answer.events
    ):
        raise ValueError("Invalid timeline or provenance")
    if isinstance(answer, Draft):
        if any(
            not selected.issuperset(ground.sources) for ground in answer.grounds
        ):
            raise ValueError("Unsupported ground")
        if len({item.digest for item in answer.exhibits}) != len(
            answer.exhibits
        ):
            raise ValueError("Duplicate exhibit")
    return budget.select(answer.ranking)


def write_artifact(path: Path, payload: object) -> None:
    with path.open("x", encoding="utf-8") as file:
        json.dump(payload, file, ensure_ascii=False, indent=2)
        file.write("\n")


@contextmanager
def preserve_citation_checks(
    output: Path, review: Mapping[str, object]
) -> Generator[None]:
    """Keep the private citation trace on a failed write without creating a completion receipt."""
    try:
        yield
    except Exception as failure:
        checks = {
            key: review[key]
            for key in (
                "authority_follow_up",
                "drafting_consultations",
                "available_to_writer",
                "used_in_discussion",
            )
            if key in review
        }
        try:
            write_artifact(
                output / "incomplete-citations.json",
                {"complete": False, "stage": "persistence", **checks},
            )
        except (OSError, ValueError, TypeError):
            failure.add_note("Incomplete citation checks could not be saved")
        raise
