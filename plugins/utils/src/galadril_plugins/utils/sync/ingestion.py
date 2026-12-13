"""Idempotent local progression of authorized attachment and message uploads."""

import asyncio
import hashlib
from dataclasses import dataclass

from galadril_plugin_runtime.ingestion import IngestionClient
from galadril_plugin_sdk.resources import ResourceLinks, SecondaryResource
from galadril_plugins.utils.models import (
    Attachment,
    MailIngestionSource,
    Principal,
)
from galadril_plugins.utils.store import MailError, MailStore
from galadril_plugins.utils.sync.checkpoints import AttachmentCheckpoint
from galadril_plugins.utils.sync.envelope import attachment_bytes, envelope


@dataclass(frozen=True, slots=True, repr=False)
class MailIngestion:
    """One bounded batch on a tenant-bound, credential-refreshing client."""

    store: MailStore
    actor: Principal
    account: str
    destination: str
    client: IngestionClient

    async def _secondary(
        self, key: str, index: int, item: Attachment
    ) -> SecondaryResource:
        checkpoint = AttachmentCheckpoint(
            self.store, self.actor, self.account, key, index, self.destination
        )
        name = f"email-{self.account}-{key}-attachment-{index}"
        content, descriptor = await asyncio.to_thread(attachment_bytes, item)
        previous = await asyncio.to_thread(checkpoint.load)
        if previous is not None:
            if (
                previous.name != name
                or previous.sha256 != descriptor.sha256
                or previous.media_type != descriptor.mime
            ):
                raise MailError("Attachment receipt mismatch")
            return previous

        uploaded = await self.client.upload(
            content, name=name, content_type=descriptor.mime
        )
        resource = SecondaryResource(
            name=name,
            key=uploaded.key,
            sha256=descriptor.sha256,
            media_type=descriptor.mime,
        )
        await asyncio.to_thread(checkpoint.save, resource)
        return resource

    async def deliver(self, *, include_history: bool) -> None:
        """Advance the occurrence only after all linked objects have receipts."""
        keys = await asyncio.to_thread(
            self.store.pending_occurrences,
            self.actor,
            self.account,
            include_history=include_history,
        )
        for key in keys:
            message = await asyncio.to_thread(
                self.store.message, self.actor, self.account, key, "use"
            )
            resources = [
                await self._secondary(key, index, item)
                for index, item in enumerate(message.attachments)
            ]
            links = ResourceLinks(
                primary_name=f"email-{self.account}-{key}.json",
                secondary=tuple(resources),
            )
            serialized = await asyncio.to_thread(
                envelope, self.account, key, message, links
            )
            receipt = await self.client.upload(
                serialized,
                name=links.primary_name,
                content_type="application/json",
            )
            await asyncio.to_thread(
                self.store.mark_ingested,
                self.actor,
                self.account,
                key,
                finalized_source=MailIngestionSource(
                    tenant_id=self.actor.tenant,
                    account_id=self.account,
                    occurrence_id=key,
                    key=receipt.key,
                    sha256=hashlib.sha256(serialized).hexdigest(),
                ),
            )
