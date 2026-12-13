"""One-purpose workload authentication on an already authenticated TLS connection."""

from collections.abc import Callable
from dataclasses import dataclass
from ssl import SSLSocket
from typing import Literal
from uuid import UUID

from galadril_plugin_runtime.credentials import (
    CredentialClient,
    CredentialError,
    CredentialUse,
)
from galadril_plugins.utils.accounts.mailbox import Mailbox
from galadril_plugins.utils.errors import MailError
from galadril_plugins.utils.models import Credentials, Principal
from pydantic import SecretStr, ValidationError


@dataclass(frozen=True, slots=True, repr=False)
class VaultLogin:
    """Bind the host-selected identity and account to the validated mail peer."""

    client: CredentialClient
    actor: Principal
    activation: UUID
    workspace: UUID
    account: Mailbox
    resource_revision: int

    def authenticate(
        self,
        operation: Literal["synchronize", "submit"],
        connection: object,
        login: Callable[[Credentials], None],
    ) -> None:
        """Permit only the protocol-specific login, never a generic read."""
        if not isinstance(connection, SSLSocket):
            raise MailError("TLS_FAILED")
        config = self.account.config
        host, port = (
            (config.imap_host, config.imap_port)
            if operation == "synchronize"
            else (config.smtp_host, config.smtp_port)
        )

        def consume(value: SecretStr) -> None:
            credential = Credentials.model_validate_json(
                value.get_secret_value(), strict=True
            )
            if (
                credential.auth != "password"
                or credential.refresh_token is not None
            ):
                raise MailError("AUTHENTICATION_FAILED")
            login(credential)

        try:
            self.client.authenticate(
                CredentialUse(
                    tenant=self.actor.tenant,
                    user=self.actor.user,
                    activation_revision=self.activation,
                    workspace_id=self.workspace,
                    resource_id=self.account.identifier,
                    resource_revision=self.resource_revision,
                    slot="mailbox_credential",
                    reference=UUID(self.account.credential.reference),
                    revision=self.account.credential.revision,
                    operation=operation,
                    destination=f"{host.lower()}:{port}",
                ),
                connection,
                consume,
            )
        except (ValidationError, CredentialError):
            raise MailError("AUTHENTICATION_FAILED") from None
