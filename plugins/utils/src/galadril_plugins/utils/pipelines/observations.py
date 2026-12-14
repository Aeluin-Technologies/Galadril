"""Pure observations derived from an admitted email envelope."""

from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Literal

from galadril_plugins.utils.models import Contract, validate_address
from pydantic import ConfigDict, Field, JsonValue, TypeAdapter, field_validator
from structlog.stdlib import get_logger

_OBJECT = TypeAdapter(dict[str, JsonValue])


class EmailMetadata(Contract):
    model_config = ConfigDict(extra="ignore", frozen=True)
    source_kind: Literal["email"]
    account_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    email_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    message_id: str = Field(min_length=1, max_length=998)
    thread_id: str = Field(default="", max_length=998)
    sender: str = Field(max_length=320)
    recipients: tuple[str, ...] = Field(max_length=100)
    subject: str = Field(default="", max_length=998)
    date: str = Field(default="", max_length=128)

    _sender = field_validator("sender")(validate_address)

    @field_validator("recipients")
    @classmethod
    def addresses(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(validate_address(address) for address in value)


def participant_observations(
    metadata: EmailMetadata,
) -> dict[str, dict[str, JsonValue]]:
    """Deduplicate participants by address and retain their observed roles."""
    participants: dict[str, list[JsonValue]] = {
        metadata.sender.casefold(): ["sender"]
    }
    for recipient in metadata.recipients:
        roles = participants.setdefault(recipient.casefold(), [])
        if "recipient" not in roles:
            roles.append("recipient")

    observations: dict[str, dict[str, JsonValue]] = {
        address: {
            "label": address,
            "entity_type": "email_party",
            "gol_symbol_key": "communication.people::Person",
            "gol_value": {"name": address},
            "state_type": "email_participant",
            "email": address,
            "roles": roles,
            "message_id": metadata.message_id,
            "thread_id": metadata.thread_id,
            "subject": metadata.subject,
            "account_id": metadata.account_id,
            "email_id": metadata.email_id,
        }
        for address, roles in participants.items()
    }
    return observations


def message_instant(header: str) -> datetime | None:
    """Return the original message time in UTC only with a known offset."""
    try:
        timestamp = parsedate_to_datetime(header)
        return (
            timestamp.astimezone(UTC) if timestamp.tzinfo is not None else None
        )
    except (ValueError, TypeError, OverflowError):
        get_logger(__name__).warning("email.pipeline.invalid_date")
        return None


def message_observation(metadata: EmailMetadata) -> dict[str, JsonValue]:
    """Project chronology without replacing the source time on invalid dates."""
    projection: dict[str, JsonValue] = {}
    date: str | None = None
    utc_time = message_instant(metadata.date)
    if utc_time is not None:
        projection["timestamp"] = utc_time.isoformat()
        # The registered GOL Instant requires nine fractional digits.
        date = (
            utc_time.isoformat(timespec="microseconds").removesuffix("+00:00")
            + "000Z"
        )
    projection["event_type"] = "Observation"
    projection["gol_symbol_key"] = "communication.mail::Message"
    projection["gol_value"] = {
        "subject": metadata.subject,
        "id": metadata.message_id,
        "date": date,
    }
    return projection


async def propose_mail_observation(
    data: JsonValue, parameters: dict[str, JsonValue]
) -> dict[str, JsonValue]:
    """Derive message and participant facts from the admitted email envelope."""
    if parameters:
        raise ValueError("Mail observations take no parameters")
    raw = _OBJECT.validate_python(data, strict=True)
    metadata = EmailMetadata.model_validate(raw.get("metadata"))
    participants: list[JsonValue] = list(
        participant_observations(metadata).values()
    )
    return {
        "message": message_observation(metadata),
        "participants": participants,
    }
