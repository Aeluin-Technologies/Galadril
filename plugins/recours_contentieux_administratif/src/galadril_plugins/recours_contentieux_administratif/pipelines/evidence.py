"""Project a bounded page and optional suggestions through Vision's proposal API."""

from __future__ import annotations

import hashlib
import json

from galadril_plugin_sdk.instances import (
    Assertion,
    DocumentId,
    InstanceBody,
    InstanceProposal,
)
from galadril_plugins.recours_contentieux_administratif.litigation.evidence import (
    Kind,
    Page,
    Reading,
    Stance,
    compare,
)
from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter

_OUTPUT = TypeAdapter(dict[str, JsonValue])


class _Input(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, hide_input_in_errors=True
    )


class _Source(_Input):
    document: DocumentId = Field(repr=False)
    page: int = Field(ge=1, le=2**32 - 1)
    text: str = Field(min_length=1, max_length=65536, repr=False)
    source_digest: str = Field(pattern=r"^[a-f0-9]{64}$", repr=False)

    def verified(self) -> Page:
        return Page(self.text, self.source_digest)


class _Annotation(_Input):
    kind: Kind
    passage: str = Field(min_length=1, max_length=2048, repr=False)
    start_offset: int = Field(ge=0, lt=65536)
    topic: str | None = Field(
        default=None, min_length=1, max_length=128, repr=False
    )
    stance: Stance | None = None

    def reading(self) -> Reading:
        return Reading(
            self.kind, self.passage, self.start_offset, self.topic, self.stance
        )


class _ReviewRequest(_Input):
    source: _Source
    annotations: list[_Annotation] = Field(default_factory=list, max_length=64)


class _ProposalRequest(_Input):
    source: _Source
    candidate: _Annotation


_REVIEW = TypeAdapter(_ReviewRequest | _ProposalRequest)


def _candidate(reading: Reading) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "kind": reading.kind,
        "passage": reading.passage,
        "start_offset": reading.start_offset,
    }
    if reading.topic is not None:
        result.update(topic=reading.topic, stance=reading.stance)
    return result


async def review_evidence(
    data: JsonValue, parameters: dict[str, JsonValue]
) -> dict[str, JsonValue]:
    """Return exact passages and review indices without making a write proposal."""
    if parameters:
        raise ValueError("Review takes no parameters")
    request = _REVIEW.validate_python(data)
    annotations = (
        (request.candidate.reading(),)
        if isinstance(request, _ProposalRequest)
        else tuple(item.reading() for item in request.annotations)
    )
    readings = request.source.verified().readings(annotations)
    review = compare(readings)
    return {
        "candidates": [_candidate(reading) for reading in readings],
        "chronology": list(review.chronology),
        "undated": list(review.undated),
        "conflicts": [
            {
                "topic": item.topic,
                "support": list(item.support),
                "dispute": list(item.dispute),
            }
            for item in review.conflicts
        ],
        "missing": list(review.missing),
    }


def _fields(source: _Source, reading: Reading) -> dict[str, JsonValue]:
    fields = _candidate(reading)
    fields.update(
        page=str(source.page),
        start_offset=str(reading.start_offset),
        end_offset=str(reading.end_offset),
        source_digest=source.source_digest,
    )
    if (observed := reading.observed_date()) is not None:
        fields["observed_date"] = observed.isoformat()
    identity = json.dumps(
        ["law.evidence.v1", source.document, fields],
        sort_keys=True,
        separators=(",", ":"),
    )
    fields["fingerprint"] = hashlib.sha256(identity.encode()).hexdigest()
    return fields


async def propose_evidence(
    data: JsonValue, parameters: dict[str, JsonValue]
) -> dict[str, JsonValue]:
    """Propose one source-backed candidate without selecting write authority."""
    if parameters:
        raise ValueError("Evidence takes no parameters")
    request = _ProposalRequest.model_validate(data)
    source = request.source
    reading = request.candidate.reading()
    reading.verify(source.verified().text)
    proposal = InstanceProposal(
        symbol="EvidenceCandidate",
        body=InstanceBody(
            fields=_fields(source, reading),
            documents=(source.document,),
            assertions=(Assertion(field="passage", document=source.document),),
        ),
    )
    return _OUTPUT.validate_json(proposal.model_dump_json())
