"""Closed wire contracts for declarative mailbox configuration."""

from typing import Annotated, Literal

from galadril_plugins.utils.accounts.discovery import (
    DiscoveryResult,
    normalize_domain,
)
from galadril_plugins.utils.models import (
    ConnectionInput,
    Contract,
    Credentials,
    PasswordReplacement,
    Right,
    SmtpPort,
    validate_address,
)
from pydantic import (
    ConfigDict,
    Field,
    JsonValue,
    SecretStr,
    TypeAdapter,
    field_validator,
)

type SettingsRight = Literal["view", "use", "edit", "delete", "reveal"]
_ID = TypeAdapter(Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")])
_RIGHTS = TypeAdapter(list[Right])
_REVISION = TypeAdapter(Annotated[int, Field(ge=1, strict=True)])
_STATUS = TypeAdapter(str)
_TIMESTAMP = TypeAdapter(int)


class SettingsInput(Contract):
    """Only listed fields and their precise JSON types cross the UI boundary."""

    model_config = ConfigDict(strict=True)


class SettingsAccounts(SettingsInput):
    operation: Literal["settings_accounts"]


class SettingsDiscover(SettingsInput):
    operation: Literal["settings_discover"]
    address: str = Field(max_length=320)

    @field_validator("address")
    @classmethod
    def public_discovery_address(cls, value: str) -> str:
        address = validate_address(value)
        normalize_domain(address)
        return address


class IncomingServer(SettingsInput):
    imap_host: str = Field(min_length=1, max_length=253)

    @field_validator("imap_host")
    @classmethod
    def hostname(cls, value: str) -> str:
        if "@" in value:
            raise ValueError("Mail servers require a hostname")
        return normalize_domain(value)


class ServerFields(IncomingServer):
    smtp_host: str = Field(default="", max_length=253)
    smtp_port: SmtpPort = 465

    @field_validator("smtp_host")
    @classmethod
    def optional_hostname(cls, value: str) -> str:
        return cls.hostname(value) if value else ""


class SettingsValidate(ServerFields):
    operation: Literal["settings_validate"]


class CollectionFields(SettingsInput):
    folders: str = Field(default="INBOX", min_length=1, max_length=2080)
    enabled: bool = True
    poll_seconds: int = Field(default=120, ge=60, le=86400)
    ingest: bool = False
    ingest_historical: bool = False

    def collection_folders(self) -> tuple[str, ...]:
        """Parse the display list for validation by the mailbox aggregate."""
        return tuple(folder.strip() for folder in self.folders.split(","))

    def initial_sync(self) -> Literal["new", "all"]:
        return "all" if self.ingest_historical else "new"


class SettingsCreate(ServerFields, CollectionFields):
    operation: Literal["settings_create"]
    name: str = Field(min_length=1, max_length=128)
    address: str = Field(max_length=320)
    username: str = Field(min_length=1, max_length=320, repr=False)
    password: SecretStr = Field(min_length=1, max_length=8192)

    def connection(self) -> ConnectionInput:
        return ConnectionInput(
            name=self.name,
            address=self.address,
            imap_host=self.imap_host,
            smtp_host=self.smtp_host,
            smtp_port=self.smtp_port,
            folders=self.collection_folders(),
            enabled=self.enabled,
            poll_seconds=self.poll_seconds,
            ingest=self.ingest,
            initial_sync=self.initial_sync(),
        )

    def credentials(self) -> Credentials:
        return Credentials(username=self.username, password=self.password)


class AccountFields(SettingsInput):
    account: str = Field(pattern=r"^[a-f0-9]{32}$")


class VersionedAccount(AccountFields):
    account_revision: int = Field(ge=1)


class SettingsDelete(VersionedAccount):
    operation: Literal["settings_delete"]


class SettingsAccountOperation(AccountFields):
    operation: Literal[
        "settings_account_grants",
        "settings_reveal_login",
        "settings_sync",
        "settings_test",
    ]


class SettingsGrant(AccountFields):
    operation: Literal["settings_grant"]
    target_user: str = Field(min_length=1, max_length=256)
    rights: list[SettingsRight] = Field(default_factory=list, max_length=5)


class SettingsServers(VersionedAccount, ServerFields):
    operation: Literal["settings_update_servers"]
    username: str = Field(min_length=1, max_length=320, repr=False)
    password: SecretStr = Field(min_length=1, max_length=8192)

    def credentials(self) -> Credentials:
        return Credentials(username=self.username, password=self.password)


class SettingsCollection(VersionedAccount, CollectionFields):
    operation: Literal["settings_update_collection"]


class SettingsIdentity(VersionedAccount):
    operation: Literal["settings_update_identity"]
    name: str = Field(min_length=1, max_length=128)
    sender_name: str | None = Field(default=None, max_length=128)


class SettingsRotate(VersionedAccount, IncomingServer):
    operation: Literal["settings_rotate"]
    password: SecretStr = Field(min_length=1, max_length=8192)

    def replacement(self) -> PasswordReplacement:
        return PasswordReplacement(password=self.password)


type SettingsOperation = Annotated[
    SettingsAccounts
    | SettingsDiscover
    | SettingsValidate
    | SettingsCreate
    | SettingsAccountOperation
    | SettingsGrant
    | SettingsDelete
    | SettingsServers
    | SettingsCollection
    | SettingsIdentity
    | SettingsRotate,
    Field(discriminator="operation"),
]

SETTINGS_OPERATION = TypeAdapter(SettingsOperation)


def account_view(record: dict[str, JsonValue]) -> dict[str, JsonValue]:
    """Project only the metadata presentable in a configuration table."""
    identifier = _ID.validate_python(record["id"])
    rights = _RIGHTS.validate_python(record["rights"])
    config = ConnectionInput.model_validate(record["config"])
    return {
        "id": identifier,
        "account": identifier,
        "account_revision": _REVISION.validate_python(record["revision"]),
        "name": config.name,
        "sender_name": config.sender_name,
        "address": config.address,
        "imap_host": config.imap_host,
        "smtp_host": config.smtp_host,
        "smtp_port": config.smtp_port,
        "folders": ", ".join(config.folders),
        "poll_seconds": config.poll_seconds,
        "enabled": config.enabled,
        "ingest": config.ingest,
        "ingest_historical": config.initial_sync == "all",
        "can_edit": "edit" in rights,
        "can_delete": "delete" in rights,
        "can_grant": record.get("can_manage_access") is True,
        "can_use": "use" in rights,
        "can_reveal": "reveal" in rights,
        "sync_status": _STATUS.validate_python(record["sync_status"]),
        "last_sync": _TIMESTAMP.validate_python(record["last_sync"]),
    }


def discovery_view(candidate: DiscoveryResult) -> dict[str, JsonValue]:
    """Present validated suggestions as inert values for the wizard."""
    result: dict[str, JsonValue] = {
        "imap_status": candidate.imap_status,
        "smtp_status": candidate.smtp_status,
    }
    if candidate.imap:
        result["imap_host"] = candidate.imap[0].host
    if candidate.smtp:
        result["smtp_host"] = candidate.smtp[0].host
        result["smtp_port"] = candidate.smtp[0].port
    return result
