"""Build the canonical email envelope from separately finalized bytes."""

import base64
import hashlib
import json

from galadril_plugin_sdk.resources import ResourceLinks
from galadril_plugins.utils.models import Attachment, MailMessage
from galadril_plugins.utils.pipelines.proposals import (
    AttachmentDescriptor,
    AttachmentProjection,
    MessageProjection,
)


def message_projection(key: str, message: MailMessage) -> MessageProjection:
    """Preserve the exact source header without synthesizing dates."""
    return MessageProjection(
        occurrence_id=key,
        message_id=message.message_id,
        subject=message.subject,
        source_date=message.date,
    )


def attachment_bytes(item: Attachment) -> tuple[bytes, AttachmentDescriptor]:
    """Bind one content digest to the actual bytes sent to Gateway."""
    content = base64.b64decode(item.content, validate=True)
    return content, AttachmentDescriptor(
        name=item.name,
        mime=item.content_type,
        sha256=hashlib.sha256(content).hexdigest(),
    )


def envelope(
    identifier: str, key: str, message: MailMessage, links: ResourceLinks
) -> bytes:
    """Keep Vision's proposals separate from the storage and message payloads."""
    descriptors = AttachmentProjection(
        occurrence_id=key,
        items=[
            AttachmentDescriptor(
                name=item.name, mime=resource.media_type, sha256=resource.sha256
            )
            for item, resource in zip(
                message.attachments, links.secondary, strict=True
            )
        ],
    )
    attachments = [
        {
            "name": item.name,
            "content_type": item.mime,
            "source_name": resource.name,
            "source_key": resource.key,
            "source_sha256": item.sha256,
        }
        for item, resource in zip(
            descriptors.items, links.secondary, strict=True
        )
    ]
    payload = {
        "resource_links": links.model_dump(mode="json"),
        "content": message.body,
        "metadata": {
            "source_kind": "email",
            "message_projection_v1": message_projection(
                key, message
            ).model_dump(mode="json"),
            "attachment_projection_v1": descriptors.model_dump(mode="json"),
            "evidence_v1": {
                "originator": message.sender,
                "participants": list(message.recipients),
                "title": message.subject,
                "correlation_id": message.thread_id,
                "occurred_at": message.date,
            },
            "condition_fields_v1": {
                "sender": [message.sender],
                "recipient": list(message.recipients),
                "subject": [message.subject],
                "account": [identifier],
            },
            "historical": message.historical,
            "reference": message.thread_reference or message.reference,
            "message_reference": message.reference,
            "thread_number": message.thread_number,
            "account_id": identifier,
            "email_id": key,
            "resource_reference": {
                "version": 1,
                "collection_id": identifier,
                "resource_id": key,
            },
            "message_id": message.message_id,
            "thread_id": message.thread_id,
            "sender": message.sender,
            "recipients": message.recipients,
            "subject": message.subject,
            "date": message.date,
            "references": message.references,
            "in_reply_to": message.in_reply_to,
            "attachments": attachments,
        },
    }
    return json.dumps(payload, ensure_ascii=False).encode()
