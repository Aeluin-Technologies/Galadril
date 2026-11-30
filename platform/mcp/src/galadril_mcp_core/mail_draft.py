"""Email draft inputs shared by trusted host and plugin adapters."""

import re

from pydantic import BaseModel, ConfigDict, Field, field_validator


class MailDraftContract(BaseModel):
    """Keep wire inputs immutable and redact their values in validation errors."""

    model_config = ConfigDict(
        extra="forbid", frozen=True, hide_input_in_errors=True
    )


def validate_address(value: str) -> str:
    """Accept a mailbox address suitable for an envelope recipient.

    Raises:
        ValueError: If the address fails the supported mailbox syntax.
    """
    if not re.fullmatch(
        r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?",
        value,
    ):
        raise ValueError("Invalid email address")

    return value


class Attachment(MailDraftContract):
    """An attachment payload accepted by the mail adapter."""

    name: str = Field(max_length=255)
    content_type: str = Field(max_length=128)
    content: str = Field(max_length=16 * 1024 * 1024)


class ReplySource(MailDraftContract):
    """Identifiers for a reply source subject to Gateway authorization."""

    account: str = Field(pattern=r"^[a-f0-9]{32}$")
    message: str = Field(pattern=r"^[a-f0-9]{32}$")


class DraftInput(MailDraftContract):
    """Validate draft content before it reaches mail storage or delivery."""

    reply_source: ReplySource | None = None
    track_opens: bool = False
    reference: str = Field(default="", pattern=r"^(?:GDR-[A-F0-9]{32})?$")
    thread_reference: str = Field(default="", max_length=1050)
    thread_number: int = Field(default=0, ge=0)
    thread_id: str = Field(default="", max_length=998)
    to: tuple[str, ...] = Field(min_length=1, max_length=20)
    cc: tuple[str, ...] = Field(default=(), max_length=20)
    bcc: tuple[str, ...] = Field(default=(), max_length=20)
    subject: str = Field(min_length=1, max_length=998)
    body: str = Field(min_length=1, max_length=262144)
    reply_to_message_id: str = Field(default="", max_length=998)
    references: str = Field(default="", max_length=8192)
    attachments: tuple[Attachment, ...] = Field(default=(), max_length=16)

    @field_validator("to", "cc", "bcc")
    @classmethod
    def recipients_valid(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        """Apply the same envelope syntax to visible and blind recipients."""
        return tuple(validate_address(item) for item in value)

    @field_validator(
        "subject",
        "reply_to_message_id",
        "references",
        "thread_reference",
        "thread_id",
    )
    @classmethod
    def safe_header(cls, value: str) -> str:
        """Keep decoded text inside the one header field it belongs to."""
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("Invalid header")

        return value
