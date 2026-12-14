"""Validate outputs from an authenticated generation, never a hand-written answer file."""

import json
from datetime import date
from pathlib import Path
from typing import Annotated

from business_references import resolve
from evidence_budget import EvidenceBudget
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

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


class Submission(Contract):
    """Bind the frozen retrieval order to the live sourced events."""

    ranking: list[Key] = Field(min_length=1, max_length=50)
    events: list[Event] = Field(min_length=1, max_length=64)


class Ground(Contract):
    status: Annotated[
        str, Field(pattern=r"^(serious|weak|alternative|irrelevant)$")
    ]
    argument: Label
    objection: Label
    sources: list[Key] = Field(min_length=1, max_length=12)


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


class Draft(Submission, Owner):
    """Only proposed data. Authorization, identities and links belong to Gateway."""

    title: Label
    contested: Label
    decision_date: date
    grounds: list[Ground] = Field(min_length=1, max_length=12)
    exhibits: list[Exhibit] = Field(min_length=1, max_length=24)
    review_note: str | None = Field(default=None, max_length=18000, repr=False)
    discussion: str = Field(min_length=100, max_length=18000)
    relief: str = Field(min_length=1, max_length=1500)


def model_output(
    text: str,
    mail: tuple[str, ...] = (),
    documents: tuple[str, ...] = (),
    *,
    additional: tuple[str, ...] = (),
    owner: Owner | None = None,
    titles: dict[str, str] | None = None,
    labels: dict[str, str] | None = None,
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
                )
            )
        )
    except ValueError:
        raise ValueError("Invalid generated submission") from None


def close_trial(
    budget: EvidenceBudget,
    answer: Submission,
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
