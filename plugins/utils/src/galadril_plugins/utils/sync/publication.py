"""Publish deterministic records from a managed connector under live GOL authority."""

import asyncio
from uuid import UUID, uuid5

import httpx
from galadril_plugin_runtime.instances import GatewayInstances
from galadril_plugin_sdk.instances import (
    DefinitionPin,
    InstanceCommit,
    InstanceSearch,
)
from galadril_plugins.utils.accounts.deployment import MailboxDeployment
from galadril_plugins.utils.accounts.projection import ConnectorStore
from galadril_plugins.utils.errors import MailError
from galadril_plugins.utils.models import ConnectionInput
from galadril_plugins.utils.persistence.rows import column, query_rows
from galadril_plugins.utils.sync.records import Occurrence, Publication, records


def _pending(
    store: ConnectorStore, deployment: MailboxDeployment
) -> tuple[Occurrence, ...]:
    actor, account = deployment.actor, deployment.identifier
    with store.account_database(actor, account, "use") as db:
        return tuple(
            Occurrence(
                UUID(hex=account),
                UUID(hex=column(row, "id", str)),
                column(row, "folder", str),
                column(row, "validity", int),
                column(row, "uid", int),
            )
            for row in query_rows(
                db,
                """SELECT id,folder,validity,uid FROM messages
                   WHERE tenant=? AND account=? AND published=0
                   ORDER BY sequence LIMIT 25""",
                (actor.tenant, account),
            )
        )


def _plan(
    store: ConnectorStore, deployment: MailboxDeployment, occurrence: Occurrence
) -> tuple[Publication, ...]:
    message = store.message(
        deployment.actor, deployment.identifier, occurrence.key.hex, "use"
    )
    return records(occurrence, message)


def _published(
    store: ConnectorStore, deployment: MailboxDeployment, occurrence: Occurrence
) -> None:
    actor, account = deployment.actor, deployment.identifier
    with store.account_database(actor, account, "use") as db:
        db.execute(
            "UPDATE messages SET published=1 WHERE tenant=? AND account=? AND id=?",
            (actor.tenant, account, occurrence.key.hex),
        )


async def _reuse(
    client: GatewayInstances, item: Publication, pin: DefinitionPin
) -> bool:
    """Reuse authorized current identities without repeating an older create."""
    fields = item.proposal.body.fields
    match pin.symbol:
        case "Conversation":
            key = "reference"
        case "Correspondent":
            key = "correspondent_id"
        case _:
            return False

    matches = await client.search(
        InstanceSearch(symbol=pin.symbol, instance_id=str(item.identifier))
    )
    if not matches:
        return False

    (current,) = matches
    if (
        current.state != "active"
        or current.definition != pin
        or current.instance_id != str(item.identifier)
        or current.body.fields.get(key) != fields[key]
        or (
            pin.symbol == "Correspondent"
            and current.body.fields.get("address") != fields["address"]
        )
    ):
        raise MailError("Conflicting communication identity")
    return True


async def publish_pending(
    store: ConnectorStore,
    deployment: MailboxDeployment,
    http: httpx.AsyncClient,
    config: ConnectionInput,
) -> None:
    """Submit authorized, create-only commands and checkpoint complete occurrences.

    Every object requires a preexisting data grant. If any call fails, the
    next pass reuses authorized shared identities on the current pin and
    retries outstanding creates with their original IDs.

    Raises:
        MailError: The deployment or live account no longer allows publication.
        InstanceRejected: Gateway rejected the request or transport failed.
    """
    if not deployment.publish_messages or not config.enabled:
        raise MailError("Mailbox publication disabled")
    client = deployment.gateway(http)
    account = await client.get(deployment.account_id)
    mailbox = deployment.decode(account)
    if mailbox.config != config:
        raise MailError("Mailbox configuration changed")
    await asyncio.to_thread(
        store.project, deployment, mailbox, account.revision
    )
    for occurrence in await asyncio.to_thread(_pending, store, deployment):
        for item in await asyncio.to_thread(
            _plan, store, deployment, occurrence
        ):
            description = await client.describe(item.proposal.symbol)
            pin = description.definition
            if (
                pin.generation != account.definition.generation
                or pin.source_revision != account.definition.source_revision
                or pin.module_version != account.definition.module_version
                or await client.get(deployment.account_id) != account
            ):
                raise MailError("Mailbox authorization changed")
            if await _reuse(client, item, pin):
                continue
            await client.commit(
                InstanceCommit(
                    instance_id=str(item.identifier),
                    request_id=str(uuid5(item.identifier, "create")),
                    expected_revision=0,
                    body=item.proposal.body,
                    definition=pin,
                )
            )
        await asyncio.to_thread(_published, store, deployment, occurrence)
