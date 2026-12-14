"""Private connector projection. GOL owns every configuration revision."""

from __future__ import annotations

import json
import sqlite3
import time

from galadril_plugins.utils.accounts.deployment import MailboxDeployment
from galadril_plugins.utils.accounts.mailbox import Mailbox
from galadril_plugins.utils.errors import MailError
from galadril_plugins.utils.models import ConnectionInput, Principal, Right
from galadril_plugins.utils.persistence.rows import (
    column,
    query_row,
)
from galadril_plugins.utils.store import MailStore


def managed_projection(store: MailStore) -> bool:
    """Prevent accidentally opening a managed connector in standalone mode."""
    with store.database() as db:
        return (
            query_row(
                db,
                "SELECT 1 FROM accounts WHERE substr(secrets,1,1)='[' AND instr(secrets,':')=0 LIMIT 1",
            )
            is not None
        )


class ConnectorStore(MailStore):
    """Retain technical checkpoints and delivery state on a dedicated volume."""

    @staticmethod
    def _rights(
        db: sqlite3.Connection, actor: Principal, account: sqlite3.Row
    ) -> tuple[Right, ...]:
        """Settings and credentials have no local modification or reveal route."""
        if column(account, "owner", str) != actor.user:
            return ()
        return tuple(
            right
            for right in MailStore._rights(db, actor, account)
            if right not in {"edit", "delete", "share", "reveal"}
        )

    def project(
        self,
        deployment: MailboxDeployment,
        account: Mailbox,
        revision: int,
    ) -> None:
        """Only bind an empty database or refresh the same managed namespace.

        Identity changes and history backfills need separate reconciliation.
        Preserve all cursors and history boundaries on every refresh.
        """
        with self.database() as db:
            self._apply(db, deployment, account, revision)

    def bootstrap(
        self,
        deployment: MailboxDeployment,
        account: Mailbox,
        revision: int,
        cursors: tuple[tuple[str, int, int], ...],
        boundaries: tuple[tuple[str, int, int], ...],
    ) -> None:
        """Insert a complete checkpoint in an empty destination or roll back."""
        with self.database() as db:
            if query_row(db, "SELECT 1 FROM accounts LIMIT 1") is not None:
                raise MailError("A fresh connector database is required")
            self._apply(db, deployment, account, revision)
            scope = (deployment.actor.tenant, deployment.identifier)
            db.executemany(
                "INSERT INTO cursors(tenant,account,folder,validity,uid) VALUES(?,?,?,?,?)",
                ((*scope, *row) for row in cursors),
            )
            db.executemany(
                "INSERT INTO history_boundaries(tenant,account,folder,validity,uid) VALUES(?,?,?,?,?)",
                ((*scope, *row) for row in boundaries),
            )

    @staticmethod
    def _apply(
        db: sqlite3.Connection,
        deployment: MailboxDeployment,
        account: Mailbox,
        revision: int,
    ) -> None:
        if deployment.identifier != account.identifier.hex or revision < 1:
            raise MailError("Invalid mailbox identity")
        settings = deployment.settings
        scope = (settings.tenant_id, deployment.identifier, settings.actor_id)
        marker = json.dumps(
            ["gol", settings.installation_id, settings.workspace_id],
            separators=(",", ":"),
        )
        config = account.config
        if (
            query_row(
                db,
                "SELECT 1 FROM accounts WHERE tenant<>? OR id<>? OR owner<>? LIMIT 1",
                scope,
            )
            is not None
        ):
            raise MailError("Mailbox projection requires a dedicated database")
        row = query_row(
            db,
            "SELECT config,revision,secrets FROM accounts WHERE tenant=? AND id=? AND owner=?",
            scope,
        )
        if row is None:
            db.execute(
                "INSERT INTO accounts(tenant,id,owner,revision,config,secrets,updated) VALUES(?,?,?,?,?,?,?)",
                (
                    *scope,
                    revision,
                    config.model_dump_json(),
                    marker,
                    int(time.time()),
                ),
            )
            return

        previous = column(row, "revision", int)
        old = ConnectionInput.model_validate_json(column(row, "config", str))
        if (
            column(row, "secrets", str) != marker
            or previous > revision
            or (previous == revision and old != config)
            or (old.address, old.imap_host, old.initial_sync)
            != (config.address, config.imap_host, config.initial_sync)
        ):
            raise MailError("Mailbox projection conflict")
        if previous == revision:
            return

        db.execute(
            "UPDATE accounts SET config=?,revision=?,updated=?,sync_status='pending',sending_status='not_checked' WHERE tenant=? AND id=?",
            (config.model_dump_json(), revision, int(time.time()), *scope[:2]),
        )
        db.execute(
            "UPDATE drafts SET approved=NULL,status='draft' WHERE tenant=? AND account=? AND status='approved'",
            scope[:2],
        )
