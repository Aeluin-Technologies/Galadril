"""Owner-reviewed account migration with no access to legacy credentials."""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

import httpx
from galadril_plugin_sdk.instances import (
    DefinitionPin,
    InstanceCommit,
    VaultReference,
)
from galadril_plugins.utils.accounts.deployment import MailboxDeployment
from galadril_plugins.utils.accounts.mailbox import Mailbox
from galadril_plugins.utils.accounts.projection import ConnectorStore
from galadril_plugins.utils.errors import MailError
from galadril_plugins.utils.models import ConnectionInput
from galadril_plugins.utils.persistence.rows import (
    column,
    query_row,
    query_rows,
)


@dataclass(frozen=True, slots=True, repr=False)
class AccountImport:
    """Reviewed settings and protocol checkpoints from a private offline backup."""

    deployment: MailboxDeployment
    source_id: UUID
    account: Mailbox
    cursors: tuple[tuple[str, int, int], ...]
    boundaries: tuple[tuple[str, int, int], ...]

    @classmethod
    def inspect(
        cls,
        snapshot: Path,
        deployment: MailboxDeployment,
        revision: int,
        handle: VaultReference,
        *,
        source_id: UUID,
    ) -> AccountImport:
        """Read no credential or message contents. Refuse shared and pending work."""
        source = snapshot.resolve(strict=True)
        if Path(f"{source}-wal").exists() or Path(f"{source}-journal").exists():
            raise MailError("Use an offline SQLite backup")
        scope = (deployment.actor.tenant, source_id.hex)
        with closing(
            sqlite3.connect(f"{source.as_uri()}?mode=ro&immutable=1", uri=True)
        ) as db:
            db.row_factory = sqlite3.Row
            row = query_row(
                db,
                "SELECT config FROM accounts WHERE tenant=? AND id=? AND owner=? AND revision=?",
                (*scope, deployment.actor.user, revision),
            )
            if (
                row is None
                or query_row(
                    db,
                    """SELECT 1 FROM grants WHERE tenant=? AND account=?
                   UNION ALL SELECT 1 FROM drafts WHERE tenant=? AND account=? AND status <> 'sent'
                   UNION ALL SELECT 1 FROM messages WHERE tenant=? AND account=? AND ingested=0
                   LIMIT 1""",
                    (*scope, *scope, *scope),
                )
                is not None
            ):
                raise MailError(
                    "Only a settled private mailbox can be imported"
                )
            config = ConnectionInput.model_validate_json(
                column(row, "config", str)
            )
            cursors = _checkpoints(
                db,
                "SELECT folder,validity,uid FROM cursors WHERE tenant=? AND account=? LIMIT 17",
                scope,
            )
            boundaries = _checkpoints(
                db,
                "SELECT folder,validity,uid FROM history_boundaries WHERE tenant=? AND account=? LIMIT 4097",
                scope,
            )
            if len(cursors) > 16 or len(boundaries) > 4096:
                raise MailError("Checkpoint review required")
            return cls(
                deployment,
                source_id,
                Mailbox(UUID(deployment.account_id), config, handle),
                cursors,
                boundaries,
            )

    async def publish(
        self,
        http: httpx.AsyncClient,
        definition: DefinitionPin,
        request_id: UUID,
        target: ConnectorStore,
    ) -> None:
        """Create using a reviewed pin and verify before bootstrapping checkpoints."""
        deployment = self.deployment
        gateway = deployment.gateway(http)
        if (
            deployment.identifier != self.account.identifier.hex
            or definition.symbol != "MailboxAccount"
            or definition.kind != "entity"
            or definition.ontology_id != deployment.settings.context.ontology_id
        ):
            raise MailError("Unexpected account binding")
        saved = await gateway.commit(
            InstanceCommit(
                instance_id=deployment.account_id,
                request_id=str(request_id),
                expected_revision=0,
                definition=definition,
                body=self.account.body(),
            )
        )
        confirmed = await gateway.get(deployment.account_id)
        if confirmed != saved or deployment.decode(confirmed) != self.account:
            raise MailError("Account verification failed")
        await asyncio.to_thread(
            target.bootstrap,
            deployment,
            self.account,
            saved.revision,
            self.cursors,
            self.boundaries,
        )


def _checkpoints(
    db: sqlite3.Connection, query: str, scope: tuple[str, str]
) -> tuple[tuple[str, int, int], ...]:
    values = tuple(
        (
            column(row, "folder", str),
            column(row, "validity", int),
            column(row, "uid", int),
        )
        for row in query_rows(db, query, scope)
    )
    if any(
        not 0 < validity < 2**32 or not 0 <= uid < 2**32
        for _, validity, uid in values
    ):
        raise MailError("Invalid protocol checkpoint")
    return values
