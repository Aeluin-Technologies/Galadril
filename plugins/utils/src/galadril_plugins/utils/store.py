"""Transactional mail state with purpose-bound encryption and independent ACLs."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import sqlite3
import time
import uuid
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from datetime import UTC
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Literal

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from galadril_plugins.utils.errors import MailError as MailError
from galadril_plugins.utils.models import (
    RIGHTS,
    ConnectionInput,
    Credentials,
    DraftInput,
    MailIngestionSource,
    MailMessage,
    PasswordReplacement,
    Principal,
    ResponseProfile,
    Right,
    ThreadSummary,
    contains_contact_address,
)
from galadril_plugins.utils.persistence.rows import column as _column
from galadril_plugins.utils.persistence.rows import (
    nullable_column as _nullable_column,
)
from galadril_plugins.utils.persistence.rows import (
    query_number as _query_number,
)
from galadril_plugins.utils.persistence.rows import query_row as _query_row
from galadril_plugins.utils.persistence.rows import query_rows as _query_rows
from galadril_plugins.utils.persistence.rows import (
    read_stored_value as read_stored_value,
)
from galadril_plugins.utils.persistence.rows import (
    required_row as _required_row,
)
from galadril_plugins.utils.search import MailSearch
from pydantic import JsonValue, TypeAdapter, ValidationError

_GRANTED_RIGHTS: TypeAdapter[tuple[Right, ...]] = TypeAdapter(tuple[Right, ...])


def _message_time(date: str) -> float:
    """Missing or timezone-free headers must not depend on the worker's local timezone."""
    try:
        parsed = parsedate_to_datetime(date)
        return (
            parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
        ).timestamp()
    except (ValueError, TypeError, OverflowError, OSError):
        return 0.0


class MailStore:
    __slots__ = ("path", "_keys", "_active")

    def __init__(
        self, path: Path, keys: Mapping[str, bytes], active: str
    ) -> None:
        if active not in keys or any(
            len(key) != 32 or ":" in name for name, key in keys.items()
        ):
            raise MailError("Invalid encryption keyring")
        self.path, self._active = path, active
        self._keys = {name: AESGCM(key) for name, key in keys.items()}
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        os.chmod(path, 0o600)
        with self.database() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS accounts(
                    tenant TEXT NOT NULL,id TEXT NOT NULL,owner TEXT NOT NULL,
                    revision INTEGER NOT NULL,config TEXT NOT NULL,secrets TEXT NOT NULL,
                    profile TEXT,updated INTEGER NOT NULL,last_sync INTEGER NOT NULL DEFAULT 0,
                    sync_status TEXT NOT NULL DEFAULT 'pending',PRIMARY KEY(tenant,id));
                CREATE TABLE IF NOT EXISTS grants(
                    tenant TEXT NOT NULL,account TEXT NOT NULL,user TEXT NOT NULL,rights TEXT NOT NULL,
                    PRIMARY KEY(tenant,account,user),FOREIGN KEY(tenant,account) REFERENCES accounts(tenant,id) ON DELETE CASCADE);
                CREATE TABLE IF NOT EXISTS cursors(
                    tenant TEXT NOT NULL,account TEXT NOT NULL,folder TEXT NOT NULL,validity INTEGER NOT NULL,uid INTEGER NOT NULL,
                    PRIMARY KEY(tenant,account,folder),FOREIGN KEY(tenant,account) REFERENCES accounts(tenant,id) ON DELETE CASCADE);
                CREATE TABLE IF NOT EXISTS history_boundaries(
                    tenant TEXT NOT NULL,account TEXT NOT NULL,folder TEXT NOT NULL,validity INTEGER NOT NULL,uid INTEGER NOT NULL,
                    PRIMARY KEY(tenant,account,folder,validity),FOREIGN KEY(tenant,account) REFERENCES accounts(tenant,id) ON DELETE CASCADE);
                CREATE TABLE IF NOT EXISTS reply_decisions(
                    tenant TEXT NOT NULL,account TEXT NOT NULL,pipeline TEXT NOT NULL,revision TEXT NOT NULL,message TEXT NOT NULL,
                    id TEXT NOT NULL,content TEXT NOT NULL,PRIMARY KEY(tenant,account,pipeline,revision,message),
                    FOREIGN KEY(tenant,account) REFERENCES accounts(tenant,id) ON DELETE CASCADE);
                CREATE TABLE IF NOT EXISTS messages(
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,tenant TEXT NOT NULL,account TEXT NOT NULL,id TEXT NOT NULL,
                    folder TEXT NOT NULL,validity INTEGER NOT NULL,uid INTEGER NOT NULL,content TEXT NOT NULL,
                    ingested INTEGER NOT NULL DEFAULT 0,processed INTEGER NOT NULL DEFAULT 0,label TEXT NOT NULL DEFAULT '',
                    created INTEGER NOT NULL,UNIQUE(tenant,account,folder,validity,uid),UNIQUE(tenant,account,id),
                    FOREIGN KEY(tenant,account) REFERENCES accounts(tenant,id) ON DELETE CASCADE);
                CREATE TABLE IF NOT EXISTS pending_attachments(
                    tenant TEXT NOT NULL,account TEXT NOT NULL,message TEXT NOT NULL,
                    ordinal INTEGER NOT NULL CHECK(ordinal BETWEEN 0 AND 31),receipt TEXT NOT NULL,
                    PRIMARY KEY(tenant,account,message,ordinal),
                    FOREIGN KEY(tenant,account,message) REFERENCES messages(tenant,account,id) ON DELETE CASCADE);
                CREATE TABLE IF NOT EXISTS message_sources(
                    tenant TEXT NOT NULL,account TEXT NOT NULL,message TEXT NOT NULL,
                    evidence TEXT NOT NULL,PRIMARY KEY(tenant,account,message),
                    FOREIGN KEY(tenant,account,message) REFERENCES messages(tenant,account,id) ON DELETE CASCADE);
                CREATE TABLE IF NOT EXISTS drafts(
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,tenant TEXT NOT NULL,account TEXT NOT NULL,id TEXT NOT NULL,
                    revision INTEGER NOT NULL,content TEXT NOT NULL,status TEXT NOT NULL,approved INTEGER,
                    delivery_id TEXT NOT NULL,source_id TEXT,automatic INTEGER NOT NULL DEFAULT 0,created INTEGER NOT NULL,
                    UNIQUE(tenant,account,id),FOREIGN KEY(tenant,account) REFERENCES accounts(tenant,id) ON DELETE CASCADE);
                CREATE UNIQUE INDEX IF NOT EXISTS one_response_per_source ON drafts(tenant,account,source_id) WHERE source_id IS NOT NULL;
                CREATE INDEX IF NOT EXISTS draft_proposals ON drafts(tenant,id);
                CREATE INDEX IF NOT EXISTS draft_deliveries ON drafts(tenant,account,delivery_id);
                CREATE INDEX IF NOT EXISTS draft_pages ON drafts(tenant,account,sequence);
                CREATE TABLE IF NOT EXISTS thread_entries(
                    tenant TEXT NOT NULL,account TEXT NOT NULL,message_key TEXT NOT NULL,root_key TEXT NOT NULL,
                    number INTEGER NOT NULL,summary TEXT NOT NULL,message_record TEXT,draft_record TEXT,
                    PRIMARY KEY(tenant,account,message_key),UNIQUE(tenant,account,root_key,number),
                    FOREIGN KEY(tenant,account) REFERENCES accounts(tenant,id) ON DELETE CASCADE);
                CREATE TABLE IF NOT EXISTS thread_records(
                    tenant TEXT NOT NULL,account TEXT NOT NULL,kind TEXT NOT NULL,record_id TEXT NOT NULL,message_key TEXT NOT NULL,
                    PRIMARY KEY(tenant,account,kind,record_id),
                    FOREIGN KEY(tenant,account,message_key) REFERENCES thread_entries(tenant,account,message_key) ON DELETE CASCADE);
                CREATE INDEX IF NOT EXISTS thread_occurrences ON thread_records(tenant,account,message_key,kind);
                CREATE INDEX IF NOT EXISTS thread_messages ON thread_entries(tenant,account,root_key,number);
                CREATE TABLE IF NOT EXISTS auto_actions(
                    tenant TEXT NOT NULL,account TEXT NOT NULL,draft TEXT NOT NULL,thread TEXT NOT NULL,sender TEXT NOT NULL,created INTEGER NOT NULL,
                    PRIMARY KEY(tenant,account,draft),FOREIGN KEY(tenant,account,draft) REFERENCES drafts(tenant,account,id) ON DELETE CASCADE);
                CREATE INDEX IF NOT EXISTS auto_threads ON auto_actions(tenant,account,thread);
                CREATE INDEX IF NOT EXISTS auto_senders ON auto_actions(tenant,account,sender,created);
                CREATE TABLE IF NOT EXISTS audit(
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,tenant TEXT NOT NULL,account TEXT NOT NULL,
                    actor TEXT NOT NULL,action TEXT NOT NULL,created INTEGER NOT NULL);
                CREATE INDEX IF NOT EXISTS mail_accounts ON messages(tenant,account,sequence);
                CREATE INDEX IF NOT EXISTS pending_ingestion ON messages(tenant,account,ingested,sequence);
            """)
            if "sending_status" not in {
                _column(row, "name", str)
                for row in _query_rows(db, "PRAGMA table_info(accounts)")
            }:
                db.execute(
                    "ALTER TABLE accounts ADD COLUMN sending_status TEXT NOT NULL DEFAULT 'not_checked'"
                )
            if "historical" not in {
                _column(row, "name", str)
                for row in _query_rows(db, "PRAGMA table_info(messages)")
            }:
                db.execute(
                    "ALTER TABLE messages ADD COLUMN historical INTEGER NOT NULL DEFAULT 0"
                )

            if "published" not in {
                _column(row, "name", str)
                for row in _query_rows(db, "PRAGMA table_info(messages)")
            }:
                db.execute(
                    "ALTER TABLE messages ADD COLUMN published INTEGER NOT NULL DEFAULT 0"
                )
            db.execute(
                "CREATE INDEX IF NOT EXISTS pending_publication ON messages(tenant,account,published,sequence)"
            )

    @contextmanager
    def database(self) -> Generator[sqlite3.Connection, None, None]:
        db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def encrypt(
        self, tenant: str, identifier: str, purpose: str, value: bytes
    ) -> str:
        nonce = os.urandom(12)
        encrypted = self._keys[self._active].encrypt(
            nonce, value, json.dumps((tenant, identifier, purpose)).encode()
        )
        return (
            self._active
            + ":"
            + base64.b64encode(nonce + encrypted).decode("ascii")
        )

    def decrypt(
        self, tenant: str, identifier: str, purpose: str, value: str
    ) -> bytes:
        try:
            key, encoded = value.split(":", 1)
            data = base64.b64decode(encoded, validate=True)
            return self._keys[key].decrypt(
                data[:12],
                data[12:],
                json.dumps((tenant, identifier, purpose)).encode(),
            )
        except Exception:
            raise MailError("Encrypted connection data unavailable") from None

    def _credentials(
        self, actor: Principal, identifier: str, value: Credentials
    ) -> str:
        content = value.model_dump(mode="json")
        content["password"] = value.password.get_secret_value()
        content["refresh_token"] = (
            value.refresh_token.get_secret_value()
            if value.refresh_token
            else None
        )
        return self.encrypt(
            actor.tenant,
            identifier,
            "credentials",
            json.dumps(content).encode(),
        )

    @staticmethod
    def _rights(
        db: sqlite3.Connection, actor: Principal, account: sqlite3.Row
    ) -> tuple[Right, ...]:
        if _column(account, "owner", str) == actor.user:
            return RIGHTS
        row = _query_row(
            db,
            "SELECT rights FROM grants WHERE tenant=? AND account=? AND user=?",
            (actor.tenant, _column(account, "id", str), actor.user),
        )
        if row is None:
            return ()

        try:
            granted = _GRANTED_RIGHTS.validate_json(_column(row, "rights", str))
        except (MailError, ValidationError):
            return ()
        rights: tuple[Right, ...] = tuple(
            right for right in RIGHTS if right in granted
        )
        return ("view", *rights) if rights and "view" not in rights else rights

    def _account(
        self,
        db: sqlite3.Connection,
        actor: Principal,
        identifier: str,
        right: Right,
    ) -> sqlite3.Row:
        row = _query_row(
            db,
            "SELECT * FROM accounts WHERE tenant=? AND id=?",
            (actor.tenant, identifier),
        )
        if row is None or right not in self._rights(db, actor, row):
            raise MailError("FORBIDDEN")
        return row

    @staticmethod
    def _audit(
        db: sqlite3.Connection, actor: Principal, identifier: str, action: str
    ) -> None:
        db.execute(
            "INSERT INTO audit(tenant,account,actor,action,created) VALUES(?,?,?,?,?)",
            (actor.tenant, identifier, actor.user, action, int(time.time())),
        )

    def _public(
        self, db: sqlite3.Connection, actor: Principal, row: sqlite3.Row
    ) -> dict[str, JsonValue]:
        rights = self._rights(db, actor, row)
        return {
            "id": _column(row, "id", str),
            "revision": _column(row, "revision", int),
            "config": json.loads(_column(row, "config", str)),
            "rights": list(rights),
            "last_sync": _column(row, "last_sync", int),
            "sync_status": _column(row, "sync_status", str),
            "sending_status": _column(row, "sending_status", str),
            "has_credentials": True,
            "can_manage_access": _column(row, "owner", str) == actor.user
            and "share" in rights,
        }

    def create(
        self, actor: Principal, value: ConnectionInput, credentials: Credentials
    ) -> dict[str, JsonValue]:
        identifier = uuid.uuid4().hex
        with self.database() as db:
            count = _query_number(
                db,
                "SELECT count(*) FROM accounts WHERE tenant=?",
                (actor.tenant,),
            )
            if count >= 100:
                raise MailError("Connection limit reached")
            db.execute(
                "INSERT INTO accounts(tenant,id,owner,revision,config,secrets,updated) VALUES(?,?,?,1,?,?,?)",
                (
                    actor.tenant,
                    identifier,
                    actor.user,
                    value.model_dump_json(),
                    self._credentials(actor, identifier, credentials),
                    int(time.time()),
                ),
            )
            self._audit(db, actor, identifier, "created")
            return self._public(
                db, actor, self._account(db, actor, identifier, "view")
            )

    def resource_options(self, actor: Principal) -> list[JsonValue]:
        """Expose only selectable incoming sources to the generic pipeline editor."""
        choices: list[JsonValue] = []
        for account in self.accounts(actor):
            rights = account["rights"]
            if not isinstance(rights, list) or "use" not in rights:
                continue
            config = ConnectionInput.model_validate(account["config"])
            if config.imap_host:
                choices.append(
                    {
                        "value": account["id"],
                        "label": f"{config.name} · {config.address}",
                    }
                )
        return choices

    def accounts(self, actor: Principal) -> list[dict[str, JsonValue]]:
        with self.database() as db:
            rows = list(
                _query_rows(
                    db,
                    "SELECT * FROM accounts WHERE tenant=? ORDER BY id LIMIT 100",
                    (actor.tenant,),
                )
            )
            return [
                self._public(db, actor, row)
                for row in rows
                if "view" in self._rights(db, actor, row)
            ]

    def require_account_right(
        self, actor: Principal, identifier: str, right: Right
    ) -> None:
        """Check the actor's current mailbox right without decrypting credentials.

        Raises:
            MailError: The account is absent or the actor lacks the right.
        """
        with self.account_database(actor, identifier, right):
            pass

    @contextmanager
    def account_database(
        self, actor: Principal, identifier: str, right: Right
    ) -> Generator[sqlite3.Connection, None, None]:
        """Check the current account right and yield its transaction.

        The check and the caller's account-scoped I/O share the same write
        reservation. The connection is only valid inside this scope.

        Raises:
            MailError: The account is absent or the actor lacks the right.
        """
        with self.database() as db:
            _ = self._account(db, actor, identifier, right)
            yield db

    def connection(
        self, actor: Principal, identifier: str, right: Right
    ) -> tuple[ConnectionInput, Credentials]:
        with self.database() as db:
            row = self._account(db, actor, identifier, right)
            return ConnectionInput.model_validate_json(
                _column(row, "config", str)
            ), Credentials.model_validate_json(
                self.decrypt(
                    actor.tenant,
                    identifier,
                    "credentials",
                    _column(row, "secrets", str),
                )
            )

    def reveal(self, actor: Principal, identifier: str) -> Credentials:
        with self.database() as db:
            row = self._account(db, actor, identifier, "reveal")
            self._audit(db, actor, identifier, "credentials_revealed")
            return Credentials.model_validate_json(
                self.decrypt(
                    actor.tenant,
                    identifier,
                    "credentials",
                    _column(row, "secrets", str),
                )
            )

    def update(
        self,
        actor: Principal,
        identifier: str,
        revision: int,
        value: ConnectionInput,
        credentials: Credentials | PasswordReplacement | None,
    ) -> dict[str, JsonValue]:
        with self.database() as db:
            row = self._account(db, actor, identifier, "edit")
            if _column(row, "revision", int) != revision:
                raise MailError("CONFLICT")
            old = ConnectionInput.model_validate_json(
                _column(row, "config", str)
            )
            if old.initial_sync == "new" and value.initial_sync == "all":
                db.execute(
                    "DELETE FROM cursors WHERE tenant=? AND account=?",
                    (actor.tenant, identifier),
                )
                db.execute(
                    "DELETE FROM history_boundaries WHERE tenant=? AND account=?",
                    (actor.tenant, identifier),
                )
            if isinstance(credentials, PasswordReplacement):
                if (old.imap_host, old.smtp_host, old.address) != (
                    value.imap_host,
                    value.smtp_host,
                    value.address,
                ):
                    raise MailError(
                        "Supply a replacement login when changing servers or identity"
                    )
                stored = Credentials.model_validate_json(
                    self.decrypt(
                        actor.tenant,
                        identifier,
                        "credentials",
                        _column(row, "secrets", str),
                    )
                )
                if stored.auth != "password":
                    raise MailError(
                        "Reconnect the OAuth provider instead of replacing its token"
                    )
                credentials = stored.model_copy(
                    update={"password": credentials.password}
                )
            # A write-only editor must not redirect existing credentials to an attacker.
            if credentials is None and (
                old.imap_host,
                old.smtp_host,
                old.address,
            ) != (value.imap_host, value.smtp_host, value.address):
                raise MailError(
                    "Supply replacement credentials when changing servers or identity"
                )
            secrets = (
                self._credentials(actor, identifier, credentials)
                if credentials
                else _column(row, "secrets", str)
            )
            db.execute(
                "UPDATE accounts SET config=?,secrets=?,revision=revision+1,updated=?,sync_status='pending',sending_status='not_checked' WHERE tenant=? AND id=?",
                (
                    value.model_dump_json(),
                    secrets,
                    int(time.time()),
                    actor.tenant,
                    identifier,
                ),
            )
            db.execute(
                "UPDATE drafts SET approved=NULL,status='draft' WHERE tenant=? AND account=? AND status='approved'",
                (actor.tenant, identifier),
            )
            self._audit(db, actor, identifier, "updated")
            return self._public(
                db, actor, self._account(db, actor, identifier, "edit")
            )

    def delete(self, actor: Principal, identifier: str, revision: int) -> None:
        with self.database() as db:
            row = self._account(db, actor, identifier, "delete")
            if _column(row, "revision", int) != revision:
                raise MailError("CONFLICT")
            self._audit(db, actor, identifier, "deleted")
            db.execute(
                "DELETE FROM accounts WHERE tenant=? AND id=?",
                (actor.tenant, identifier),
            )

    def grant(
        self,
        actor: Principal,
        identifier: str,
        user: str,
        rights: tuple[Right, ...],
    ) -> None:
        Principal(tenant=actor.tenant, user=user)
        if len(set(rights)) != len(rights) or any(
            right not in RIGHTS for right in rights
        ):
            raise MailError("Invalid permissions")
        with self.database() as db:
            row = self._account(db, actor, identifier, "share")
            # Only the owner can delegate authority; sharing does not imply secret access.
            if _column(row, "owner", str) != actor.user:
                raise MailError("FORBIDDEN")
            db.execute(
                "INSERT INTO grants VALUES(?,?,?,?) ON CONFLICT(tenant,account,user) DO UPDATE SET rights=excluded.rights",
                (actor.tenant, identifier, user, json.dumps(rights)),
            )
            self._audit(db, actor, identifier, "permissions_changed")

    def grants(
        self, actor: Principal, identifier: str
    ) -> list[dict[str, JsonValue]]:
        with self.database() as db:
            self._account(db, actor, identifier, "share")
            return [
                {
                    "user": _column(row, "user", str),
                    "rights": json.loads(_column(row, "rights", str)),
                }
                for row in _query_rows(
                    db,
                    "SELECT user,rights FROM grants WHERE tenant=? AND account=?",
                    (actor.tenant, identifier),
                )
            ]

    def cursor(
        self, actor: Principal, identifier: str, folder: str
    ) -> tuple[int | None, int]:
        with self.database() as db:
            self._account(db, actor, identifier, "use")
            row = _query_row(
                db,
                "SELECT validity,uid FROM cursors WHERE tenant=? AND account=? AND folder=?",
                (actor.tenant, identifier, folder),
            )
            return (
                (_column(row, "validity", int), _column(row, "uid", int))
                if row
                else (None, 0)
            )

    def history_boundary(
        self,
        actor: Principal,
        identifier: str,
        folder: str,
        validity: int,
        next_uid: int,
    ) -> int:
        """Persists the first observed high-water mark so later batches cannot become live mail."""
        with self.database() as db:
            self._account(db, actor, identifier, "use")
            row = _query_row(
                db,
                "SELECT uid FROM history_boundaries WHERE tenant=? AND account=? AND folder=? AND validity=?",
                (actor.tenant, identifier, folder, validity),
            )
            if row is not None:
                return int(_column(row, "uid", int))
            cursor = _query_row(
                db,
                "SELECT validity FROM cursors WHERE tenant=? AND account=? AND folder=?",
                (actor.tenant, identifier, folder),
            )
            cutoff = (
                max(0, next_uid - 1)
                if cursor is None
                or _column(cursor, "validity", int) != validity
                else 0
            )
            db.execute(
                "INSERT INTO history_boundaries VALUES(?,?,?,?,?)",
                (actor.tenant, identifier, folder, validity, cutoff),
            )
            return cutoff

    @staticmethod
    def _thread_key(actor: Principal, identifier: str, message_id: str) -> str:
        return uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"mail-thread/{actor.tenant}/{identifier}/{message_id}",
        ).hex

    def _thread_binding(
        self,
        db: sqlite3.Connection,
        actor: Principal,
        identifier: str,
        record_id: str,
        kind: str,
        message_id: str,
        root: str,
        subject: str,
        date: str = "",
        parent: str = "",
    ) -> dict[str, JsonValue]:
        """Reserves numbers atomically; Message-ID never grants access or delivery authority."""
        message_key = self._thread_key(actor, identifier, message_id)
        row = _query_row(
            db,
            "SELECT * FROM thread_entries WHERE tenant=? AND account=? AND message_key=?",
            (actor.tenant, identifier, message_key),
        )
        if row:
            summary = ThreadSummary.model_validate_json(
                self.decrypt(
                    actor.tenant,
                    identifier,
                    "thread:" + message_key,
                    _column(row, "summary", str),
                )
            )
            number = _column(row, "number", int)
            if kind == "draft" and summary.subject != subject:
                summary = summary.model_copy(update={"subject": subject})
                db.execute(
                    "UPDATE thread_entries SET summary=? WHERE tenant=? AND account=? AND message_key=?",
                    (
                        self.encrypt(
                            actor.tenant,
                            identifier,
                            "thread:" + message_key,
                            summary.model_dump_json().encode(),
                        ),
                        actor.tenant,
                        identifier,
                        message_key,
                    ),
                )
        else:
            valid = re.fullmatch(r"<[^<>\s\x00-\x1f]{1,995}>", root)
            root = (
                root
                if valid
                else f"<{self._thread_key(actor, identifier, root)}@galadril.local>"
            )
            if parent:
                previous = _query_row(
                    db,
                    "SELECT summary,message_key FROM thread_entries WHERE tenant=? AND account=? AND message_key=?",
                    (
                        actor.tenant,
                        identifier,
                        self._thread_key(actor, identifier, parent),
                    ),
                )
                if previous:
                    root = ThreadSummary.model_validate_json(
                        self.decrypt(
                            actor.tenant,
                            identifier,
                            "thread:" + _column(previous, "message_key", str),
                            _column(previous, "summary", str),
                        )
                    ).root
            root_key = self._thread_key(actor, identifier, root)
            number = _query_number(
                db,
                "SELECT COALESCE(MAX(number),0)+1 FROM thread_entries WHERE tenant=? AND account=? AND root_key=?",
                (actor.tenant, identifier, root_key),
            )
            summary = ThreadSummary(
                root=root,
                message_id=message_id,
                parent=parent,
                subject=subject,
                date=date,
            )
            encrypted = self.encrypt(
                actor.tenant,
                identifier,
                "thread:" + message_key,
                summary.model_dump_json().encode(),
            )
            db.execute(
                "INSERT INTO thread_entries(tenant,account,message_key,root_key,number,summary) VALUES(?,?,?,?,?,?)",
                (
                    actor.tenant,
                    identifier,
                    message_key,
                    root_key,
                    number,
                    encrypted,
                ),
            )
        db.execute(
            "INSERT INTO thread_records VALUES(?,?,?,?,?) ON CONFLICT DO NOTHING",
            (actor.tenant, identifier, kind, record_id, message_key),
        )
        db.execute(
            "UPDATE thread_entries SET message_record=COALESCE(message_record,?),draft_record=COALESCE(draft_record,?) WHERE tenant=? AND account=? AND message_key=?",
            (
                record_id if kind == "message" else None,
                record_id if kind == "draft" else None,
                actor.tenant,
                identifier,
                message_key,
            ),
        )
        return {
            "thread_reference": f"{summary.root}/{number}",
            "thread_number": number,
            "thread_id": summary.root,
        }

    @staticmethod
    def _checkpoint(
        db: sqlite3.Connection,
        actor: Principal,
        identifier: str,
        folder: str,
        validity: int,
        uid: int,
    ) -> None:
        """Reject a stale IMAP generation and only advance its high-water mark."""
        cursor = db.execute(
            """
            INSERT INTO cursors VALUES(?,?,?,?,?)
            ON CONFLICT(tenant,account,folder) DO UPDATE SET
                validity=excluded.validity,
                uid=CASE WHEN cursors.validity=excluded.validity
                         THEN max(cursors.uid,excluded.uid) ELSE excluded.uid END
            WHERE excluded.validity >= cursors.validity
            """,
            (actor.tenant, identifier, folder, validity, uid),
        )
        if cursor.rowcount != 1:
            raise MailError("Obsolete IMAP generation")

    def record_message(
        self,
        actor: Principal,
        identifier: str,
        folder: str,
        validity: int,
        uid: int,
        message: MailMessage,
    ) -> str:
        key = uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"{actor.tenant}/{identifier}/{folder}/{validity}/{uid}",
        ).hex
        with self.database() as db:
            self._account(db, actor, identifier, "use")
            self._checkpoint(db, actor, identifier, folder, validity, uid)
            previous_message = _query_row(
                db,
                "SELECT 1 FROM messages WHERE tenant=? AND account=? AND id=?",
                (actor.tenant, identifier, key),
            )
            if previous_message:
                return key
            reference = "GDR-" + key.upper()
            if message.reference:
                sent = _query_row(
                    db,
                    "SELECT id,content FROM drafts WHERE tenant=? AND account=? AND delivery_id=? AND status='sent' LIMIT 1",
                    (actor.tenant, identifier, message.message_id),
                )
                if sent:
                    original = DraftInput.model_validate_json(
                        self.decrypt(
                            actor.tenant,
                            identifier,
                            "draft:" + _column(sent, "id", str),
                            _column(sent, "content", str),
                        )
                    )
                    expected = (
                        original.reference
                        or "GDR-" + _column(sent, "id", str).upper()
                    )
                    if message.reference == expected:
                        reference = expected
            parents = re.findall(
                r"<[^<>\s]+>", message.in_reply_to or message.references
            )
            binding = self._thread_binding(
                db,
                actor,
                identifier,
                key,
                "message",
                message.message_id,
                message.thread_id or message.message_id,
                message.subject,
                message.date,
                parents[-1] if parents else "",
            )
            content = self.encrypt(
                actor.tenant,
                identifier,
                "message:" + key,
                message.model_copy(update={"reference": reference, **binding})
                .model_dump_json()
                .encode(),
            )
            db.execute(
                "INSERT INTO messages(tenant,account,id,folder,validity,uid,content,created,historical,processed) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    actor.tenant,
                    identifier,
                    key,
                    folder,
                    validity,
                    uid,
                    content,
                    int(time.time()),
                    int(message.historical),
                    int(message.historical),
                ),
            )
        return key

    def advance(
        self,
        actor: Principal,
        identifier: str,
        folder: str,
        validity: int,
        uid: int,
    ) -> None:
        with self.database() as db:
            self._account(db, actor, identifier, "use")
            self._checkpoint(db, actor, identifier, folder, validity, uid)

    def _mail(
        self, actor: Principal, identifier: str, row: sqlite3.Row
    ) -> MailMessage:
        message = MailMessage.model_validate_json(
            self.decrypt(
                actor.tenant,
                identifier,
                "message:" + _column(row, "id", str),
                _column(row, "content", str),
            )
        )
        return message.model_copy(
            update={
                "reference": message.reference
                or "GDR-" + _column(row, "id", str).upper()
            }
        )

    def _messages(
        self,
        actor: Principal,
        identifier: str,
        *,
        before: int = 0,
        query: str = "",
        pending: bool = False,
        include_history: bool = True,
    ) -> tuple[list[dict[str, JsonValue]], int, bool]:
        matcher = MailSearch(query) if query.strip() else None
        with self.database() as db:
            self._account(db, actor, identifier, "use" if pending else "read")
            rows = _query_rows(
                db,
                "SELECT * FROM messages WHERE tenant=? AND account=? AND (?=0 OR sequence<?) AND (?=0 OR ingested=0) AND (?=1 OR historical=0) ORDER BY sequence DESC LIMIT 25",
                (
                    actor.tenant,
                    identifier,
                    before,
                    before,
                    int(pending),
                    int(include_history),
                ),
            )
            output: list[dict[str, JsonValue]] = []
            count, last = 0, 0
            for row in rows:
                count += 1
                last = _column(row, "sequence", int)
                message = self._mail(actor, identifier, row)
                if matcher is not None and not matcher.matches(
                    message.subject
                    + " "
                    + message.sender
                    + " "
                    + " ".join(message.recipients)
                    + " "
                    + " ".join(item.name for item in message.attachments)
                    + " "
                    + message.in_reply_to
                    + " "
                    + message.body
                    + " "
                    + message.reference
                    + " "
                    + message.thread_reference
                    + " "
                    + message.message_id
                    + " "
                    + message.thread_id
                    + " "
                    + message.references
                ):
                    continue
                output.append(
                    {
                        "id": _column(row, "id", str),
                        "sequence": _column(row, "sequence", int),
                        "folder": _column(row, "folder", str),
                        "label": _column(row, "label", str),
                        "ingested": bool(_column(row, "ingested", int)),
                        "message": message.model_copy(
                            update={
                                "body": message.body[:4096],
                                "attachments": tuple(
                                    item.model_copy(update={"content": ""})
                                    for item in message.attachments
                                ),
                            }
                        ).model_dump(mode="json"),
                    }
                )
            return (
                output,
                last if count == 25 else 0,
                matcher.limited if matcher else False,
            )

    def messages(
        self,
        actor: Principal,
        identifier: str,
        *,
        before: int = 0,
        query: str = "",
        pending: bool = False,
        include_history: bool = True,
    ) -> list[dict[str, JsonValue]]:
        return self._messages(
            actor,
            identifier,
            before=before,
            query=query,
            pending=pending,
            include_history=include_history,
        )[0]

    def message_page(
        self,
        actor: Principal,
        identifier: str,
        *,
        before: int = 0,
        query: str = "",
    ) -> dict[str, JsonValue]:
        items, cursor, limited = self._messages(
            actor, identifier, before=before, query=query
        )
        return {
            "items": [item for item in items],
            "next_before": cursor,
            "approximate_limited": limited,
        }

    def message(
        self,
        actor: Principal,
        identifier: str,
        message_id: str,
        right: Right = "read",
    ) -> MailMessage:
        with self.database() as db:
            self._account(db, actor, identifier, right)
            row = _query_row(
                db,
                "SELECT * FROM messages WHERE tenant=? AND account=? AND id=?",
                (actor.tenant, identifier, message_id),
            )
            if row is None:
                raise MailError("Message unavailable")
            return self._mail(actor, identifier, row)

    def pending_occurrences(
        self, actor: Principal, identifier: str, *, include_history: bool
    ) -> tuple[str, ...]:
        """Select oldest pending IDs without decrypting an entire batch."""
        with self.account_database(actor, identifier, "use") as db:
            return tuple(
                _column(row, "id", str)
                for row in _query_rows(
                    db,
                    """SELECT id FROM messages WHERE tenant=? AND account=?
                       AND ingested=0 AND (?=1 OR historical=0)
                       ORDER BY sequence LIMIT 25""",
                    (actor.tenant, identifier, int(include_history)),
                )
            )

    def mark_ingested(
        self,
        actor: Principal,
        identifier: str,
        message_id: str,
        *,
        source_key: str = "",
        finalized_source: MailIngestionSource | None = None,
    ) -> None:
        """Commit the occurrence's first finalized source with its ingestion marker."""
        with self.database() as db:
            self._account(db, actor, identifier, "use")
            if finalized_source is not None:
                self._record_finalized_source(
                    db, actor, identifier, message_id, finalized_source
                )
            elif source_key:
                self._thread_context(
                    db, actor, identifier, message_id, source_key=source_key
                )
            db.execute(
                "UPDATE messages SET ingested=1 WHERE tenant=? AND account=? AND id=?",
                (actor.tenant, identifier, message_id),
            )

            db.execute(
                "DELETE FROM pending_attachments WHERE tenant=? AND account=? AND message=?",
                (actor.tenant, identifier, message_id),
            )

    def _record_finalized_source(
        self,
        db: sqlite3.Connection,
        actor: Principal,
        identifier: str,
        message_id: str,
        source: MailIngestionSource,
    ) -> None:
        if (source.tenant_id, source.account_id, source.occurrence_id) != (
            actor.tenant,
            identifier,
            message_id,
        ):
            raise MailError(
                "Finalized mail source does not match the occurrence"
            )

        self._thread_context(db, actor, identifier, message_id)
        evidence = self.encrypt(
            actor.tenant,
            identifier,
            "message-source:" + message_id,
            source.model_dump_json().encode(),
        )
        db.execute(
            "INSERT INTO message_sources(tenant,account,message,evidence) VALUES(?,?,?,?) ON CONFLICT DO NOTHING",
            (actor.tenant, identifier, message_id, evidence),
        )

    def _thread_context(
        self,
        db: sqlite3.Connection,
        actor: Principal,
        identifier: str,
        message_id: str,
        *,
        source_key: str = "",
        model: str = "",
        analysis: str = "",
    ) -> None:
        row = _query_row(
            db,
            "SELECT * FROM messages WHERE tenant=? AND account=? AND id=?",
            (actor.tenant, identifier, message_id),
        )
        if row is None:
            raise MailError("Message unavailable")
        message = self._mail(actor, identifier, row)
        self._thread_binding(
            db,
            actor,
            identifier,
            message_id,
            "message",
            message.message_id,
            message.thread_id or message.message_id,
            message.subject,
            message.date,
        )
        updates = {
            name: value
            for name, value in (
                ("source_key", source_key[:2048]),
                ("model", model[:128]),
                ("analysis", analysis[:4096]),
            )
            if value
        }
        if not updates:
            return

        key = self._thread_key(actor, identifier, message.message_id)
        entry = _query_row(
            db,
            "SELECT summary FROM thread_entries WHERE tenant=? AND account=? AND message_key=?",
            (actor.tenant, identifier, key),
        )
        summary = ThreadSummary.model_validate_json(
            self.decrypt(
                actor.tenant,
                identifier,
                "thread:" + key,
                _column(_required_row(entry), "summary", str),
            )
        )
        summary = summary.model_copy(update=updates)
        db.execute(
            "UPDATE thread_entries SET summary=? WHERE tenant=? AND account=? AND message_key=?",
            (
                self.encrypt(
                    actor.tenant,
                    identifier,
                    "thread:" + key,
                    summary.model_dump_json().encode(),
                ),
                actor.tenant,
                identifier,
                key,
            ),
        )

    def record_analysis(
        self,
        actor: Principal,
        identifier: str,
        message_id: str,
        model: str,
        analysis: str,
    ) -> None:
        with self.database() as db:
            self._account(db, actor, identifier, "use")
            self._thread_context(
                db,
                actor,
                identifier,
                message_id,
                model=model,
                analysis=analysis,
            )

    def label(
        self,
        actor: Principal,
        identifier: str,
        message_id: str,
        label: str,
        right: Right = "edit",
    ) -> None:
        if len(label) > 128:
            raise MailError("Invalid label")
        with self.database() as db:
            self._account(db, actor, identifier, right)
            db.execute(
                "UPDATE messages SET label=? WHERE tenant=? AND account=? AND id=?",
                (label, actor.tenant, identifier, message_id),
            )
            self._audit(db, actor, identifier, "message_classified")

    def reply_decision(
        self,
        actor: Principal,
        account: str,
        pipeline: str,
        revision: str,
        message: str,
    ) -> dict[str, JsonValue] | None:
        with self.database() as db:
            self._account(db, actor, account, "read")
            row = _query_row(
                db,
                "SELECT id,content FROM reply_decisions WHERE tenant=? AND account=? AND pipeline=? AND revision=? AND message=?",
                (actor.tenant, account, pipeline, revision, message),
            )
            if row is None:
                return None
            from pydantic import TypeAdapter

            return TypeAdapter(dict[str, JsonValue]).validate_json(
                self.decrypt(
                    actor.tenant,
                    account,
                    "decision:" + _column(row, "id", str),
                    _column(row, "content", str),
                )
            )

    def record_reply_decision(
        self,
        actor: Principal,
        account: str,
        pipeline: str,
        revision: str,
        message: str,
        result: dict[str, JsonValue],
    ) -> dict[str, JsonValue]:
        """Pins the first completed choice to a source and deployed revision across replays."""
        identifier = hashlib.sha256(
            f"{actor.tenant}/{account}/{pipeline}/{revision}/{message}".encode()
        ).hexdigest()
        value = {**result, "decision_id": identifier}
        with self.database() as db:
            self._account(db, actor, account, "read")
            self._account(db, actor, account, "use")
            content = self.encrypt(
                actor.tenant,
                account,
                "decision:" + identifier,
                json.dumps(value, ensure_ascii=False).encode(),
            )
            db.execute(
                "INSERT INTO reply_decisions VALUES(?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                (
                    actor.tenant,
                    account,
                    pipeline,
                    revision,
                    message,
                    identifier,
                    content,
                ),
            )
            self._audit(db, actor, account, "reply_decided")
        stored = self.reply_decision(
            actor, account, pipeline, revision, message
        )
        if stored is None:
            raise MailError("Email decision unavailable")
        return stored

    def save_draft(
        self,
        actor: Principal,
        identifier: str,
        draft_id: str | None,
        revision: int | None,
        value: DraftInput,
        *,
        source_id: str | None = None,
        automatic: bool = False,
        source_reference: str | None = None,
    ) -> dict[str, JsonValue]:
        draft_id = draft_id or uuid.uuid4().hex
        with self.database() as db:
            self._account(db, actor, identifier, "use")
            if value.reply_source is not None:
                source = value.reply_source
                self._account(db, actor, source.account, "read")
                source_row = _query_row(
                    db,
                    "SELECT * FROM messages WHERE tenant=? AND account=? AND id=?",
                    (actor.tenant, source.account, source.message),
                )
                if source_row is None:
                    raise MailError("Message unavailable")
                original_message = self._mail(actor, source.account, source_row)
                value = DraftInput.model_validate(
                    {
                        **value.model_dump(),
                        "reply_to_message_id": original_message.message_id,
                        "references": original_message.references,
                    }
                )
            if _query_row(
                db,
                "SELECT 1 FROM drafts WHERE tenant=? AND id=? AND account<>? LIMIT 1",
                (actor.tenant, draft_id, identifier),
            ):
                raise MailError("CONFLICT")
            row = _query_row(
                db,
                "SELECT * FROM drafts WHERE tenant=? AND account=? AND id=?",
                (actor.tenant, identifier, draft_id),
            )
            reference = "GDR-" + draft_id.upper()
            if row:
                previous = DraftInput.model_validate_json(
                    self.decrypt(
                        actor.tenant,
                        identifier,
                        "draft:" + draft_id,
                        _column(row, "content", str),
                    )
                )
                reference = previous.reference or reference
            elif source_reference:
                if not re.fullmatch(r"GDR-[A-F0-9]{32}", source_reference):
                    raise MailError("Invalid source reference")
                reference = source_reference
            elif value.reference and value.reply_to_message_id:
                source = _query_row(
                    db,
                    "SELECT * FROM messages WHERE tenant=? AND account=? AND id=?",
                    (actor.tenant, identifier, value.reference[4:].lower()),
                )
                if (
                    source
                    and self._mail(actor, identifier, source).message_id
                    == value.reply_to_message_id
                ):
                    reference = "GDR-" + _column(source, "id", str).upper()
            delivery_id = (
                _column(row, "delivery_id", str)
                if row
                else f"<{uuid.uuid4().hex}@galadril.local>"
            )
            roots = re.findall(r"<[^<>\s]+>", value.references)
            binding = self._thread_binding(
                db,
                actor,
                identifier,
                draft_id,
                "draft",
                delivery_id,
                roots[0] if roots else value.reply_to_message_id or delivery_id,
                value.subject,
                parent=value.reply_to_message_id,
            )
            value = value.model_copy(update={"reference": reference, **binding})
            content = self.encrypt(
                actor.tenant,
                identifier,
                "draft:" + draft_id,
                value.model_dump_json().encode(),
            )
            if row:
                if _column(row, "revision", int) != revision or _column(
                    row, "status", str
                ) in {
                    "sending",
                    "sent",
                    "uncertain",
                }:
                    raise MailError("CONFLICT")
                db.execute(
                    "UPDATE drafts SET revision=revision+1,content=?,approved=NULL,status='draft' WHERE tenant=? AND account=? AND id=?",
                    (content, actor.tenant, identifier, draft_id),
                )
            else:
                if revision is not None:
                    raise MailError("CONFLICT")
                db.execute(
                    "INSERT INTO drafts(tenant,account,id,revision,content,status,delivery_id,source_id,automatic,created) VALUES(?,?,?,1,?,'draft',?,?,?,?)",
                    (
                        actor.tenant,
                        identifier,
                        draft_id,
                        content,
                        delivery_id,
                        source_id,
                        int(automatic),
                        int(time.time()),
                    ),
                )
            self._audit(db, actor, identifier, "draft_saved")
            row = _query_row(
                db,
                "SELECT * FROM drafts WHERE tenant=? AND account=? AND id=?",
                (actor.tenant, identifier, draft_id),
            )
            return self._draft(actor, identifier, _required_row(row))

    def proposal_status(
        self, actor: Principal, draft_id: str
    ) -> dict[str, JsonValue]:
        """Restore delivery state without returning the selected account or its credentials."""
        with self.database() as db:
            row = _query_row(
                db,
                "SELECT account,status FROM drafts WHERE tenant=? AND id=? LIMIT 1",
                (actor.tenant, draft_id),
            )
            if row is None:
                return {"status": "new"}
            self._account(db, actor, _column(row, "account", str), "read")
            return {"status": _column(row, "status", str)}

    def _draft(
        self,
        actor: Principal,
        identifier: str,
        row: sqlite3.Row,
        *,
        preview: bool = False,
    ) -> dict[str, JsonValue]:
        content = DraftInput.model_validate_json(
            self.decrypt(
                actor.tenant,
                identifier,
                "draft:" + _column(row, "id", str),
                _column(row, "content", str),
            )
        )
        if not content.reference:
            content = content.model_copy(
                update={"reference": "GDR-" + _column(row, "id", str).upper()}
            )
        if preview:
            content = content.model_copy(
                update={
                    "body": content.body[:4096],
                    "attachments": tuple(
                        item.model_copy(update={"content": ""})
                        for item in content.attachments
                    ),
                }
            )
        return {
            "id": _column(row, "id", str),
            "revision": _column(row, "revision", int),
            "status": _column(row, "status", str),
            "delivery_id": _column(row, "delivery_id", str),
            "automatic": bool(_column(row, "automatic", int)),
            "source_id": _nullable_column(row, "source_id", str),
            "content": content.model_dump(mode="json"),
        }

    def _index_threads(
        self, db: sqlite3.Connection, actor: Principal, identifier: str
    ) -> bool:
        """Backfills bounded batches without changing approved or delivered payloads."""
        for kind, table in (("message", "messages"), ("draft", "drafts")):
            pending = list(
                _query_rows(
                    db,
                    f"SELECT r.* FROM {table} r LEFT JOIN thread_records t ON t.tenant=r.tenant AND t.account=r.account AND t.kind=? AND t.record_id=r.id WHERE r.tenant=? AND r.account=? AND t.record_id IS NULL ORDER BY r.sequence LIMIT 25",
                    (kind, actor.tenant, identifier),
                )
            )
            for row in pending:
                if kind == "message":
                    message = self._mail(actor, identifier, row)
                    parents = re.findall(
                        r"<[^<>\s]+>", message.in_reply_to or message.references
                    )
                    binding = self._thread_binding(
                        db,
                        actor,
                        identifier,
                        _column(row, "id", str),
                        kind,
                        message.message_id,
                        message.thread_id or message.message_id,
                        message.subject,
                        message.date,
                        parents[-1] if parents else "",
                    )
                    content = (
                        message.model_copy(update=binding)
                        .model_dump_json()
                        .encode()
                    )
                    db.execute(
                        "UPDATE messages SET content=? WHERE tenant=? AND account=? AND id=?",
                        (
                            self.encrypt(
                                actor.tenant,
                                identifier,
                                "message:" + _column(row, "id", str),
                                content,
                            ),
                            actor.tenant,
                            identifier,
                            _column(row, "id", str),
                        ),
                    )
                else:
                    draft = DraftInput.model_validate_json(
                        self.decrypt(
                            actor.tenant,
                            identifier,
                            "draft:" + _column(row, "id", str),
                            _column(row, "content", str),
                        )
                    )
                    roots = re.findall(r"<[^<>\s]+>", draft.references)
                    self._thread_binding(
                        db,
                        actor,
                        identifier,
                        _column(row, "id", str),
                        kind,
                        _column(row, "delivery_id", str),
                        roots[0]
                        if roots
                        else draft.reply_to_message_id
                        or _column(row, "delivery_id", str),
                        draft.subject,
                        parent=draft.reply_to_message_id,
                    )
            if len(pending) == 25:
                return False
        return True

    def thread(
        self, actor: Principal, identifier: str, message_id: str
    ) -> dict[str, JsonValue]:
        with self.database() as db:
            self._account(db, actor, identifier, "read")
            selected = _query_row(
                db,
                "SELECT * FROM messages WHERE tenant=? AND account=? AND id=?",
                (actor.tenant, identifier, message_id),
            )
            if selected is None:
                raise MailError("Message unavailable")
            complete = self._index_threads(db, actor, identifier)
            message = self._mail(actor, identifier, selected)
            parents = re.findall(
                r"<[^<>\s]+>", message.in_reply_to or message.references
            )
            self._thread_binding(
                db,
                actor,
                identifier,
                message_id,
                "message",
                message.message_id,
                message.thread_id or message.message_id,
                message.subject,
                message.date,
                parents[-1] if parents else "",
            )
            key = self._thread_key(actor, identifier, message.message_id)
            root = _required_row(
                _query_row(
                    db,
                    "SELECT root_key,summary FROM thread_entries WHERE tenant=? AND account=? AND message_key=?",
                    (actor.tenant, identifier, key),
                )
            )
            root_summary = ThreadSummary.model_validate_json(
                self.decrypt(
                    actor.tenant,
                    identifier,
                    "thread:" + key,
                    _column(root, "summary", str),
                )
            )
            rows = list(
                _query_rows(
                    db,
                    """
                    SELECT e.*,m.ingested,d.status AS delivery_status,s.evidence,
                        EXISTS (SELECT 1 FROM thread_records t
                            WHERE t.tenant=e.tenant AND t.account=e.account
                                AND t.message_key=e.message_key AND t.kind='message'
                                AND t.record_id<>e.message_record) AS ambiguous_source
                    FROM thread_entries e
                    LEFT JOIN messages m ON m.tenant=e.tenant AND m.account=e.account AND m.id=e.message_record
                    LEFT JOIN drafts d ON d.tenant=e.tenant AND d.account=e.account AND d.id=e.draft_record
                    LEFT JOIN message_sources s ON s.tenant=m.tenant AND s.account=m.account AND s.message=m.id
                    WHERE e.tenant=? AND e.account=? AND e.root_key=? ORDER BY e.number LIMIT 129
                    """,
                    (actor.tenant, identifier, _column(root, "root_key", str)),
                )
            )
            output: list[tuple[float, int, JsonValue]] = []
            for row in rows[:128]:
                summary = ThreadSummary.model_validate_json(
                    self.decrypt(
                        actor.tenant,
                        identifier,
                        "thread:" + _column(row, "message_key", str),
                        _column(row, "summary", str),
                    )
                )
                number = _column(row, "number", int)
                received = _nullable_column(row, "message_record", str)
                source_key = self._thread_source_key(
                    actor, identifier, row, summary, received
                )
                output.append(
                    (
                        _message_time(summary.date),
                        number,
                        {
                            **summary.model_dump(mode="json"),
                            "number": number,
                            "reference": f"{summary.root}/{number}",
                            "source_key": source_key,
                            "received_id": received,
                            "draft_id": _nullable_column(
                                row, "draft_record", str
                            ),
                            "ingested": bool(
                                _nullable_column(row, "ingested", int)
                            ),
                            "status": _nullable_column(
                                row, "delivery_status", str
                            )
                            or "received",
                        },
                    )
                )
            output.sort()
            return {
                "thread_id": root_summary.root,
                "messages": [entry for _timestamp, _number, entry in output],
                "truncated": len(rows) > 128,
                "indexed_complete": complete,
            }

    def _thread_source_key(
        self,
        actor: Principal,
        account: str,
        row: sqlite3.Row,
        summary: ThreadSummary,
        occurrence: str | None,
    ) -> str:
        if occurrence is None or _nullable_column(row, "ingested", int) != 1:
            return ""
        if (evidence := _nullable_column(row, "evidence", str)) is not None:
            return MailIngestionSource.model_validate_json(
                self.decrypt(
                    actor.tenant,
                    account,
                    "message-source:" + occurrence,
                    evidence,
                )
            ).key

        # A legacy shared entry could have recorded a different occurrence's
        # key. Keep historical links only when the association is unambiguous.
        return (
            "" if _column(row, "ambiguous_source", int) else summary.source_key
        )

    def draft_page(
        self, actor: Principal, identifier: str, *, before: int = 0
    ) -> dict[str, JsonValue]:
        with self.database() as db:
            self._account(db, actor, identifier, "read")
            rows = list(
                _query_rows(
                    db,
                    "SELECT * FROM drafts WHERE tenant=? AND account=? AND (?=0 OR sequence<?) ORDER BY sequence DESC LIMIT 25",
                    (actor.tenant, identifier, before, before),
                )
            )
            return {
                "items": [
                    self._draft(actor, identifier, row, preview=True)
                    for row in rows
                ],
                "next_before": rows[-1]["sequence"] if len(rows) == 25 else 0,
            }

    def drafts(
        self, actor: Principal, identifier: str
    ) -> list[dict[str, JsonValue]]:
        with self.database() as db:
            self._account(db, actor, identifier, "read")
            return [
                self._draft(actor, identifier, row, preview=True)
                for row in _query_rows(
                    db,
                    "SELECT * FROM drafts WHERE tenant=? AND account=? ORDER BY sequence DESC LIMIT 25",
                    (actor.tenant, identifier),
                )
            ]

    def draft(
        self,
        actor: Principal,
        identifier: str,
        draft_id: str,
        right: Right = "read",
    ) -> dict[str, JsonValue]:
        with self.database() as db:
            self._account(db, actor, identifier, right)
            row = _query_row(
                db,
                "SELECT * FROM drafts WHERE tenant=? AND account=? AND id=?",
                (actor.tenant, identifier, draft_id),
            )
            if row is None:
                raise MailError("Draft unavailable")
            return self._draft(actor, identifier, row)

    def approve(
        self, actor: Principal, identifier: str, draft_id: str, revision: int
    ) -> None:
        with self.database() as db:
            self._account(db, actor, identifier, "approve")
            result = db.execute(
                "UPDATE drafts SET approved=revision,status='approved' WHERE tenant=? AND account=? AND id=? AND revision=? AND status IN ('draft','approved')",
                (actor.tenant, identifier, draft_id, revision),
            )
            if result.rowcount != 1:
                raise MailError("CONFLICT")
            self._audit(db, actor, identifier, "draft_approved")

    def claim_send(
        self, actor: Principal, identifier: str, draft_id: str, revision: int
    ) -> DraftInput:
        with self.database() as db:
            account = self._account(db, actor, identifier, "send")
            if not ConnectionInput.model_validate_json(
                _column(account, "config", str)
            ).enabled:
                raise MailError("Connection is disabled")
            row = _query_row(
                db,
                "SELECT * FROM drafts WHERE tenant=? AND account=? AND id=? AND revision=? AND approved=revision AND status='approved'",
                (actor.tenant, identifier, draft_id, revision),
            )
            if row is None:
                raise MailError(
                    "Draft requires approval or delivery reconciliation"
                )
            content = DraftInput.model_validate_json(
                self.decrypt(
                    actor.tenant,
                    identifier,
                    "draft:" + draft_id,
                    _column(row, "content", str),
                )
            )
            if content.reply_source is not None:
                self._account(db, actor, content.reply_source.account, "read")
                if (
                    _query_row(
                        db,
                        "SELECT 1 FROM messages WHERE tenant=? AND account=? AND id=?",
                        (
                            actor.tenant,
                            content.reply_source.account,
                            content.reply_source.message,
                        ),
                    )
                    is None
                ):
                    raise MailError("Message unavailable")
            # The claim commits before SMTP; a process crash leaves a non-retryable state.
            db.execute(
                "UPDATE drafts SET status='sending' WHERE tenant=? AND account=? AND id=?",
                (actor.tenant, identifier, draft_id),
            )
            self._audit(db, actor, identifier, "send_claimed")
            return content.model_copy(
                update={
                    "reference": content.reference or "GDR-" + draft_id.upper()
                }
            )

    def finish_send(
        self, actor: Principal, identifier: str, draft_id: str, success: bool
    ) -> None:
        with self.database() as db:
            self._account(db, actor, identifier, "send")
            db.execute(
                "UPDATE drafts SET status=? WHERE tenant=? AND account=? AND id=? AND status='sending'",
                (
                    "sent" if success else "uncertain",
                    actor.tenant,
                    identifier,
                    draft_id,
                ),
            )
            self._audit(
                db, actor, identifier, "sent" if success else "send_uncertain"
            )

    def sending_status(
        self,
        actor: Principal,
        identifier: str,
        status: Literal["not_checked", "verified", "authentication_failed"],
        right: Right = "use",
    ) -> None:
        """Keep SMTP observations independent of successful IMAP collection."""
        with self.database() as db:
            self._account(db, actor, identifier, right)
            db.execute(
                "UPDATE accounts SET sending_status=? WHERE tenant=? AND id=?",
                (status, actor.tenant, identifier),
            )

    def profile(
        self, actor: Principal, identifier: str
    ) -> ResponseProfile | None:
        with self.database() as db:
            row = self._account(db, actor, identifier, "use")
            return self._read_profile(actor, identifier, row)

    def _read_profile(
        self, actor: Principal, identifier: str, account: sqlite3.Row
    ) -> ResponseProfile | None:
        """Decodes an account's policy inside its existing tenant scope."""
        encoded = _nullable_column(account, "profile", str)
        if not encoded:
            return None
        return ResponseProfile.model_validate_json(
            self.decrypt(actor.tenant, identifier, "profile", encoded)
        )

    def pipeline_actor(
        self,
        tenant: str,
        identifier: str,
        message_id: str,
        pipeline: str,
        revision: str,
        *,
        require_binding: bool = True,
    ) -> Principal:
        """A pipeline obtains only the owner's explicitly bound, already ingested message."""
        with self.database() as db:
            row = _query_row(
                db,
                "SELECT owner FROM accounts WHERE tenant=? AND id=?",
                (tenant, identifier),
            )
            if row is None:
                raise MailError("Pipeline email binding unavailable")
            actor = Principal(tenant=tenant, user=_column(row, "owner", str))
            account = self._account(db, actor, identifier, "use")
            config = ConnectionInput.model_validate_json(
                _column(account, "config", str)
            )
            profile = self._read_profile(actor, identifier, account)
            message = _query_row(
                db,
                "SELECT ingested FROM messages WHERE tenant=? AND account=? AND id=?",
                (tenant, identifier, message_id),
            )
            if (
                not config.enabled
                or message is None
                or (
                    require_binding
                    and (
                        profile is None
                        or profile.pipeline is None
                        or profile.pipeline.pipeline_id != pipeline
                        or profile.pipeline.revision_id != revision
                        or _column(message, "ingested", int) != 1
                    )
                )
            ):
                raise MailError("Pipeline email binding unavailable")
            return actor

    def save_profile(
        self, actor: Principal, identifier: str, value: ResponseProfile
    ) -> None:
        with self.database() as db:
            self._account(db, actor, identifier, "edit")
            if (
                value.pipeline is not None
                and _column(
                    self._account(db, actor, identifier, "use"), "owner", str
                )
                != actor.user
            ):
                raise MailError("Only the account owner can bind a pipeline")
            if value.mode == "automatic":
                self._account(db, actor, identifier, "automate")
                if not value.allowed_senders:
                    raise MailError(
                        "Automatic replies require explicitly allowed senders"
                    )
            db.execute(
                "UPDATE accounts SET profile=? WHERE tenant=? AND id=?",
                (
                    self.encrypt(
                        actor.tenant,
                        identifier,
                        "profile",
                        value.model_dump_json().encode(),
                    ),
                    actor.tenant,
                    identifier,
                ),
            )
            self._audit(db, actor, identifier, "profile_updated")

    def workers(self) -> list[tuple[Principal, str, ConnectionInput]]:
        with self.database() as db:
            return [
                (
                    Principal(
                        tenant=_column(row, "tenant", str),
                        user=_column(row, "owner", str),
                    ),
                    _column(row, "id", str),
                    ConnectionInput.model_validate_json(
                        _column(row, "config", str)
                    ),
                )
                for row in _query_rows(
                    db,
                    "SELECT tenant,id,owner,config FROM accounts WHERE COALESCE(json_extract(config,'$.imap_host'),'') != '' ORDER BY last_sync LIMIT 1000",
                )
            ]

    def sync_status(
        self, actor: Principal, identifier: str, status: str
    ) -> None:
        with self.database() as db:
            self._account(db, actor, identifier, "use")
            db.execute(
                "UPDATE accounts SET last_sync=?,sync_status=? WHERE tenant=? AND id=?",
                (int(time.time()), status, actor.tenant, identifier),
            )

    def rotate(
        self, actor: Principal, identifier: str, credentials: Credentials
    ) -> None:
        with self.database() as db:
            self._account(db, actor, identifier, "use")
            db.execute(
                "UPDATE accounts SET secrets=? WHERE tenant=? AND id=?",
                (
                    self._credentials(actor, identifier, credentials),
                    actor.tenant,
                    identifier,
                ),
            )

    def pending(
        self, actor: Principal, identifier: str
    ) -> list[tuple[str, MailMessage]]:
        with self.database() as db:
            self._account(db, actor, identifier, "use")
            return [
                (_column(row, "id", str), self._mail(actor, identifier, row))
                for row in _query_rows(
                    db,
                    "SELECT * FROM messages WHERE tenant=? AND account=? AND processed=0 ORDER BY sequence LIMIT 25",
                    (actor.tenant, identifier),
                )
            ]

    def processed(
        self, actor: Principal, identifier: str, message_id: str
    ) -> None:
        with self.database() as db:
            self._account(db, actor, identifier, "use")
            db.execute(
                "UPDATE messages SET processed=1 WHERE tenant=? AND account=? AND id=?",
                (actor.tenant, identifier, message_id),
            )

    def approve_automatic(
        self,
        actor: Principal,
        identifier: str,
        draft_id: str,
        source: MailMessage,
        *,
        policy: ResponseProfile | None = None,
        source_account: str | None = None,
    ) -> None:
        with self.database() as db:
            row = self._account(db, actor, identifier, "automate")
            if _column(row, "owner", str) != actor.user:
                raise MailError("FORBIDDEN")
            profile = policy or self._read_profile(actor, identifier, row)
            if profile is None:
                raise MailError("FORBIDDEN")
            draft = _query_row(
                db,
                "SELECT * FROM drafts WHERE tenant=? AND account=? AND id=? AND status='draft' AND automatic=1",
                (actor.tenant, identifier, draft_id),
            )
            if draft is None:
                raise MailError("Automatic reply unavailable")
            content = DraftInput.model_validate_json(
                self.decrypt(
                    actor.tenant,
                    identifier,
                    "draft:" + draft_id,
                    _column(draft, "content", str),
                )
            )
            config = ConnectionInput.model_validate_json(
                _column(row, "config", str)
            )
            incoming = config
            if source_account is not None:
                incoming = ConnectionInput.model_validate_json(
                    _column(
                        self._account(db, actor, source_account, "use"),
                        "config",
                        str,
                    )
                )
            if (
                profile.mode != "automatic"
                or not source.reply_allowed
                or source.sender not in profile.allowed_senders
                or source.sender.casefold() == config.address.casefold()
                or incoming.address.casefold()
                not in {item.casefold() for item in source.recipients}
                or content.to != (source.sender,)
                or content.cc
                or content.bcc
                or contains_contact_address(content.body)
                or content.attachments
                or content.reply_to_message_id != source.message_id
            ):
                raise MailError("Automatic reply requires human approval")
            used = _query_number(
                db,
                "SELECT count(*) FROM drafts WHERE tenant=? AND account=? AND automatic=1 AND status IN ('approved','sending','sent','uncertain') AND created>=?",
                (actor.tenant, identifier, int(time.time()) - 86400),
            )
            if used >= profile.daily_limit:
                raise MailError("Automatic reply daily limit reached")
            thread = hashlib.sha256(
                (
                    identifier + "\0" + (source.thread_id or source.message_id)
                ).encode()
            ).hexdigest()
            sender = hashlib.sha256(
                (identifier + "\0" + source.sender.casefold()).encode()
            ).hexdigest()
            if profile.sender_daily_limit is not None:
                count = _query_number(
                    db,
                    "SELECT count(*) FROM auto_actions a JOIN drafts d ON d.tenant=a.tenant AND d.account=a.account AND d.id=a.draft WHERE a.tenant=? AND a.account=? AND a.sender=? AND a.created>=? AND d.status IN ('approved','sending','sent','uncertain')",
                    (
                        actor.tenant,
                        identifier,
                        sender,
                        int(time.time()) - 86400,
                    ),
                )
                if count >= profile.sender_daily_limit:
                    raise MailError("Configured sender reply limit reached")
            if profile.one_reply_per_thread and _query_row(
                db,
                "SELECT 1 FROM auto_actions a JOIN drafts d ON d.tenant=a.tenant AND d.account=a.account AND d.id=a.draft WHERE a.tenant=? AND a.account=? AND a.thread=? AND d.status IN ('approved','sending','sent','uncertain') LIMIT 1",
                (actor.tenant, identifier, thread),
            ):
                raise MailError(
                    "This conversation already has an automatic acknowledgment"
                )
            db.execute(
                "INSERT INTO auto_actions VALUES(?,?,?,?,?,?) ON CONFLICT(tenant,account,draft) DO UPDATE SET thread=excluded.thread,sender=excluded.sender,created=excluded.created",
                (
                    actor.tenant,
                    identifier,
                    draft_id,
                    thread,
                    sender,
                    int(time.time()),
                ),
            )
            db.execute(
                "UPDATE drafts SET status='approved',approved=revision WHERE tenant=? AND account=? AND id=?",
                (actor.tenant, identifier, draft_id),
            )
            self._audit(db, actor, identifier, "automatic_reply_authorized")

    def response_draft(
        self, actor: Principal, identifier: str, source_id: str
    ) -> dict[str, JsonValue] | None:
        """Retries reuse one source-bound draft instead of regenerating or resending it."""
        with self.database() as db:
            self._account(db, actor, identifier, "use")
            row = _query_row(
                db,
                "SELECT * FROM drafts WHERE tenant=? AND account=? AND source_id=?",
                (actor.tenant, identifier, source_id),
            )
            return (
                self._draft(actor, identifier, row) if row is not None else None
            )

    def has_response(
        self, actor: Principal, identifier: str, source_id: str
    ) -> bool:
        with self.database() as db:
            self._account(db, actor, identifier, "use")
            return (
                _query_row(
                    db,
                    "SELECT 1 FROM drafts WHERE tenant=? AND account=? AND source_id=?",
                    (actor.tenant, identifier, source_id),
                )
                is not None
            )

    def audit(
        self, actor: Principal, identifier: str
    ) -> list[dict[str, JsonValue]]:
        with self.database() as db:
            self._account(db, actor, identifier, "share")
            return [
                {
                    "actor": _column(row, "actor", str),
                    "action": _column(row, "action", str),
                    "created": _column(row, "created", int),
                }
                for row in _query_rows(
                    db,
                    "SELECT actor,action,created FROM audit WHERE tenant=? AND account=? ORDER BY sequence DESC LIMIT 100",
                    (actor.tenant, identifier),
                )
            ]
