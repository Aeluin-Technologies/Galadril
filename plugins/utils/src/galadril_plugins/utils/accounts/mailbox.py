"""Lossless mapping between a mailbox and its authorized GOL representation."""

from dataclasses import dataclass
from uuid import UUID

from galadril_plugin_sdk.instances import InstanceBody, VaultReference
from galadril_plugins.utils.models import ConnectionInput
from pydantic import JsonValue, TypeAdapter

_FIELDS = TypeAdapter(dict[str, JsonValue])


@dataclass(frozen=True, slots=True, repr=False)
class Mailbox:
    """One password-backed account. The login identity stays in the vault."""

    identifier: UUID
    config: ConnectionInput
    credential: VaultReference

    def body(self) -> InstanceBody:
        """Encode all defaults, including exact decimal GOL integers."""
        fields = _FIELDS.validate_json(self.config.model_dump_json())
        for name in ("imap_port", "smtp_port", "poll_seconds"):
            fields[name] = str(fields[name])
        fields.update(
            account_id=self.identifier.hex,
            auth="password",
            credential_reference=self.credential.reference,
            credential_revision=str(self.credential.revision),
        )
        return InstanceBody(fields=fields)

    @classmethod
    def parse(cls, identifier: UUID, body: InstanceBody) -> "Mailbox":
        """Reject foreign account keys, malformed values and lossy conversions."""
        fields = body.fields.copy()
        reference = fields.pop("credential_reference", None)
        revision = fields.pop("credential_revision", None)
        if (
            identifier.int == 0
            or fields.pop("account_id", None) != identifier.hex
            or fields.pop("auth", None) != "password"
            or not isinstance(reference, str)
            or not isinstance(revision, str)
            or not revision.isdecimal()
            or len(revision) > 19
        ):
            raise ValueError("Invalid mailbox binding")
        for name in ("imap_port", "smtp_port", "poll_seconds"):
            value = fields.get(name)
            if (
                not isinstance(value, str)
                or not value.isdecimal()
                or len(value) > 5
            ):
                raise ValueError("Invalid mailbox number")
            fields[name] = int(value)
        account = cls(
            identifier,
            ConnectionInput.model_validate_json(
                _FIELDS.dump_json(fields), strict=True
            ),
            VaultReference(reference=reference, revision=int(revision)),
        )
        if account.body() != body:
            raise ValueError("Unexpected mailbox representation")
        return account
