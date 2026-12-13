"""Trusted deployment selectors for one dedicated mailbox process."""

from __future__ import annotations

import asyncio
import ssl
from pathlib import Path
from uuid import UUID

import httpx
from galadril_plugin_runtime.instances import GatewayInstances, InstanceSettings
from galadril_plugin_sdk.instances import Instance, InstanceId
from galadril_plugins.utils.accounts.mailbox import Mailbox
from galadril_plugins.utils.errors import MailError
from galadril_plugins.utils.models import Contract, Principal
from pydantic import StrictBool, model_validator


class WorkloadTLS(Contract):
    """Client identity and private CA for the trusted credential bridge."""

    origin: str
    ca_file: Path
    certificate_file: Path
    private_key_file: Path

    def context(self) -> ssl.SSLContext:
        """Load the operator-managed identity outside the event loop."""
        context = ssl.create_default_context(cafile=str(self.ca_file))
        context.load_cert_chain(self.certificate_file, self.private_key_file)
        return context


class MailboxDeployment(Contract):
    """Private operator configuration. Never derived from a mail operation."""

    settings: InstanceSettings
    account_id: InstanceId
    token_file: Path
    workload_key_file: Path
    bridge: WorkloadTLS | None = None
    publish_messages: StrictBool = False

    @model_validator(mode="after")
    def check_capability(self) -> MailboxDeployment:
        """Reject contexts lacking the approved account and credential slot."""
        if (
            self.settings.context.ontology_id != "communication.mail"
            or "MailboxAccount" not in self.settings.context.roots
            or self.settings.capability_id != "utils.input.email"
            or not any(
                slot.slot == "mailbox_credential"
                and slot.kind == "credential"
                and "service_use" in slot.purposes
                for slot in self.settings.context.vault
            )
        ):
            raise ValueError("Unexpected deployment scope")
        return self

    @property
    def actor(self) -> Principal:
        """Credentials are personal and never inherited from a workspace."""
        return Principal(
            tenant=self.settings.tenant_id, user=self.settings.actor_id
        )

    @property
    def identifier(self) -> str:
        """Preserve the original compact mailbox key for connector checkpoints."""
        return UUID(self.account_id).hex

    def gateway(self, http: httpx.AsyncClient) -> GatewayInstances:
        """Reread the host token for each request to support rotation."""

        async def token() -> str:
            return (await asyncio.to_thread(self.token_file.read_text)).strip()

        return GatewayInstances(self.settings, http, token)

    def decode(self, row: Instance) -> Mailbox:
        """Require a currently admitted root even for a previously seen ID."""
        if (
            row.state != "active"
            or row.definition.ontology_id != self.settings.context.ontology_id
            or row.definition.kind != "entity"
            or row.definition.symbol != "MailboxAccount"
            or row.instance_id != self.account_id
            or row.actor_id != self.settings.actor_id
            or row.tenant_id != self.settings.tenant_id
            or row.installation_id != self.settings.installation_id
            or row.workspace_id != self.settings.workspace_id
        ):
            raise MailError("FORBIDDEN")
        return Mailbox.parse(UUID(self.account_id), row.body)
