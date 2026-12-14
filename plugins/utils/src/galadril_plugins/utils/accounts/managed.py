"""Compose GOL authority and credential use at the worker boundary."""

import asyncio
from dataclasses import dataclass
from typing import Self
from uuid import UUID

import httpx
from galadril_plugin_runtime.credentials import CredentialClient
from galadril_plugin_runtime.instances import InstanceRejected
from galadril_plugins.utils.accounts.deployment import MailboxDeployment
from galadril_plugins.utils.accounts.projection import ConnectorStore
from galadril_plugins.utils.connectors.login import VaultLogin
from galadril_plugins.utils.errors import MailError
from galadril_plugins.utils.models import Principal
from pydantic import SecretStr


@dataclass(frozen=True, slots=True, repr=False)
class ManagedMailbox:
    """A managed connector deployment handles just one explicitly pinned account."""

    deployment: MailboxDeployment
    client: CredentialClient
    store: ConnectorStore

    @classmethod
    def from_deployment(
        cls, deployment: MailboxDeployment, store: ConnectorStore
    ) -> Self:
        """Load the operator's private bridge identity at synchronous worker startup."""
        bridge = deployment.bridge
        gateway = httpx.URL(deployment.settings.gateway_url)
        if (
            bridge is None
            or httpx.URL(bridge.origin).copy_with(path="/graphql") == gateway
        ):
            raise MailError("A separate private credential bridge is required")
        client = CredentialClient(
            bridge.origin,
            SecretStr(deployment.workload_key_file.read_text().strip()),
            tls=bridge.context(),
        )
        return cls(deployment, client, store)

    async def resolve(
        self,
        http: httpx.AsyncClient,
        actor: Principal,
        identifier: str | None = None,
    ) -> VaultLogin:
        """Require a fresh authorized GOL read before consulting local state."""
        deployment = self.deployment
        if actor != deployment.actor or identifier not in (
            None,
            deployment.identifier,
        ):
            raise MailError("FORBIDDEN")
        try:
            row = await deployment.gateway(http).get(deployment.account_id)
            account = deployment.decode(row)
            await asyncio.to_thread(
                self.store.project, deployment, account, row.revision
            )
            return VaultLogin(
                self.client,
                actor,
                UUID(deployment.settings.current_revision),
                UUID(deployment.settings.workspace_id),
                account,
                row.revision,
            )
        except (InstanceRejected, ValueError):
            raise MailError("FORBIDDEN") from None
