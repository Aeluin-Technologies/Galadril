"""Explicitly deployed mail service; model calls never acquire secret authority."""

from __future__ import annotations

import asyncio
import base64
import fcntl
import hashlib
import hmac
import json
import time
from collections.abc import AsyncGenerator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from galadril_plugin_runtime.ingestion import IngestionClient, IngestionSettings
from galadril_plugin_sdk.resources import ResourceLinks, SecondaryResource
from galadril_plugins.utils.autoconfig import AutoConfiguration
from galadril_plugins.utils.contacts import (
    Contact,
    ContactPage,
    ZimbraDirectory,
)
from galadril_plugins.utils.discovery import (
    Discovery,
    DiscoveryError,
    DNSResolver,
    normalize_domain,
)
from galadril_plugins.utils.mime import compose_reply
from galadril_plugins.utils.models import (
    DEFAULT_SIGNATURE,
    Attachment,
    ConnectionInput,
    Contract,
    Credentials,
    DeployedMailPipeline,
    DraftInput,
    EmailContextOptions,
    MailIngestionSource,
    MailMessage,
    PasswordReplacement,
    PipelineBinding,
    PipelineMailPolicy,
    Principal,
    ReplyComposition,
    ReplyDecisionOptions,
    ReplySource,
    ResponseProfile,
    Right,
    SmtpPort,
    contains_contact_address,
    validate_address,
)
from galadril_plugins.utils.oauth import OAuthBroker, OAuthClient
from galadril_plugins.utils.settings import (
    SETTINGS_OPERATION,
    ServerFields,
    SettingsAccountOperation,
    SettingsAccounts,
    SettingsCollection,
    SettingsCreate,
    SettingsDelete,
    SettingsDiscover,
    SettingsGrant,
    SettingsIdentity,
    SettingsOperation,
    SettingsRotate,
    SettingsServers,
    SettingsValidate,
    account_view,
    discovery_view,
)
from galadril_plugins.utils.store import MailError, MailStore
from galadril_plugins.utils.tracking import OpenTracking
from galadril_plugins.utils.transport import (
    MailTransport,
    SmtpAuthenticationError,
)
from opentelemetry import metrics, trace
from pydantic import (
    BaseModel,
    Field,
    JsonValue,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)
from structlog.stdlib import get_logger

logger = get_logger(__name__)
_OPERATIONS = metrics.get_meter("galadril.plugins.utils").create_counter(
    "utils.email.operations"
)
_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])
_JSON_OBJECTS = TypeAdapter(list[dict[str, JsonValue]])
_MAILBOX_RIGHTS = TypeAdapter(list[Right])


def _json_object(model: BaseModel) -> dict[str, JsonValue]:
    return _JSON_OBJECT.validate_python(model.model_dump(mode="json"))


class ServerSettings(Contract):
    imap_host: str = Field(default="", max_length=253)
    smtp_host: str = Field(default="", max_length=253)
    smtp_port: SmtpPort = 465

    @field_validator("imap_host", "smtp_host")
    @classmethod
    def hostname(cls, value: str) -> str:
        if "@" in value:
            raise ValueError("Mail servers require a hostname")
        return normalize_domain(value) if value else ""


type OperationName = Literal[
    "accounts",
    "resource_options",
    "contacts",
    "create",
    "update",
    "delete",
    "reveal",
    "grant",
    "grants",
    "messages",
    "message",
    "thread",
    "attachment",
    "drafts",
    "drafts_page",
    "draft",
    "save_draft",
    "approve",
    "send",
    "generate",
    "profile",
    "save_profile",
    "sync",
    "test",
    "label",
    "audit",
    "consent_begin",
    "consent_complete",
    "consent_providers",
    "discover",
    "validate_servers",
    "tracking_status",
    "proposal_status",
    "opens",
]


@dataclass(frozen=True, slots=True)
class _OperationAccess:
    section: Literal[
        "actor", "enrollment", "history", "administration", "workflow"
    ]
    right: Right | None = None
    delegated: bool = False


_OPERATION_ACCESS: Mapping[OperationName, _OperationAccess] = {
    "resource_options": _OperationAccess("actor"),
    "accounts": _OperationAccess("actor", delegated=True),
    "contacts": _OperationAccess("actor", delegated=True),
    "proposal_status": _OperationAccess("actor", delegated=True),
    "tracking_status": _OperationAccess("actor"),
    "create": _OperationAccess("enrollment"),
    "discover": _OperationAccess("enrollment"),
    "validate_servers": _OperationAccess("enrollment"),
    "consent_begin": _OperationAccess("enrollment"),
    "consent_complete": _OperationAccess("enrollment"),
    "consent_providers": _OperationAccess("enrollment"),
    "opens": _OperationAccess("history", "read"),
    "messages": _OperationAccess("history", "read", delegated=True),
    "message": _OperationAccess("history", "read", delegated=True),
    "thread": _OperationAccess("history", "read", delegated=True),
    "attachment": _OperationAccess("history", "read", delegated=True),
    "drafts": _OperationAccess("history", "read", delegated=True),
    "drafts_page": _OperationAccess("history", "read"),
    "draft": _OperationAccess("history", "read", delegated=True),
    "profile": _OperationAccess("history", "use"),
    "update": _OperationAccess("administration", "edit"),
    "delete": _OperationAccess("administration", "delete"),
    "reveal": _OperationAccess("administration", "reveal"),
    "grant": _OperationAccess("administration", "share"),
    "grants": _OperationAccess("administration", "share"),
    "save_profile": _OperationAccess("administration", "edit"),
    "sync": _OperationAccess("administration", "use"),
    "test": _OperationAccess("administration", "use"),
    "audit": _OperationAccess("administration", "share"),
    "save_draft": _OperationAccess("workflow", "use", delegated=True),
    "approve": _OperationAccess("workflow", "approve"),
    "send": _OperationAccess("workflow", "send"),
    "generate": _OperationAccess("workflow", "use"),
    "label": _OperationAccess("workflow", "edit", delegated=True),
}


class Operation(Contract):
    operation: OperationName
    account: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    revision: int | None = Field(default=None, ge=1)
    config: ConnectionInput | None = None
    credentials: Credentials | PasswordReplacement | None = None
    user: str | None = Field(default=None, max_length=256)
    rights: tuple[Right, ...] = ()
    message: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    draft: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    content: DraftInput | None = None
    profile: ResponseProfile | None = None
    label: str = Field(default="", max_length=128)
    query: str = Field(default="", max_length=512)
    before: int = Field(default=0, ge=0)
    attachment: int | None = Field(default=None, ge=0, le=31)
    offset: int = Field(default=0, ge=0, le=1024 * 1024)
    provider: Literal["google", "microsoft"] | None = None
    address: str = Field(default="", max_length=320)
    state: str = Field(default="", max_length=128)
    code: str = Field(default="", max_length=8192, repr=False)
    servers: ServerSettings | None = None
    domain: str | None = Field(default=None, max_length=1024)

    @field_validator("domain")
    @classmethod
    def mail_domain(cls, value: str | None) -> str | None:
        return normalize_domain(value) if value is not None else None

    @model_validator(mode="after")
    def exact_fields(self) -> Operation:
        allowed_by_operation: dict[OperationName, set[str]] = {
            "accounts": set(),
            "resource_options": set(),
            "contacts": {"account", "query"},
            "consent_providers": set(),
            "tracking_status": set(),
            "proposal_status": {"draft"},
            "opens": {"account", "draft", "before"},
            "discover": {"domain"},
            "validate_servers": {"servers"},
            "create": {"config", "credentials"},
            "update": {"account", "revision", "config", "credentials"},
            "delete": {"account", "revision"},
            "grant": {"account", "user", "rights"},
            "messages": {"account", "query", "before"},
            "message": {"account", "message", "offset"},
            "thread": {"account", "message"},
            "attachment": {"account", "message", "attachment", "offset"},
            "drafts_page": {"account", "before"},
            "draft": {"account", "draft"},
            "save_draft": {"account", "draft", "revision", "content"},
            "approve": {"account", "draft", "revision"},
            "send": {"account", "draft", "revision"},
            "generate": {"account", "message"},
            "save_profile": {"account", "profile"},
            "label": {"account", "message", "label"},
            "consent_begin": {"provider", "address"},
            "consent_complete": {"state", "code"},
        }
        allowed = allowed_by_operation.get(self.operation, {"account"})
        if self.model_fields_set - {"operation"} - allowed:
            raise ValueError("Unexpected operation fields")
        if (
            _OPERATION_ACCESS[self.operation].right is not None
            and self.account is None
        ):
            raise ValueError("Connection required")
        if self.operation == "discover" and self.domain is None:
            raise ValueError("Mail domain required")
        if self.operation == "contacts" and (
            not 2 <= len(self.query.strip()) <= 128
            or any(not character.isprintable() for character in self.query)
        ):
            raise ValueError("Enter a bounded contact name")
        if self.operation == "thread" and self.message is None:
            raise ValueError("Message required")
        if self.operation == "attachment" and (
            self.message is None or self.attachment is None
        ):
            raise ValueError("Message and attachment required")
        if self.operation == "opens" and self.draft is None:
            raise ValueError("Draft required")
        if self.operation == "proposal_status" and self.draft is None:
            raise ValueError("Draft required")
        if self.operation == "validate_servers" and self.servers is None:
            raise ValueError("Mail servers required")
        return self


class AttachmentUnit(Contract):
    model_config = {
        "extra": "ignore",
        "frozen": True,
        "hide_input_in_errors": True,
    }
    text: str = Field(max_length=16384)


class ParsedAttachment(Contract):
    model_config = {
        "extra": "ignore",
        "frozen": True,
        "hide_input_in_errors": True,
    }
    units: tuple[AttachmentUnit, ...] = Field(max_length=2048)
    warnings: tuple[str, ...] = Field(default=(), max_length=8)


class PipelineMail(Contract):
    tenant: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    pipeline_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    revision_id: str = Field(pattern=r"^[a-f0-9]{20,128}$")
    account_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    email_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    draft_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    decision_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class PipelineCompose(PipelineMail):
    composition: ReplyComposition


class PipelineSnapshot(PipelineMail, EmailContextOptions):
    pass


class PipelineDecision(PipelineMail, ReplyDecisionOptions):
    pass


_SCRIBE_REPLY_SCHEMA = TypeAdapter(dict[str, JsonValue])


def _select_reply_attachments(
    message: MailMessage, composition: ReplyComposition | None
) -> tuple[Attachment, ...]:
    """Resolve and bound attachments from the canonical mailbox message."""
    indices = composition.source_attachment_indices if composition else ()
    if any(index > len(message.attachments) for index in indices):
        raise MailError("Selected source attachment unavailable")
    attachments = tuple(message.attachments[index - 1] for index in indices)
    if sum(len(item.content) for item in attachments) > 14 * 1024 * 1024:
        raise MailError("Selected source attachments exceed mail limit")
    return attachments


def _validated_scribe_reply_text(body: JsonValue, *, automatic: bool) -> str:
    """Keep automatic model replies within the authored content policy."""
    if not isinstance(body, str) or not body or len(body) > 16384:
        raise MailError("Invalid Scribe draft")
    if automatic and contains_contact_address(body):
        logger.warning("utils.email.reply_contact_address_blocked")
        raise MailError("Automatic reply contains a contact address")
    return body


def _pipeline_draft(draft: dict[str, JsonValue]) -> dict[str, JsonValue]:
    """Keeps binary attachments in the encrypted draft across pipeline replays."""
    content = draft.get("content")
    if isinstance(content, dict) and isinstance(
        attachments := content.get("attachments"), list
    ):
        content["attachments"] = [
            {**item, "content": ""}
            for item in attachments
            if isinstance(item, dict)
        ]
    return draft


def _verify_attachment_source(
    draft: dict[str, JsonValue],
    request: PipelineMail,
    *,
    selecting: bool = False,
) -> None:
    """Mailbox message IDs prevent RFC Message-ID collisions from reusing files."""
    content = draft.get("content")
    if (
        isinstance(content, dict)
        and (selecting or content.get("attachments"))
        and content.get("reply_source")
        != {"account": request.account_id, "message": request.email_id}
    ):
        raise MailError("Reply source identity conflict")


async def _read_context_state[**Args, Result](
    operation: Callable[Args, Result], *args: Args.args, **kwargs: Args.kwargs
) -> Result:
    """Hold the request's capacity until its SQLite transaction really ends."""
    work = asyncio.create_task(asyncio.to_thread(operation, *args, **kwargs))
    try:
        return await asyncio.shield(work)
    except asyncio.CancelledError:
        while not work.done():
            try:
                await asyncio.wait((work,))
            except asyncio.CancelledError:
                continue
        if not work.cancelled() and isinstance(
            error := work.exception(), Exception
        ):
            logger.warning(
                "utils.email.context_store_failed_after_cancellation",
                error_type=type(error).__name__,
            )
        raise


def _context_selection(
    thread: dict[str, JsonValue], message_id: str, include_thread: bool
) -> tuple[list[str], bool]:
    """Keeps the requested source even when a bounded thread response omits it."""
    entries = thread.get("messages")
    if not isinstance(entries, list):
        raise MailError("Invalid thread context")
    ids: list[str] = []
    for row in entries:
        if isinstance(row, dict):
            key = row.get("received_id")
            if isinstance(key, str) and key != message_id:
                ids.append(key)
    selected = [message_id]
    if include_thread:
        selected.extend(ids[-7:])
    partial = bool(
        thread.get("truncated")
        or not thread.get("indexed_complete")
        or len(ids) >= len(selected)
    )
    return selected, partial


class MailService:
    __slots__ = (
        "store",
        "transport",
        "key",
        "scribe",
        "ingestion",
        "ingestion_origins",
        "oauth",
        "gateway",
        "_locks",
        "_http",
        "_last",
        "_semaphore",
        "discovery",
        "tracking",
        "tracking_key",
        "contacts",
    )

    def __init__(
        self,
        store: MailStore,
        transport: MailTransport,
        key: str,
        scribe: str,
        ingestion: Mapping[str, tuple[IngestionSettings, Path]],
        oauth_clients: Mapping[str, OAuthClient] | None = None,
        tracking_origin: str = "",
        tracking_key: str = "",
        contacts: ZimbraDirectory | None = None,
        ingestion_origins: tuple[str, ...] = (),
    ) -> None:
        if len(key) < 32:
            raise MailError("Email service requires a private service key")
        self.store, self.transport, self.key = store, transport, key
        self.scribe, self.ingestion = scribe.rstrip("/"), ingestion
        self.ingestion_origins = ingestion_origins
        self.gateway: str | None = None
        self.oauth = OAuthBroker(store, oauth_clients or {})
        if tracking_origin and len(tracking_key) < 32:
            raise MailError("Opening capture requires a separate private key")
        self.tracking_key = tracking_key
        self.tracking = OpenTracking(store, tracking_origin)
        self.contacts = contacts or ZimbraDirectory(transport.allowed_networks)
        self._locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._http: httpx.AsyncClient | None = None
        self._last: dict[tuple[str, str], float] = {}
        self._semaphore = asyncio.Semaphore(8)
        self.discovery = Discovery(
            DNSResolver(),
            transport.allowed_networks,
            directory=AutoConfiguration(),
        )

    def lock(self, actor: Principal, identifier: str) -> asyncio.Lock:
        # Keep identity while waiters exist, including the unlocked handoff interval.
        return self._locks.setdefault(
            (actor.tenant, identifier), asyncio.Lock()
        )

    async def authorize(
        self, actor: Principal, pipeline: PipelineBinding | None = None
    ) -> None:
        """Recheck the actor and any pinned pipeline with the live Gateway.

        Raises:
            MailError: Gateway is unconfigured or its response does not authorize
                the actor.
            httpx.HTTPError: Gateway communication fails.
        """
        gateway = self.gateway
        if gateway is None:
            raise MailError("Live identity verification is unavailable")

        payload = await self._gateway_authorization(
            gateway,
            actor,
            pipeline,
            limit=1024,
            unavailable="Mail identity is no longer active",
        )
        if len(payload) != 1 or payload.get("active") is not True:
            raise MailError("Mail identity is no longer active")

    async def _gateway_authorization(
        self,
        gateway: str,
        actor: Principal,
        pipeline: PipelineBinding | None,
        *,
        limit: int,
        unavailable: str,
        account: str | None = None,
    ) -> dict[str, JsonValue]:
        request = {"tenant": actor.tenant, "user": actor.user}
        if pipeline is not None:
            request["pipeline_id"] = pipeline.pipeline_id
            request["revision_id"] = pipeline.revision_id
        if account is not None:
            request["resource_id"] = account

        body = bytearray()
        async with self.http() as http:
            async with http.stream(
                "POST",
                gateway.rstrip("/") + "/internal/extensions/v1/authorize",
                headers={
                    "x-extension-key": self.key,
                    "accept-encoding": "identity",
                },
                json=request,
                timeout=15,
                follow_redirects=False,
            ) as response:
                # Decompression can allocate beyond the limit before yielding.
                if response.status_code != 200 or (
                    "content-encoding" in response.headers
                    and response.headers["content-encoding"].strip().lower()
                    != "identity"
                ):
                    raise MailError(unavailable)
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > limit:
                        raise MailError(unavailable)
                    body.extend(chunk)
        try:
            return _JSON_OBJECT.validate_json(body)
        except ValidationError:
            raise MailError(unavailable) from None

    @asynccontextmanager
    async def http(self) -> AsyncGenerator[httpx.AsyncClient, None]:
        if self._http is not None:
            yield self._http
        else:
            async with httpx.AsyncClient(
                timeout=130, trust_env=False, follow_redirects=False
            ) as http:
                yield http

    @asynccontextmanager
    async def shared_http_session(self) -> AsyncGenerator[None, None]:
        """Share one HTTP client across concurrent worker tasks for this scope."""
        previous = self._http
        async with self.http() as http:
            self._http = http
            try:
                yield
            finally:
                self._http = previous

    @asynccontextmanager
    async def pipeline_budget(
        self, seconds: float
    ) -> AsyncGenerator[None, None]:
        """Apply the request deadline to admission and execution together."""
        async with asyncio.timeout(seconds), self._semaphore:
            yield

    async def credentials(
        self, actor: Principal, identifier: str, right: Right
    ) -> tuple[ConnectionInput, Credentials]:
        config, old = await asyncio.to_thread(
            self.store.connection, actor, identifier, right
        )
        async with self.http() as http:
            value = await self.oauth.refresh(http, old)
        if value is not old:
            await asyncio.to_thread(self.store.rotate, actor, identifier, value)
        return config, value

    async def search_contacts(
        self, actor: Principal, query: str, account: str | None
    ) -> ContactPage:
        """Recheck each account's read permission; directory failures never authorize a guessed match."""
        accounts = await asyncio.to_thread(self.store.accounts, actor)
        own_addresses: set[str] = set()
        selected: list[str] = []
        for item in accounts:
            config = ConnectionInput.model_validate(item["config"])
            own_addresses.add(config.address.casefold())
            rights = item["rights"]
            identifier = item["id"]
            if (
                isinstance(identifier, str)
                and isinstance(rights, list)
                and "read" in rights
                and self.contacts.supports(config.address)
                and (account is None or identifier == account)
            ):
                selected.append(identifier)
        if account is not None:
            await asyncio.to_thread(
                self.store.require_account_right, actor, account, "read"
            )

        async def lookup(identifier: str) -> ContactPage:
            async with self._semaphore, self.lock(actor, identifier):
                try:
                    config, credentials = await self.credentials(
                        actor, identifier, "read"
                    )
                    return await asyncio.to_thread(
                        self.contacts.search, config.address, credentials, query
                    )
                except MailError:
                    logger.warning("utils.contacts.lookup_unavailable")
                    return ContactPage(incomplete=True)

        pages = await asyncio.gather(
            *(lookup(identifier) for identifier in selected[:8])
        )
        found: dict[str, Contact] = {}
        for page in pages:
            for item in page.items:
                key = item.email.casefold()
                if key not in own_addresses:
                    found.setdefault(key, item)
        return ContactPage(
            items=tuple(found.values())[:20],
            more=len(found) > 20 or any(page.more for page in pages),
            incomplete=len(selected) > 8
            or any(page.incomplete for page in pages),
        )

    async def pipeline_compose(
        self, request: PipelineCompose
    ) -> dict[str, JsonValue]:
        """Generation uses the bound owner and canonical message before producing a durable draft."""
        actor, policy = await self.pipeline_context(request)
        sender = policy.sender_account_id if policy else request.account_id
        async with self.lock(actor, sender):
            message = await asyncio.to_thread(
                self.store.message, actor, request.account_id, request.email_id
            )
            if message.historical:
                return {"status": "historical_message"}
            if not message.reply_allowed:
                raise MailError("Reply not allowed")
            source_id = hashlib.sha256(message.message_id.encode()).hexdigest()
            existing = await asyncio.to_thread(
                self.store.response_draft, actor, sender, source_id
            )
            draft = existing
            if draft is None:
                draft = await self.generate(
                    actor,
                    request.account_id,
                    request.email_id,
                    automatic=True,
                    composition=request.composition,
                    sender_account=sender,
                )
            _verify_attachment_source(
                draft,
                request,
                selecting=bool(request.composition.source_attachment_indices),
            )
            return _pipeline_draft(draft)

    async def pipeline_policies(
        self,
        actor: Principal,
        account: str,
        binding: PipelineBinding | None = None,
    ) -> tuple[DeployedMailPipeline, ...]:
        """Read the bounded Gateway policy list for the authorized mailbox."""
        gateway = self.gateway
        if gateway is None:
            return ()

        payload = await self._gateway_authorization(
            gateway,
            actor,
            binding,
            account=account,
            limit=32768,
            unavailable="Deployed email configuration unavailable",
        )
        if payload.get("active") is not True:
            raise MailError("Mail identity is no longer active")
        policies = payload.get("pipelines", [])
        if not isinstance(policies, list) or len(policies) > 100:
            raise MailError("Invalid deployed email configuration")
        return tuple(
            DeployedMailPipeline.model_validate(item) for item in policies
        )

    async def pipeline_context(
        self, request: PipelineMail
    ) -> tuple[Principal, PipelineMailPolicy | None]:
        actor = await asyncio.to_thread(
            self.store.pipeline_actor,
            request.tenant,
            request.account_id,
            request.email_id,
            request.pipeline_id,
            request.revision_id,
            require_binding=False,
        )
        binding = PipelineBinding(
            pipeline_id=request.pipeline_id, revision_id=request.revision_id
        )
        policies = await self.pipeline_policies(
            actor, request.account_id, binding
        )
        if policies:
            policy = policies[0].policy
            if policy is not None:
                await self.credentials(actor, policy.sender_account_id, "use")
            return actor, policy
        await asyncio.to_thread(
            self.store.pipeline_actor,
            request.tenant,
            request.account_id,
            request.email_id,
            request.pipeline_id,
            request.revision_id,
        )
        await self.authorize(actor, binding)
        return actor, None

    async def pipeline_decide(
        self, request: PipelineDecision
    ) -> dict[str, JsonValue]:
        """A model can decline a reply; approving and sending remain distinct operations."""
        actor, policy = await self.pipeline_context(request)
        sender = policy.sender_account_id if policy else request.account_id
        async with self.lock(actor, sender):
            previous = await asyncio.to_thread(
                self.store.reply_decision,
                actor,
                request.account_id,
                request.pipeline_id,
                request.revision_id,
                request.email_id,
            )
            if previous is not None:
                return previous
            message = await asyncio.to_thread(
                self.store.message, actor, request.account_id, request.email_id
            )
            result: dict[str, JsonValue] = {"status": "not_required"}
            if not message.historical and message.reply_allowed:
                result = await self.generate(
                    actor,
                    request.account_id,
                    request.email_id,
                    automatic=True,
                    sender_account=sender,
                    composition=ReplyComposition(
                        generation="scribe",
                        model_alias=request.model_alias,
                        instructions=request.instructions,
                        include_attachments=request.include_attachments,
                        decide_reply=True,
                    ),
                )
            await self.authorize(
                actor,
                PipelineBinding(
                    pipeline_id=request.pipeline_id,
                    revision_id=request.revision_id,
                ),
            )
            return await asyncio.to_thread(
                self.store.record_reply_decision,
                actor,
                request.account_id,
                request.pipeline_id,
                request.revision_id,
                request.email_id,
                _pipeline_draft(result),
            )

    async def pipeline_reply(
        self, request: PipelineMail
    ) -> dict[str, JsonValue]:
        """Reply to a canonical source under its current deployed mailbox policy."""
        actor, policy = await self.pipeline_context(request)
        sender = policy.sender_account_id if policy else request.account_id
        binding = PipelineBinding(
            pipeline_id=request.pipeline_id, revision_id=request.revision_id
        )
        await self.authorize(actor, binding)

        async with self.lock(actor, sender):
            message = await asyncio.to_thread(
                self.store.message, actor, request.account_id, request.email_id
            )
            if message.historical:
                return {"status": "historical_message"}
            if not await self._reply_decision_permits(actor, request, policy):
                return {"status": "not_required"}

            profile = await self._pipeline_reply_profile(
                actor, sender, binding, policy, message
            )
            source_key = hashlib.sha256(message.message_id.encode()).hexdigest()
            if request.draft_id is None and await asyncio.to_thread(
                self.store.has_response, actor, sender, source_key
            ):
                return {"status": "already_processed"}
            if profile.allowed_senders and message.sender.casefold() not in {
                address.casefold() for address in profile.allowed_senders
            }:
                return {"status": "sender_not_selected"}
            if not message.reply_allowed:
                return {"status": "reply_not_allowed"}

            draft_id = await self._prepare_pipeline_draft(
                actor, sender, request, source_key
            )
            if draft_id is None:
                return {"status": "already_processed"}
            automatic = profile.mode == "automatic"
            if automatic and not await self._deliver_pipeline_draft(
                actor,
                sender,
                draft_id,
                request,
                message,
                profile,
                policy=policy,
            ):
                return {"status": "approval_required"}
            await asyncio.to_thread(
                self.store.processed,
                actor,
                request.account_id,
                request.email_id,
            )
            return {"status": "sent" if automatic else "draft"}

    async def _reply_decision_permits(
        self,
        actor: Principal,
        request: PipelineMail,
        policy: PipelineMailPolicy | None,
    ) -> bool:
        """Verify the durable choice for this source and published revision."""
        if request.decision_id is None and not (
            policy and policy.decision_required
        ):
            return True

        decision = await asyncio.to_thread(
            self.store.reply_decision,
            actor,
            request.account_id,
            request.pipeline_id,
            request.revision_id,
            request.email_id,
        )
        if (
            decision is None
            or decision.get("decision_id") != request.decision_id
        ):
            raise MailError("FORBIDDEN")
        if decision.get("status") == "not_required":
            return False
        if decision.get("id") != request.draft_id:
            raise MailError("FORBIDDEN")
        return True

    async def _pipeline_reply_profile(
        self,
        actor: Principal,
        sender: str,
        binding: PipelineBinding,
        policy: PipelineMailPolicy | None,
        message: MailMessage,
    ) -> ResponseProfile:
        """Resolve legacy mailbox preferences and apply any deployed override."""
        profile = await asyncio.to_thread(self.store.profile, actor, sender)
        if policy is None:
            if profile is None or profile.pipeline != binding:
                raise MailError("Pipeline email binding changed")
            return profile

        return (profile or ResponseProfile(model="pipeline")).model_copy(
            update={"mode": policy.mode, "allowed_senders": (message.sender,)}
        )

    async def _prepare_pipeline_draft(
        self,
        actor: Principal,
        sender: str,
        request: PipelineMail,
        source_key: str,
    ) -> str | None:
        """Find or create a draft for this source while the sender lock is held.

        A previously sent draft returns None so the caller can acknowledge its
        replay without attempting another delivery.
        """
        if request.draft_id is None:
            draft = await self.generate(
                actor,
                request.account_id,
                request.email_id,
                automatic=True,
                sender_account=sender,
            )
        else:
            draft = await asyncio.to_thread(
                self.store.draft, actor, sender, request.draft_id, "use"
            )
            if (
                draft.get("source_id") != source_key
                or draft.get("automatic") is not True
            ):
                raise MailError(
                    "Pipeline draft does not match the source message"
                )
            _verify_attachment_source(draft, request)
            if draft.get("status") == "sent":
                return None

        draft_id = draft.get("id")
        if not isinstance(draft_id, str):
            raise MailError("Pipeline draft unavailable")
        return draft_id

    async def _deliver_pipeline_draft(
        self,
        actor: Principal,
        sender: str,
        draft_id: str,
        request: PipelineMail,
        message: MailMessage,
        profile: ResponseProfile,
        *,
        policy: PipelineMailPolicy | None,
    ) -> bool:
        """Apply automatic approval, then recheck the deployed authority before SMTP."""
        try:
            await asyncio.to_thread(
                self.store.approve_automatic,
                actor,
                sender,
                draft_id,
                message,
                policy=profile if policy else None,
                source_account=request.account_id if policy else None,
            )
        except MailError:
            return False
        await self.pipeline_context(request)
        await self.send(actor, sender, draft_id, 1)
        return True

    async def generate(
        self,
        actor: Principal,
        identifier: str,
        message_id: str,
        *,
        automatic: bool = False,
        composition: ReplyComposition | None = None,
        sender_account: str | None = None,
    ) -> dict[str, JsonValue]:
        """Create a draft from canonical evidence and the selected sender profile."""
        message = await asyncio.to_thread(
            self.store.message, actor, identifier, message_id
        )
        if automatic and message.historical:
            raise MailError(
                "Historical messages require manual reply generation"
            )
        attachments = _select_reply_attachments(message, composition)
        sender = sender_account or identifier
        profile = await self._generation_profile(
            actor,
            sender,
            composition,
            pipeline_sender=sender_account is not None,
        )
        source = ReplySource(account=identifier, message=message_id)

        context = json.dumps(
            await self.context_snapshot(
                actor,
                identifier,
                message_id,
                reply_sender=message.sender if automatic else None,
                include_attachments=bool(
                    composition and composition.include_attachments
                ),
            ),
            ensure_ascii=False,
        )
        result: dict[str, JsonValue] = {}
        if composition is not None and composition.generation == "template":
            body = composition.render(message)
        else:
            result = await self._request_scribe_draft(
                profile, composition, context
            )
            if composition and composition.decide_reply:
                choice = result.get("should_reply")
                if not isinstance(choice, bool):
                    raise MailError("Email decision unavailable")
                if not choice:
                    return {"status": "not_required"}
                source_id = hashlib.sha256(
                    message.message_id.encode()
                ).hexdigest()
                existing = await self._matching_pipeline_response(
                    actor, sender, source_id, source
                )
                if existing is not None:
                    return existing
            body = _validated_scribe_reply_text(
                result.get("body"), automatic=automatic
            )
        draft = DraftInput(
            reply_source=source,
            track_opens=profile.track_opens,
            to=(message.sender,),
            subject=(
                message.subject
                if message.subject.lower().startswith("re:")
                else "Re: " + message.subject
            )[:998]
            or "Re: Message",
            body=body,
            reply_to_message_id=message.message_id,
            references=message.references,
            attachments=attachments,
        )
        source_id = (
            hashlib.sha256(message.message_id.encode()).hexdigest()
            if automatic
            else None
        )
        saved = await asyncio.to_thread(
            self.store.save_draft,
            actor,
            sender,
            None,
            None,
            draft,
            source_id=source_id,
            automatic=automatic,
            source_reference=message.reference,
        )
        saved["analysis"] = await self._record_draft_analysis(
            actor, source, result
        )
        return saved

    async def _generation_profile(
        self,
        actor: Principal,
        sender: str,
        composition: ReplyComposition | None,
        *,
        pipeline_sender: bool,
    ) -> ResponseProfile:
        profile = await asyncio.to_thread(self.store.profile, actor, sender)
        if profile is not None:
            return profile
        if not pipeline_sender:
            raise MailError("Configure a Scribe response profile first")
        return ResponseProfile(
            model=(composition.model_alias if composition else "") or "pipeline"
        )

    async def _matching_pipeline_response(
        self, actor: Principal, sender: str, source_id: str, source: ReplySource
    ) -> dict[str, JsonValue] | None:
        """Resolve duplicate replies by durable source, beyond the RFC message key."""
        existing = await asyncio.to_thread(
            self.store.response_draft, actor, sender, source_id
        )
        if existing is not None:
            content = existing.get("content")
            if not isinstance(content, dict) or content.get("reply_source") != {
                "account": source.account,
                "message": source.message,
            }:
                raise MailError("Reply source identity conflict")
        return existing

    async def _record_draft_analysis(
        self,
        actor: Principal,
        source: ReplySource,
        result: dict[str, JsonValue],
    ) -> dict[str, JsonValue]:
        """Attach bounded display evidence and preserve analysis on the source thread."""
        category = result.get("category")
        if isinstance(category, str):
            await asyncio.to_thread(
                self.store.label,
                actor,
                source.account,
                source.message,
                category[:128],
                "use",
            )
        model = str(result.get("model", ""))
        summary = str(result.get("summary", ""))
        await asyncio.to_thread(
            self.store.record_analysis,
            actor,
            source.account,
            source.message,
            model,
            summary,
        )
        return {"summary": summary[:4096], "model": model[:128]}

    async def _request_scribe_draft(
        self,
        profile: ResponseProfile,
        composition: ReplyComposition | None,
        context: str,
    ) -> dict[str, JsonValue]:
        """Read a complete reply result within the model service's byte budget."""
        request = {
            "model": composition.model_alias
            if composition and composition.model_alias
            else profile.model,
            "fallbacks": profile.fallbacks,
            "prompt": (
                composition.instructions
                if composition and composition.instructions
                else profile.prompt
            )
            + f"\nLanguage: {profile.language}. Tone: {profile.tone}.",
            "message": context[:32768],
            "allow_no_reply": bool(composition and composition.decide_reply),
        }
        unavailable = "Scribe email generation unavailable"
        body = bytearray()
        async with self.http() as http:
            async with http.stream(
                "POST",
                self.scribe + "/utils/draft",
                headers={
                    "x-extension-key": self.key,
                    "accept-encoding": "identity",
                },
                json=request,
                follow_redirects=False,
            ) as response:
                # A decoder could allocate beyond the limit before yielding.
                if response.status_code != 200 or (
                    "content-encoding" in response.headers
                    and response.headers["content-encoding"].strip().lower()
                    != "identity"
                ):
                    raise MailError(unavailable)
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > 65536:
                        raise MailError(unavailable)
                    body.extend(chunk)

        try:
            return _SCRIBE_REPLY_SCHEMA.validate_json(body)
        except ValidationError:
            raise MailError(unavailable) from None

    async def send(
        self, actor: Principal, identifier: str, draft_id: str, revision: int
    ) -> None:
        await self.authorize(actor)
        config, credentials = await self.credentials(actor, identifier, "send")
        draft = await asyncio.to_thread(
            self.store.draft, actor, identifier, draft_id, "send"
        )
        if not isinstance(draft["delivery_id"], str):
            raise MailError("Draft unavailable")
        profile = await asyncio.to_thread(self.store.profile, actor, identifier)
        if (
            DraftInput.model_validate(draft["content"]).track_opens
            and not self.tracking.origin
        ):
            raise MailError("Opening tracking has not been configured")
        value = await asyncio.to_thread(
            self.store.claim_send, actor, identifier, draft_id, revision
        )
        try:
            tracking_url = await asyncio.to_thread(
                self.tracking.prepare, actor, identifier, draft_id
            )
            raw = compose_reply(
                config.address,
                value,
                draft["delivery_id"],
                sender_name=config.sender_name,
                tracking_url=tracking_url,
                automatic=draft["automatic"] is True,
                signature_html=profile.signature
                if profile
                else DEFAULT_SIGNATURE,
            )
            await asyncio.to_thread(
                self.transport.send,
                config,
                credentials,
                (*value.to, *value.cc, *value.bcc),
                raw,
            )
        except SmtpAuthenticationError:
            await asyncio.shield(
                asyncio.to_thread(
                    self.store.sending_status,
                    actor,
                    identifier,
                    "authentication_failed",
                    "send",
                )
            )
            await asyncio.shield(
                asyncio.to_thread(
                    self.store.finish_send, actor, identifier, draft_id, False
                )
            )
            logger.warning("utils.email.smtp_authentication_failed")
            raise MailError("AUTHENTICATION_FAILED") from None
        except BaseException:
            await asyncio.shield(
                asyncio.to_thread(
                    self.store.finish_send, actor, identifier, draft_id, False
                )
            )
            raise MailError(
                "Delivery uncertain; reconcile before sending again"
            ) from None
        await asyncio.to_thread(
            self.store.finish_send, actor, identifier, draft_id, True
        )
        await asyncio.to_thread(
            self.store.sending_status, actor, identifier, "verified", "send"
        )

    async def sync(self, actor: Principal, identifier: str) -> int:
        config, credentials = await self.credentials(actor, identifier, "use")
        if not config.enabled:
            raise MailError("Connection is disabled")
        if not config.imap_host:
            raise MailError("Receiving is not configured for this connection")

        def consume(
            folder: str, validity: int, uid: int, message: MailMessage
        ) -> None:
            self.store.record_message(
                actor, identifier, folder, validity, uid, message
            )

        def collect() -> int:
            return self.transport.sync(
                config,
                credentials,
                lambda folder: self.store.cursor(actor, identifier, folder),
                consume,
                lambda folder, validity, uid: self.store.advance(
                    actor, identifier, folder, validity, uid
                ),
                history_boundary=lambda folder, validity, next_uid: (
                    self.store.history_boundary(
                        actor, identifier, folder, validity, next_uid
                    )
                ),
            )

        count = await asyncio.to_thread(collect)
        policies = await self.pipeline_policies(actor, identifier)
        await self.ingest(
            actor, identifier, config, pipeline_active=bool(policies)
        )
        await asyncio.to_thread(self.store.sync_status, actor, identifier, "ok")
        return count

    async def ingest(
        self,
        actor: Principal,
        identifier: str,
        config: ConnectionInput,
        *,
        pipeline_active: bool = False,
    ) -> None:
        if not config.ingest and not pipeline_active:
            return
        settings = self.ingestion.get(actor.tenant)
        if settings is not None:
            deployment, token_file = settings
        elif self.gateway and self.ingestion_origins:
            deployment = IngestionSettings(
                authentication="service",
                gateway_url=self.gateway.rstrip("/")
                + "/internal/extensions/v1/ingestion",
                storage_origins=self.ingestion_origins,
                tenant_id=actor.tenant,
                subject=actor.user,
                group_id="email",
            )
            token_file = None
        else:
            raise MailError("Tenant ingestion has not been configured")

        if deployment.tenant_id != actor.tenant:
            raise MailError("Tenant ingestion configuration mismatch")

        async def token() -> str:
            if token_file is None:
                return self.key
            return (await asyncio.to_thread(token_file.read_text)).strip()

        async with self.http() as http:
            client = IngestionClient(deployment, http, token)
            for item in await asyncio.to_thread(
                self.store.messages,
                actor,
                identifier,
                pending=True,
                include_history=config.ingest,
            ):
                key = item["id"]
                if not isinstance(key, str):
                    raise MailError("Invalid mail identity")
                message = await asyncio.to_thread(
                    self.store.message, actor, identifier, key, "use"
                )
                attachments: list[dict[str, str]] = []
                for index, attachment in enumerate(message.attachments):
                    content = base64.b64decode(
                        attachment.content, validate=True
                    )
                    name = f"email-{identifier}-{key}-attachment-{index}"
                    uploaded = await client.upload(
                        content, name=name, content_type=attachment.content_type
                    )
                    attachments.append(
                        {
                            "name": attachment.name,
                            "content_type": attachment.content_type,
                            "source_name": name,
                            "source_key": uploaded.key,
                            "source_sha256": hashlib.sha256(
                                content
                            ).hexdigest(),
                        }
                    )

                links = ResourceLinks(
                    primary_name=f"email-{identifier}-{key}.json",
                    secondary=tuple(
                        SecondaryResource(
                            name=item["source_name"],
                            key=item["source_key"],
                            sha256=item["source_sha256"],
                            media_type=item["content_type"],
                        )
                        for item in attachments
                    ),
                )
                envelope = {
                    "resource_links": links.model_dump(mode="json"),
                    "content": message.body,
                    "metadata": {
                        "source_kind": "email",
                        "evidence_v1": {
                            "originator": message.sender,
                            "participants": list(message.recipients),
                            "title": message.subject,
                            "correlation_id": message.thread_id,
                            "occurred_at": message.date,
                        },
                        "condition_fields_v1": {
                            "sender": [message.sender],
                            "recipient": list(message.recipients),
                            "subject": [message.subject],
                            "account": [identifier],
                        },
                        "historical": message.historical,
                        "reference": message.thread_reference
                        or message.reference,
                        "message_reference": message.reference,
                        "thread_number": message.thread_number,
                        "account_id": identifier,
                        "email_id": key,
                        "resource_reference": {
                            "version": 1,
                            "collection_id": identifier,
                            "resource_id": key,
                        },
                        "message_id": message.message_id,
                        "thread_id": message.thread_id,
                        "sender": message.sender,
                        "recipients": message.recipients,
                        "subject": message.subject,
                        "date": message.date,
                        "references": message.references,
                        "in_reply_to": message.in_reply_to,
                        "attachments": attachments,
                    },
                }
                serialized = json.dumps(envelope, ensure_ascii=False).encode()
                receipt = await client.upload(
                    serialized,
                    name=links.primary_name,
                    content_type="application/json",
                )
                await asyncio.to_thread(
                    self.store.mark_ingested,
                    actor,
                    identifier,
                    key,
                    finalized_source=MailIngestionSource(
                        tenant_id=deployment.tenant_id,
                        account_id=identifier,
                        occurrence_id=key,
                        key=receipt.key,
                        sha256=hashlib.sha256(serialized).hexdigest(),
                    ),
                )

    async def context_snapshot(
        self,
        actor: Principal,
        account: str,
        message_id: str,
        *,
        include_attachments: bool = False,
        include_thread: bool = True,
        reply_sender: str | None = None,
    ) -> dict[str, JsonValue]:
        """Bounds evidence before it enters a durable pipeline payload or a model prompt."""
        thread = await _read_context_state(
            self.store.thread, actor, account, message_id
        )
        selected, partial = _context_selection(
            thread, message_id, include_thread
        )
        remaining = 24000
        messages: list[JsonValue] = []
        warnings: list[JsonValue] = []
        if partial:
            warnings.append("partial_thread")
        for key in selected:
            message = await _read_context_state(
                self.store.message, actor, account, key
            )
            # Thread headers are sender-controlled and cannot authorize disclosure.
            if reply_sender is not None and message.sender != reply_sender:
                continue
            body = message.body[: min(4096, remaining)]
            remaining -= len(body)
            attachments: list[JsonValue] = []
            if include_attachments:
                for index in range(min(len(message.attachments), 2)):
                    if remaining == 0:
                        warnings.append("context_truncated")
                        break
                    evidence = await self._attachment_excerpt(
                        actor,
                        account,
                        key,
                        index,
                        message.attachments[index],
                        0,
                    )
                    value = evidence.get("text")
                    if isinstance(value, str):
                        excerpt = value[: min(4096, remaining)]
                        evidence["text"] = excerpt
                        evidence["truncated"] = len(excerpt) < len(
                            value
                        ) or bool(evidence.get("next_offset"))
                        remaining -= len(excerpt)
                    attachments.append(evidence)
            messages.append(
                {
                    "email_id": key,
                    "message_id": message.message_id,
                    "sender": message.sender,
                    "subject": message.subject,
                    "date": message.date,
                    "body": body,
                    "body_truncated": len(body) < len(message.body),
                    "attachments": attachments,
                    "attachments_truncated": include_attachments
                    and len(attachments) < len(message.attachments),
                }
            )
        await _read_context_state(
            self.store.require_account_right, actor, account, "read"
        )
        snapshot: dict[str, JsonValue] = {
            "account_id": account,
            "email_id": message_id,
            "thread_id": thread.get("thread_id"),
            "messages": messages,
            "warnings": warnings,
        }
        snapshot["snapshot_id"] = hashlib.sha256(
            json.dumps(snapshot, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        return snapshot

    async def pipeline_snapshot(
        self, request: PipelineSnapshot
    ) -> dict[str, JsonValue]:
        """Read access comes from the deployed source; it never grants a sending policy."""
        actor, _policy = await self.pipeline_context(request)
        result = await self.context_snapshot(
            actor,
            request.account_id,
            request.email_id,
            include_attachments=request.include_attachments,
            include_thread=request.include_thread,
        )
        await self.authorize(
            actor,
            PipelineBinding(
                pipeline_id=request.pipeline_id, revision_id=request.revision_id
            ),
        )
        return result

    async def attachment_text(
        self,
        actor: Principal,
        account: str,
        message_id: str,
        index: int,
        offset: int = 0,
    ) -> dict[str, JsonValue]:
        """Reads only authorized evidence; parsing never publishes or embeds mailbox content."""
        message = await _read_context_state(
            self.store.message, actor, account, message_id
        )
        if not 0 <= index < len(message.attachments):
            raise MailError("Attachment unavailable")
        return await self._attachment_excerpt(
            actor,
            account,
            message_id,
            index,
            message.attachments[index],
            offset,
        )

    async def _attachment_excerpt(
        self,
        actor: Principal,
        account: str,
        message_id: str,
        index: int,
        attachment: Attachment,
        offset: int,
    ) -> dict[str, JsonValue]:
        # Use the same authorized message version that supplied the snapshot body.
        await _read_context_state(
            self.store.require_account_right, actor, account, "read"
        )
        content = base64.b64decode(attachment.content, validate=True)
        warnings: list[JsonValue] = []
        if attachment.content_type in {"text/plain", "text/csv"}:
            text = content[: 1024 * 1024].decode("utf-8-sig", errors="replace")
            if len(content) > 1024 * 1024:
                warnings.append("text_truncated")
        elif attachment.content_type in {
            "application/pdf",
            "image/png",
            "image/jpeg",
            "image/webp",
        }:
            async with self.http() as http:
                async with http.stream(
                    "POST",
                    self.scribe + "/internal/extensions/v1/parse",
                    headers={"x-extension-key": self.key},
                    json={
                        "mime": attachment.content_type,
                        "content": attachment.content,
                        "checksum": hashlib.sha256(content).hexdigest(),
                    },
                ) as response:
                    if response.status_code != 200:
                        raise MailError("Attachment extraction unavailable")
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > 2 * 1024 * 1024:
                            raise MailError(
                                "Attachment extraction exceeds limit"
                            )
                        body.extend(chunk)
            parsed = ParsedAttachment.model_validate_json(body)
            text = "\n\n".join(unit.text for unit in parsed.units)[
                : 1024 * 1024
            ]
            warnings = list(parsed.warnings)
        else:
            text = ""
            warnings = ["unsupported_format"]
        await _read_context_state(
            self.store.require_account_right, actor, account, "read"
        )
        end = min(offset + 16384, len(text))
        return {
            "name": attachment.name,
            "content_type": attachment.content_type,
            "message": message_id,
            "attachment": index,
            "text": text[offset:end],
            "next_offset": end if end < len(text) else 0,
            "warnings": warnings,
        }

    async def operate(
        self, actor: Principal, value: Operation, *, delegated: bool = False
    ) -> JsonValue:
        """Route an operation under the actor's current mailbox and delegation rights.

        Account operations check rights before allocating or entering a mailbox
        lock. Their store and provider calls still authorize the actual effect.

        Raises:
            MailError: The operation is invalid or the actor lacks authority.
        """
        access = _OPERATION_ACCESS[value.operation]
        if delegated and (
            not access.delegated
            or (value.content is not None and value.content.track_opens)
        ):
            raise MailError("FORBIDDEN")

        if access.section == "actor":
            return await self._actor_operation(
                actor, value, delegated=delegated
            )
        if access.section == "enrollment":
            return await self._enroll_mailbox(actor, value)

        identifier, right = value.account, access.right
        if identifier is None or right is None:
            raise MailError("Invalid email operation")
        await asyncio.to_thread(
            self.store.require_account_right, actor, identifier, right
        )
        async with self._semaphore, self.lock(actor, identifier):
            if access.section == "history":
                return await self._mailbox_history(
                    actor, identifier, value, delegated=delegated
                )
            if access.section == "administration":
                return await self._administer_mailbox(actor, identifier, value)
            return await self._mail_workflow(actor, identifier, value)

    async def _actor_operation(
        self, actor: Principal, value: Operation, *, delegated: bool
    ) -> JsonValue:
        """Present actor-level information with the appropriate disclosure scope."""
        if value.operation == "contacts":
            return _json_object(
                await self.search_contacts(actor, value.query, value.account)
            )
        if value.operation == "proposal_status" and value.draft:
            return await asyncio.to_thread(
                self.store.proposal_status, actor, value.draft
            )
        if value.operation == "tracking_status":
            return {
                "available": bool(self.tracking.origin),
                "retention_days": 90,
                "event_limit": 1000,
            }
        if value.operation == "resource_options":
            return await asyncio.to_thread(self.store.resource_options, actor)
        if value.operation == "accounts":
            accounts = await asyncio.to_thread(self.store.accounts, actor)
            if delegated:
                return [
                    {"id": item["id"], "rights": item["rights"]}
                    for item in accounts
                ]
            return list(accounts)
        raise MailError("Invalid email operation")

    async def _enroll_mailbox(
        self, actor: Principal, value: Operation
    ) -> JsonValue:
        """Discover and test providers, or establish a mailbox with explicit consent."""
        if value.operation == "consent_providers":
            return list(self.oauth.clients)
        if value.operation == "discover" and value.domain:
            async with self._semaphore:
                result = await self.discovery.discover(value.domain)
                return _json_object(result)
        if value.operation == "validate_servers" and value.servers:
            async with self._semaphore:
                await asyncio.to_thread(
                    self.transport.validate_receiving,
                    value.servers.imap_host,
                )
            return {"ok": True}
        if value.operation == "consent_begin" and value.provider:
            validate_address(value.address)
            return {
                "url": await asyncio.to_thread(
                    self.oauth.start, actor, value.provider, value.address
                )
            }
        if value.operation == "consent_complete" and value.state and value.code:
            async with self.http() as http:
                provider, credentials = await self.oauth.finish(
                    http, actor, value.state, value.code
                )
            config = ConnectionInput(
                name=credentials.username,
                address=credentials.username,
                imap_host="imap.gmail.com"
                if provider == "google"
                else "outlook.office365.com",
            )
            await asyncio.to_thread(
                self.transport.test_receiving, config, credentials
            )
            return await asyncio.to_thread(
                self.store.create, actor, config, credentials
            )
        if (
            value.operation == "create"
            and value.config
            and isinstance(value.credentials, Credentials)
        ):
            if value.credentials.auth != "password":
                raise MailError("Use provider consent for OAuth credentials")
            return await asyncio.to_thread(
                self.store.create, actor, value.config, value.credentials
            )
        raise MailError("Invalid email operation")

    async def configure(
        self, actor: Principal, request: SettingsOperation
    ) -> JsonValue:
        """Adapt validated presentation fields to existing mailbox operations."""
        match request:
            case SettingsAccounts():
                accounts = await asyncio.to_thread(self.store.accounts, actor)
                return [account_view(account) for account in accounts]
            case SettingsDiscover():
                async with self._semaphore:
                    try:
                        result = await self.discovery.discover(request.address)
                    except DiscoveryError:
                        return {
                            "imap_status": "unavailable",
                            "smtp_status": "unavailable",
                        }
                return discovery_view(result)
            case SettingsValidate():
                async with self._semaphore:
                    await self._validate_settings_servers(request)
                return {"ok": True}
            case SettingsCreate():
                config = request.connection()
                credentials = request.credentials()
                async with self._semaphore:
                    if request.smtp_host:
                        await self._validate_settings_servers(request)
                    await asyncio.to_thread(
                        self.transport.test_receiving, config, credentials
                    )
                    account = await asyncio.to_thread(
                        self.store.create, actor, config, credentials
                    )
                return account_view(account)
            case SettingsAccountOperation():
                actions: dict[str, OperationName] = {
                    "settings_account_grants": "grants",
                    "settings_reveal_login": "reveal",
                    "settings_sync": "sync",
                    "settings_test": "test",
                }
                result = await self.operate(
                    actor,
                    Operation(
                        operation=actions[request.operation],
                        account=request.account,
                    ),
                )
                if request.operation == "settings_account_grants":
                    return [
                        {
                            "id": grant["user"],
                            "target_user": grant["user"],
                            "permissions": ", ".join(
                                _MAILBOX_RIGHTS.validate_python(grant["rights"])
                            ),
                        }
                        for grant in _JSON_OBJECTS.validate_python(result)
                    ]
                return result
            case SettingsGrant():
                target = Principal(
                    tenant=actor.tenant, user=request.target_user
                )
                return await self.operate(
                    actor,
                    Operation(
                        operation="grant",
                        account=request.account,
                        user=target.user,
                        rights=tuple(request.rights),
                    ),
                )
            case SettingsDelete():
                return await self.operate(
                    actor,
                    Operation(
                        operation="delete",
                        account=request.account,
                        revision=request.account_revision,
                    ),
                )
            case (
                SettingsServers()
                | SettingsRotate()
                | SettingsCollection()
                | SettingsIdentity()
            ):
                return await self._update_mailbox_settings(actor, request)

    async def _validate_settings_servers(self, request: ServerFields) -> None:
        """Only contact checked TLS mail endpoints and supply no credentials."""
        if request.smtp_host:
            await asyncio.to_thread(
                self.transport.validate_servers,
                request.imap_host,
                request.smtp_host,
                request.smtp_port,
            )
        else:
            await asyncio.to_thread(
                self.transport.validate_receiving, request.imap_host
            )

    async def _update_mailbox_settings(
        self,
        actor: Principal,
        request: SettingsServers
        | SettingsRotate
        | SettingsCollection
        | SettingsIdentity,
    ) -> dict[str, JsonValue]:
        identifier = request.account
        await asyncio.to_thread(
            self.store.require_account_right, actor, identifier, "edit"
        )
        async with self._semaphore, self.lock(actor, identifier):
            accounts = await asyncio.to_thread(self.store.accounts, actor)
            prior = next(
                (record for record in accounts if record["id"] == identifier),
                None,
            )
            if prior is None:
                raise MailError("FORBIDDEN")
            if prior["revision"] != request.account_revision:
                raise MailError("CONFLICT")
            config = ConnectionInput.model_validate(prior["config"])
            fields = _json_object(config)
            credentials = None
            match request:
                case SettingsServers():
                    fields.update(
                        imap_host=request.imap_host,
                        smtp_host=request.smtp_host,
                        smtp_port=request.smtp_port,
                    )
                    config = ConnectionInput.model_validate(fields)
                    credentials = request.credentials()
                    await self._validate_settings_servers(request)
                    await asyncio.to_thread(
                        self.transport.test_receiving, config, credentials
                    )
                case SettingsRotate():
                    if request.imap_host != config.imap_host:
                        raise MailError("CONFLICT")
                    credentials = request.replacement()
                    stored_config, stored = await asyncio.to_thread(
                        self.store.connection, actor, identifier, "edit"
                    )
                    if stored_config != config:
                        raise MailError("CONFLICT")
                    if stored.auth != "password":
                        raise MailError(
                            "Reconnect the OAuth provider to replace its token"
                        )
                    await asyncio.to_thread(
                        self.transport.test_receiving,
                        config,
                        Credentials(
                            username=stored.username,
                            password=credentials.password,
                        ),
                    )
                case SettingsCollection():
                    fields.update(
                        folders=list(request.collection_folders()),
                        enabled=request.enabled,
                        poll_seconds=request.poll_seconds,
                        ingest=request.ingest,
                        initial_sync=request.initial_sync(),
                    )
                    config = ConnectionInput.model_validate(fields)
                case SettingsIdentity():
                    fields["name"] = request.name
                    if request.sender_name is not None:
                        fields["sender_name"] = request.sender_name
                    config = ConnectionInput.model_validate(fields)
            updated = await asyncio.to_thread(
                self.store.update,
                actor,
                identifier,
                request.account_revision,
                config,
                credentials,
            )
        return account_view(updated)

    async def _mailbox_history(
        self,
        actor: Principal,
        identifier: str,
        value: Operation,
        *,
        delegated: bool,
    ) -> JsonValue:
        """Read authorized content, draft state, and response settings."""
        match value.operation:
            case "opens" if value.draft:
                return await asyncio.to_thread(
                    self.tracking.history,
                    actor,
                    identifier,
                    value.draft,
                    before=value.before,
                )
            case "messages":
                return await asyncio.to_thread(
                    self.store.message_page,
                    actor,
                    identifier,
                    query=value.query,
                    before=value.before,
                )
            case "message" if value.message:
                offset = (
                    value.offset if "offset" in value.model_fields_set else None
                )
                return await self._message_view(
                    actor,
                    identifier,
                    value.message,
                    delegated=delegated,
                    offset=offset,
                )
            case "thread" if value.message:
                return await asyncio.to_thread(
                    self.store.thread, actor, identifier, value.message
                )
            case "attachment" if value.message and value.attachment is not None:
                return await self.attachment_text(
                    actor,
                    identifier,
                    value.message,
                    value.attachment,
                    value.offset,
                )
            case "drafts":
                return list(
                    await asyncio.to_thread(
                        self.store.drafts, actor, identifier
                    )
                )
            case "drafts_page":
                return await asyncio.to_thread(
                    self.store.draft_page,
                    actor,
                    identifier,
                    before=value.before,
                )
            case "draft" if value.draft:
                return await asyncio.to_thread(
                    self.store.draft, actor, identifier, value.draft
                )
            case "profile":
                profile = await asyncio.to_thread(
                    self.store.profile, actor, identifier
                )
                return _json_object(profile) if profile is not None else None
            case _:
                raise MailError("Invalid email operation")

    async def _message_view(
        self,
        actor: Principal,
        identifier: str,
        message_id: str,
        *,
        delegated: bool,
        offset: int | None,
    ) -> dict[str, JsonValue]:
        """Keep binary contents out of delegated reads and bound each body page."""
        message = await asyncio.to_thread(
            self.store.message, actor, identifier, message_id
        )
        if delegated:
            message = message.model_copy(
                update={
                    "attachments": tuple(
                        item.model_copy(update={"content": ""})
                        for item in message.attachments
                    )
                }
            )

        result = _json_object(message)
        if delegated or offset is not None:
            start = offset or 0
            end = min(start + 16384, len(message.body))
            result["body"] = message.body[start:end]
            result["next_offset"] = end if end < len(message.body) else 0
        return result

    async def _administer_mailbox(
        self, actor: Principal, identifier: str, value: Operation
    ) -> JsonValue:
        """Manage mailbox settings, grants, audit history, and provider health."""
        match value.operation:
            case "update" if value.config and value.revision:
                return await asyncio.to_thread(
                    self.store.update,
                    actor,
                    identifier,
                    value.revision,
                    value.config,
                    value.credentials,
                )
            case "delete" if value.revision:
                await asyncio.to_thread(
                    self.store.delete, actor, identifier, value.revision
                )
                self._last.pop((actor.tenant, identifier), None)
                self._locks.pop((actor.tenant, identifier), None)
            case "reveal":
                credentials = await asyncio.to_thread(
                    self.store.reveal, actor, identifier
                )
                return {
                    "username": credentials.username,
                    "auth": credentials.auth,
                }
            case "grant" if value.user:
                await asyncio.to_thread(
                    self.store.grant,
                    actor,
                    identifier,
                    value.user,
                    value.rights,
                )
            case "grants":
                return list(
                    await asyncio.to_thread(
                        self.store.grants, actor, identifier
                    )
                )
            case "save_profile" if value.profile:
                if value.profile.pipeline:
                    await self.authorize(actor, value.profile.pipeline)
                await asyncio.to_thread(
                    self.store.save_profile,
                    actor,
                    identifier,
                    value.profile,
                )
            case "sync":
                return {"collected": await self.sync(actor, identifier)}
            case "test":
                await self._test_mailbox_connection(actor, identifier)
            case "audit":
                return list(
                    await asyncio.to_thread(self.store.audit, actor, identifier)
                )
            case _:
                raise MailError("Invalid email operation")
        return {"ok": True}

    async def _test_mailbox_connection(
        self, actor: Principal, identifier: str
    ) -> None:
        """Test inbound credentials without connecting to a delivery server."""
        config, credentials = await self.credentials(actor, identifier, "use")
        await asyncio.to_thread(
            self.transport.test_receiving, config, credentials
        )

    async def _mail_workflow(
        self, actor: Principal, identifier: str, value: Operation
    ) -> JsonValue:
        """Apply draft, delivery, and message actions under the mailbox lock."""
        match value.operation:
            case "save_draft" if value.content:
                return await asyncio.to_thread(
                    self.store.save_draft,
                    actor,
                    identifier,
                    value.draft,
                    value.revision,
                    value.content,
                )
            case "approve" if value.draft and value.revision:
                await asyncio.to_thread(
                    self.store.approve,
                    actor,
                    identifier,
                    value.draft,
                    value.revision,
                )
            case "send" if value.draft and value.revision:
                await self.send(actor, identifier, value.draft, value.revision)
            case "generate" if value.message:
                return await self.generate(actor, identifier, value.message)
            case "label" if value.message:
                await asyncio.to_thread(
                    self.store.label,
                    actor,
                    identifier,
                    value.message,
                    value.label,
                )
            case _:
                raise MailError("Invalid email operation")
        return {"ok": True}

    async def poll(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            await asyncio.to_thread(self.tracking.prune)
            for actor, identifier, config in await asyncio.to_thread(
                self.store.workers
            ):
                identity = (actor.tenant, identifier)
                if stop.is_set():
                    break
                if (
                    not config.enabled
                    or time.monotonic() - self._last.get(identity, 0)
                    < config.poll_seconds
                ):
                    continue
                self._last[identity] = time.monotonic()
                try:
                    async with self._semaphore, self.lock(actor, identifier):
                        await self.authorize(actor)
                        await self.sync(actor, identifier)
                except Exception:
                    logger.warning("utils.email.sync_deferred")
                    try:
                        await asyncio.to_thread(
                            self.store.sync_status,
                            actor,
                            identifier,
                            "needs_attention",
                        )
                    except MailError:
                        logger.info("utils.email.connection_removed")
            try:
                await asyncio.wait_for(stop.wait(), 5)
            except TimeoutError:
                continue


# Mailbox setup and collection are the only operations on the deployed service.
_INGESTION_OPERATIONS: frozenset[OperationName] = frozenset(
    {
        "accounts",
        "resource_options",
        "create",
        "update",
        "delete",
        "grant",
        "grants",
        "reveal",
        "audit",
        "consent_providers",
        "discover",
        "validate_servers",
        "consent_begin",
        "consent_complete",
        "sync",
        "test",
    }
)


def create_app(service: MailService) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/healthz")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/operation")
    async def operation(request: Request) -> JSONResponse:
        supplied = request.headers.getlist("x-extension-key")
        if len(supplied) != 1 or not hmac.compare_digest(
            service.key.encode(), supplied[0].encode()
        ):
            raise HTTPException(403, "Email service access denied")
        try:
            if (
                len(request.headers.getlist("x-extension-tenant")) != 1
                or len(request.headers.getlist("x-extension-user")) != 1
            ):
                raise MailError("FORBIDDEN")
            actor = Principal(
                tenant=request.headers.get("x-extension-tenant", ""),
                user=request.headers.get("x-extension-user", ""),
            )
            body = bytearray()
            async with asyncio.timeout(10):
                async for chunk in request.stream():
                    if len(body) + len(chunk) > 16 * 1024 * 1024:
                        raise HTTPException(413, "Request exceeds limit")
                    body.extend(chunk)
            if request.headers.getlist("x-extension-delegated") not in (
                [],
                ["false"],
            ):
                raise MailError("FORBIDDEN")
            payload = _JSON_OBJECT.validate_json(body)
            name = payload.get("operation")
            with trace.get_tracer(
                "galadril.plugins.utils"
            ).start_as_current_span(
                "utils.email.operation",
                record_exception=False,
                set_status_on_exception=False,
            ):
                if isinstance(name, str) and name.startswith("settings_"):
                    settings = SETTINGS_OPERATION.validate_python(payload)
                    result = await service.configure(actor, settings)
                    name = settings.operation
                else:
                    value = Operation.model_validate(payload)
                    if value.operation not in _INGESTION_OPERATIONS:
                        raise MailError("FORBIDDEN")
                    result = await service.operate(actor, value)
                    name = value.operation
            _OPERATIONS.add(1, {"operation": name, "outcome": "success"})
            return JSONResponse(
                result,
                headers={"cache-control": "no-store", "pragma": "no-cache"},
            )
        except HTTPException:
            raise
        except ValidationError:
            raise HTTPException(422, "Invalid email request") from None
        except MailError as error:
            status = (
                403
                if str(error) == "FORBIDDEN"
                else 409
                if str(error) == "CONFLICT"
                else 400
            )
            raise HTTPException(
                status,
                str(error)
                if str(error)
                in {
                    "AUTHENTICATION_FAILED",
                    "TLS_FAILED",
                    "CONNECTION_UNAVAILABLE",
                }
                else "Email permission denied"
                if status == 403
                else "Email operation rejected; review mailbox configuration",
            ) from None
        except Exception:
            logger.warning("utils.email.operation_failed")
            raise HTTPException(503, "Email operation unavailable") from None

    return app


class _WorkerKeyring(BaseModel):
    active: str
    keys: dict[str, str] = Field(repr=False)


class _IngestionDeployment(BaseModel):
    settings: IngestionSettings
    token_file: Path


def _read_private_config[T](
    path: str, schema: TypeAdapter[T], rejection: str
) -> T:
    try:
        return schema.validate_json(Path(path).read_bytes())
    except ValidationError:
        raise MailError(rejection) from None


class Worker:
    """Owns the mailbox database and supervises the HTTP server and poller."""

    __slots__ = ("service", "host", "port", "_lock")

    def __init__(self, environment: Mapping[str, str]) -> None:
        path = Path(environment["UTILS_DATABASE_PATH"])
        keyring = _read_private_config(
            environment["UTILS_KEYRING_FILE"],
            TypeAdapter(_WorkerKeyring),
            "Invalid encryption keyring",
        )
        try:
            keys = {
                name: base64.b64decode(value, validate=True)
                for name, value in keyring.keys.items()
            }
        except ValueError:
            raise MailError("Invalid encryption keyring") from None

        oauth_path = environment.get("UTILS_OAUTH_CLIENTS_FILE")
        oauth = (
            _read_private_config(
                oauth_path,
                TypeAdapter(dict[str, OAuthClient]),
                "Invalid OAuth client configuration",
            )
            if oauth_path
            else {}
        )

        ingestion: dict[str, tuple[IngestionSettings, Path]] = {}
        if ingestion_path := environment.get("UTILS_INGESTION_FILE"):
            deployments = _read_private_config(
                ingestion_path,
                TypeAdapter(dict[str, _IngestionDeployment]),
                "Invalid ingestion configuration",
            )
            for tenant, deployment in deployments.items():
                if deployment.settings.tenant_id != tenant:
                    raise MailError("Ingestion tenant mismatch")
                ingestion[tenant] = (deployment.settings, deployment.token_file)

        networks = tuple(
            filter(
                None, environment.get("UTILS_ALLOWED_NETWORKS", "").split(",")
            )
        )
        origins = tuple(
            filter(
                None,
                environment.get("UTILS_INGESTION_STORAGE_ORIGINS", "").split(
                    ","
                ),
            )
        )
        service_key = (
            Path(environment["UTILS_SERVICE_KEY_FILE"]).read_text().strip()
        )
        transport = MailTransport(networks)
        host = environment.get("UTILS_HOST", "127.0.0.1")
        port = int(environment.get("UTILS_PORT", "8095"))
        gateway = environment["UTILS_GATEWAY_URL"]

        # Acquire the process lock before SQLite creates or migrates the database.
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock = path.with_suffix(".lock").open("a")
        try:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise MailError(
                    "Another mail service owns this database"
                ) from None

            store = MailStore(path, keys, keyring.active)
            service = MailService(
                store,
                transport,
                service_key,
                environment["UTILS_SCRIBE_URL"],
                ingestion,
                oauth,
                ingestion_origins=origins,
            )
        except BaseException:
            lock.close()
            raise

        service.gateway = gateway
        self.service, self.host, self.port, self._lock = (
            service,
            host,
            port,
            lock,
        )

    async def run(self, stop: asyncio.Event) -> None:
        """Stop the remaining child and release the database lock on exit.

        Raises:
            RuntimeError: A child returned before shutdown was requested.
        """
        try:
            config = uvicorn.Config(
                create_app(self.service),
                host=self.host,
                port=self.port,
                access_log=False,
                log_config=None,
                timeout_graceful_shutdown=15,
            )
            server = uvicorn.Server(config)
            unexpected_exit: str | None = None
            async with self.service.shared_http_session():
                async with asyncio.TaskGroup() as tasks:
                    serving = tasks.create_task(server.serve())
                    polling = tasks.create_task(self.service.poll(stop))
                    stopping = tasks.create_task(stop.wait())
                    await asyncio.wait(
                        (serving, polling, stopping),
                        return_when=asyncio.FIRST_COMPLETED,
                    )

                    if not stop.is_set():
                        unexpected_exit = (
                            "Utils HTTP server stopped before shutdown"
                            if serving.done()
                            else "Utils mailbox poller stopped before shutdown"
                        )
                        stop.set()
                    server.should_exit = True
            if unexpected_exit is not None:
                raise RuntimeError(unexpected_exit)
        finally:
            self._lock.close()
