"""Stable communication identities and relationship projections for GOL."""

from collections.abc import Iterator
from dataclasses import dataclass
from uuid import UUID, uuid5

from galadril_plugin_sdk.instances import InstanceBody, InstanceProposal
from galadril_plugins.utils.models import MailMessage, validate_address
from galadril_plugins.utils.pipelines.proposals import (
    attachment_candidate,
    message_candidate,
)
from galadril_plugins.utils.sync.envelope import (
    attachment_bytes,
    message_projection,
)


@dataclass(frozen=True, slots=True, repr=False)
class Occurrence:
    """One IMAP occurrence. A repeated Message-ID need not be the same delivery."""

    account: UUID
    key: UUID
    folder: str
    validity: int
    uid: int


@dataclass(frozen=True, slots=True, repr=False)
class Publication:
    """A stable target selected by the connector, independent of input headers."""

    identifier: UUID
    proposal: InstanceProposal


def _correspondents(
    source: Occurrence, message: MailMessage
) -> Iterator[Publication]:
    contacts: dict[str, set[str]] = {}
    split = len(message.recipients) - message.copy_count
    for address, role in (
        (message.sender, "sender"),
        *((recipient, "recipient") for recipient in message.recipients[:split]),
        *((recipient, "copy") for recipient in message.recipients[split:]),
    ):
        try:
            local, domain = validate_address(address).split("@")
        except ValueError:
            continue
        contacts.setdefault(local + "@" + domain.lower(), set()).add(role)

    for address, roles in contacts.items():
        key = uuid5(source.account, "correspondent/" + address)
        yield Publication(
            key,
            InstanceProposal(
                symbol="Correspondent",
                body=InstanceBody(
                    fields={
                        "correspondent_id": key.hex,
                        "address": address,
                        "name": None,
                    }
                ),
            ),
        )
        for role in sorted(roles):
            yield Publication(
                uuid5(source.key, f"participant/{key}/{role}"),
                InstanceProposal(
                    symbol="MessageParticipant",
                    body=InstanceBody(
                        roles={
                            "message": (str(source.key),),
                            "correspondent": (str(key),),
                        },
                        fields={"participation": role},
                    ),
                ),
            )


def records(
    source: Occurrence, message: MailMessage
) -> tuple[Publication, ...]:
    """Build the dependency order without copying message or attachment bodies."""
    projection = message_projection(source.key.hex, message)
    thread = uuid5(
        source.account,
        "conversation/" + (message.thread_id or message.message_id),
    )
    result = [
        Publication(source.key, message_candidate(projection)),
        Publication(
            uuid5(source.key, "occurrence"),
            InstanceProposal(
                symbol="MessageOccurrence",
                body=InstanceBody(
                    fields={
                        "occurrence_id": source.key.hex,
                        "account": str(source.account),
                        "message": str(source.key),
                        "mailbox": source.folder,
                        "uid_validity": str(source.validity),
                        "uid": str(source.uid),
                    }
                ),
            ),
        ),
        Publication(
            thread,
            InstanceProposal(
                symbol="Conversation",
                body=InstanceBody(fields={"reference": thread.hex}),
            ),
        ),
        Publication(
            uuid5(source.key, "thread"),
            InstanceProposal(
                symbol="ConversationMessage",
                body=InstanceBody(
                    roles={
                        "conversation": (str(thread),),
                        "message": (str(source.key),),
                    }
                ),
            ),
        ),
    ]
    for index, item in enumerate(message.attachments):
        _, descriptor = attachment_bytes(item)
        result.append(
            Publication(
                uuid5(source.key, f"attachment/{index}"),
                attachment_candidate(source.key.hex, index, descriptor),
            )
        )
    result.extend(_correspondents(source, message))
    return tuple(result)
