"""Recover finalized secondary uploads until the primary receipt is committed."""

import hashlib
import json
from dataclasses import dataclass

from galadril_plugin_runtime.ingestion import IngestionSettings
from galadril_plugin_sdk.resources import SecondaryResource
from galadril_plugins.utils.models import Principal
from galadril_plugins.utils.store import MailError, MailStore, read_stored_value


def destination(settings: IngestionSettings) -> str:
    """Bind the checkpoint to the authenticated recipient of the upload."""
    scope = [
        settings.authentication,
        settings.gateway_url,
        settings.tenant_id,
        settings.subject,
        settings.group_id,
    ]
    return hashlib.sha256(json.dumps(scope).encode()).hexdigest()


@dataclass(frozen=True, slots=True, repr=False)
class AttachmentCheckpoint:
    """Store only authenticated receipts for still-pending occurrences."""

    store: MailStore
    actor: Principal
    account: str
    occurrence: str
    ordinal: int
    destination: str

    @property
    def _purpose(self) -> str:
        return f"attachment:{self.occurrence}:{self.ordinal}:{self.destination}"

    @property
    def _key(self) -> tuple[str, str, str, int]:
        return self.actor.tenant, self.account, self.occurrence, self.ordinal

    def load(self) -> SecondaryResource | None:
        """Read only for the current actor, occurrence, ordinal and destination."""
        with self.store.account_database(self.actor, self.account, "use") as db:
            sealed = read_stored_value(
                db,
                """SELECT receipt FROM pending_attachments
                   WHERE tenant=? AND account=? AND message=? AND ordinal=?""",
                self._key,
                str,
            )
            if sealed is None:
                return None
            raw = self.store.decrypt(
                self.actor.tenant, self.account, self._purpose, sealed
            )
            return SecondaryResource.model_validate_json(raw)

    def save(self, receipt: SecondaryResource) -> None:
        """Persist the first finalized object before processing the next one.

        Raises:
            MailError: A competing writer has already delivered this object.
        """
        with self.store.account_database(self.actor, self.account, "use") as db:
            sealed = self.store.encrypt(
                self.actor.tenant,
                self.account,
                self._purpose,
                receipt.model_dump_json().encode(),
            )
            result = db.execute(
                """INSERT INTO pending_attachments
                   SELECT tenant,account,id,?,? FROM messages
                   WHERE tenant=? AND account=? AND id=? AND ingested=0
                   ON CONFLICT DO NOTHING""",
                (
                    self.ordinal,
                    sealed,
                    self.actor.tenant,
                    self.account,
                    self.occurrence,
                ),
            )
            if result.rowcount != 1:
                raise MailError("Concurrent mail delivery")
