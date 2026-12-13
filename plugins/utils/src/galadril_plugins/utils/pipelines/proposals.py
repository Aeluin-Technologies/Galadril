"""Generate bounded GOL candidates without storage access or write authority."""

import hashlib
import json
from uuid import UUID

from galadril_plugin_sdk.instances import InstanceBody, InstanceProposal
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    TypeAdapter,
    field_validator,
)

_OBJECT = TypeAdapter(dict[str, JsonValue])


class _Projection(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, hide_input_in_errors=True
    )


class _Occurrence(_Projection):
    occurrence_id: str = Field(pattern=r"^[a-f0-9]{32}$")

    @field_validator("occurrence_id")
    @classmethod
    def non_nil(cls, value: str) -> str:
        if UUID(hex=value).int == 0:
            raise ValueError("Missing occurrence identity")
        return value


class MessageProjection(_Occurrence):
    """The message worker receives neither correspondents nor body text."""

    message_id: str = Field(min_length=1, max_length=998)
    subject: str = Field(max_length=998)
    source_date: str = Field(max_length=128)


class AttachmentDescriptor(_Projection):
    """Describe the exact bytes without exposing the storage locator."""

    name: str = Field(min_length=1, max_length=255)
    mime: str = Field(
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9.+-]*/[A-Za-z0-9][A-Za-z0-9.+-]*$",
    )
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class AttachmentProjection(_Occurrence):
    """MIME order distinguishes two physically identical attachments."""

    items: list[AttachmentDescriptor] = Field(max_length=32)


class _Selection(_Projection):
    index: int = Field(ge=0, le=31)


def attachment_id(occurrence_id: str, index: int) -> str:
    """Identify a MIME part independently of retries and upload nonces."""
    encoded = json.dumps([occurrence_id, index], separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _wire(proposal: InstanceProposal) -> dict[str, JsonValue]:
    return _OBJECT.validate_python(
        proposal.model_dump(mode="json", exclude_unset=True)
    )


def message_candidate(source: MessageProjection) -> InstanceProposal:
    """Map the observed header without assigning authority to its date."""
    return InstanceProposal(
        symbol="Message",
        body=InstanceBody(
            fields={
                "occurrence_id": source.occurrence_id,
                "id": source.message_id,
                "subject": source.subject,
                "source_date": source.source_date,
                "date": None,
            }
        ),
    )


def attachment_candidate(
    occurrence_id: str, index: int, item: AttachmentDescriptor
) -> InstanceProposal:
    """Carry the descriptor of one exact MIME part, with no storage key."""
    return InstanceProposal(
        symbol="Attachment",
        body=InstanceBody(
            fields={
                "attachment_id": attachment_id(occurrence_id, index),
                "message": str(UUID(hex=occurrence_id)),
                "name": item.name,
                "mime": item.mime,
                "sha256": item.sha256,
            }
        ),
    )


async def propose_message(
    data: JsonValue, parameters: dict[str, JsonValue]
) -> dict[str, JsonValue]:
    """Preserve the header as observed. The server owns the accepted revision.

    Raises:
        ValueError: The projection or parameter set is invalid.
    """
    if parameters:
        raise ValueError("Unexpected message parameters")
    source = MessageProjection.model_validate(data)
    return _wire(message_candidate(source))


async def propose_attachment(
    data: JsonValue, parameters: dict[str, JsonValue]
) -> dict[str, JsonValue]:
    """Propose one attachment at the ordinal pinned by the publication.

    Raises:
        ValueError: The projection, parameters or selected ordinal are invalid.
    """
    source = AttachmentProjection.model_validate(data)
    index = _Selection.model_validate(parameters).index
    if index >= len(source.items):
        raise ValueError("Missing attachment")
    return _wire(
        attachment_candidate(source.occurrence_id, index, source.items[index])
    )
