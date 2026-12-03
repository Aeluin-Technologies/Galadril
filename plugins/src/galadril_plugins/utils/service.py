"""Explicitly deployed mail service; model calls never acquire secret authority."""

from __future__ import annotations

import asyncio
import base64
import fcntl
import hashlib
import hmac
import json
import time
from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from galadril_plugins.ingestion import IngestionClient, IngestionSettings
from galadril_plugins.utils.autoconfig import AutoConfiguration
from galadril_plugins.utils.contacts import (
    Contact,
    ContactPage,
    ZimbraDirectory,
)
from galadril_plugins.utils.discovery import (
    Discovery,
    DNSResolver,
    normalize_domain,
)
from galadril_plugins.utils.mime import compose_reply
from galadril_plugins.utils.models import (
    DEFAULT_SIGNATURE,
    ConnectionInput,
    Contract,
    Credentials,
    DeployedMailPipeline,
    DraftInput,
    EmailContextOptions,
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
_GATEWAY_AUTHORIZATION_SCHEMA = TypeAdapter(dict[str, JsonValue])


class ServerSettings(Contract):
    imap_host: str = Field(default="", max_length=253)
    smtp_host: str = Field(min_length=1, max_length=253)
    smtp_port: SmtpPort = 465

    @field_validator("imap_host", "smtp_host")
    @classmethod
    def hostname(cls, value: str) -> str:
        if "@" in value:
            raise ValueError("Mail servers require a hostname")
        return normalize_domain(value) if value else ""


class Operation(Contract):
    operation: Literal[
        "accounts",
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
        "oauth_start",
        "oauth_finish",
        "providers",
        "discover",
        "validate_servers",
        "tracking_status",
        "proposal_status",
        "opens",
    ]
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
        allowed_by_operation: dict[str, set[str]] = {
            "accounts": set(),
            "contacts": {"account", "query"},
            "providers": set(),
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
            "oauth_start": {"provider", "address"},
            "oauth_finish": {"state", "code"},
        }
        allowed = allowed_by_operation.get(self.operation, {"account"})
        if self.model_fields_set - {"operation"} - allowed:
            raise ValueError("Unexpected operation fields")
        if (
            self.operation
            not in {
                "accounts",
                "contacts",
                "providers",
                "create",
                "oauth_start",
                "oauth_finish",
                "discover",
                "validate_servers",
                "tracking_status",
                "proposal_status",
            }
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


class OpeningSignal(Contract):
    token: str = Field(pattern=r"^[a-f0-9]{64}$")
    ip: str = Field(min_length=1, max_length=45)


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
            request["account_id"] = account

        body = bytearray()
        async with self.http() as http:
            async with http.stream(
                "POST",
                gateway.rstrip("/") + "/internal/utils/authorize",
                headers={
                    "x-utils-key": self.key,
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
            return _GATEWAY_AUTHORIZATION_SCHEMA.validate_json(body)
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
        """The immutable binding and canonical mailbox state remain authoritative at the effect boundary."""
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
            if (
                request.decision_id is not None
                or policy is not None
                and policy.decision_required
            ):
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
                    return {"status": "not_required"}
                if decision.get("id") != request.draft_id:
                    raise MailError("FORBIDDEN")
            profile = await asyncio.to_thread(self.store.profile, actor, sender)
            if policy is None and (
                profile is None or profile.pipeline != binding
            ):
                raise MailError("Pipeline email binding changed")
            profile = profile or ResponseProfile(model="pipeline")
            if policy:
                profile = profile.model_copy(
                    update={
                        "mode": policy.mode,
                        "allowed_senders": (message.sender,),
                    }
                )
            source_id = hashlib.sha256(message.message_id.encode()).hexdigest()
            if request.draft_id is None and await asyncio.to_thread(
                self.store.has_response, actor, sender, source_id
            ):
                return {"status": "already_processed"}
            if profile.allowed_senders and message.sender.casefold() not in {
                sender.casefold() for sender in profile.allowed_senders
            }:
                return {"status": "sender_not_selected"}
            if not message.reply_allowed:
                return {"status": "reply_not_allowed"}
            if request.draft_id is not None:
                draft = await asyncio.to_thread(
                    self.store.draft,
                    actor,
                    sender,
                    request.draft_id,
                    "use",
                )
                if (
                    draft.get("source_id") != source_id
                    or draft.get("automatic") is not True
                ):
                    raise MailError(
                        "Pipeline draft does not match the source message"
                    )
                _verify_attachment_source(draft, request)
                if draft.get("status") == "sent":
                    return {"status": "already_processed"}
            else:
                draft = await self.generate(
                    actor,
                    request.account_id,
                    request.email_id,
                    automatic=True,
                    sender_account=sender,
                )
            draft_id = draft.get("id")
            if not isinstance(draft_id, str):
                raise MailError("Pipeline draft unavailable")
            if profile.mode == "automatic":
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
                    return {"status": "approval_required"}
                await self.pipeline_context(request)
                await self.send(actor, sender, draft_id, 1)
            await asyncio.to_thread(
                self.store.processed,
                actor,
                request.account_id,
                request.email_id,
            )
            return {
                "status": "sent" if profile.mode == "automatic" else "draft"
            }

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
        message = await asyncio.to_thread(
            self.store.message, actor, identifier, message_id
        )
        if automatic and message.historical:
            raise MailError(
                "Historical messages require manual reply generation"
            )
        indices = composition.source_attachment_indices if composition else ()
        if any(index > len(message.attachments) for index in indices):
            raise MailError("Selected source attachment unavailable")
        attachments = tuple(message.attachments[index - 1] for index in indices)
        if sum(len(item.content) for item in attachments) > 14 * 1024 * 1024:
            raise MailError("Selected source attachments exceed mail limit")
        sender = sender_account or identifier
        profile = await asyncio.to_thread(self.store.profile, actor, sender)
        if profile is None:
            if sender_account is None:
                raise MailError("Configure a Scribe response profile first")
            profile = ResponseProfile(
                model=(composition.model_alias if composition else "")
                or "pipeline"
            )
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
                "allow_no_reply": bool(
                    composition and composition.decide_reply
                ),
            }
            async with self.http() as http:
                response = await http.post(
                    self.scribe + "/utils/draft",
                    headers={"x-utils-key": self.key},
                    json=request,
                )
            if response.status_code != 200 or len(response.content) > 65536:
                raise MailError("Scribe email generation unavailable")
            from pydantic import TypeAdapter

            result = TypeAdapter(dict[str, JsonValue]).validate_json(
                response.content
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
                existing = await asyncio.to_thread(
                    self.store.response_draft, actor, sender, source_id
                )
                if existing is not None:
                    content = existing.get("content")
                    if not isinstance(content, dict) or content.get(
                        "reply_source"
                    ) != {"account": identifier, "message": message_id}:
                        raise MailError("Reply source identity conflict")
                    return existing
            body = result.get("body")
            if not isinstance(body, str) or not body or len(body) > 16384:
                raise MailError("Invalid Scribe draft")
            if automatic and contains_contact_address(body):
                logger.warning("utils.email.reply_contact_address_blocked")
                raise MailError("Automatic reply contains a contact address")
        draft = DraftInput(
            reply_source=ReplySource(account=identifier, message=message_id),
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
        category = result.get("category")
        if isinstance(category, str):
            await asyncio.to_thread(
                self.store.label,
                actor,
                identifier,
                message_id,
                category[:128],
                "use",
            )
        saved["analysis"] = {
            "summary": str(result.get("summary", ""))[:4096],
            "model": str(result.get("model", ""))[:128],
        }
        await asyncio.to_thread(
            self.store.record_analysis,
            actor,
            identifier,
            message_id,
            str(result.get("model", "")),
            str(result.get("summary", "")),
        )
        return saved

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
        profile = await asyncio.to_thread(self.store.profile, actor, identifier)
        if profile and profile.pipeline is None and profile.mode != "draft":
            for message_id, message in await asyncio.to_thread(
                self.store.pending, actor, identifier
            ):
                source_id = hashlib.sha256(
                    message.message_id.encode()
                ).hexdigest()
                if not await asyncio.to_thread(
                    self.store.has_response, actor, identifier, source_id
                ):
                    draft = await self.generate(
                        actor, identifier, message_id, automatic=True
                    )
                    if profile.mode == "automatic" and isinstance(
                        draft["id"], str
                    ):
                        try:
                            await asyncio.to_thread(
                                self.store.approve_automatic,
                                actor,
                                identifier,
                                draft["id"],
                                message,
                            )
                        except MailError:
                            logger.info("utils.email.human_approval_required")
                        else:
                            await self.send(actor, identifier, draft["id"], 1)
                await asyncio.to_thread(
                    self.store.processed, actor, identifier, message_id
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
                + "/internal/utils/ingestion",
                storage_origins=self.ingestion_origins,
                tenant_id=actor.tenant,
                subject=actor.user,
                group_id="email",
            )
            token_file = None
        else:
            raise MailError("Tenant ingestion has not been configured")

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
                # Stable names make re-delivery overwrite the same authorized source.
                envelope = {
                    "content": message.body,
                    "metadata": {
                        "source_kind": "email",
                        "historical": message.historical,
                        "reference": message.thread_reference
                        or message.reference,
                        "message_reference": message.reference,
                        "thread_number": message.thread_number,
                        "account_id": identifier,
                        "email_id": key,
                        "message_id": message.message_id,
                        "thread_id": message.thread_id,
                        "sender": message.sender,
                        "recipients": message.recipients,
                        "subject": message.subject,
                        "date": message.date,
                        "references": message.references,
                        "in_reply_to": message.in_reply_to,
                        "attachments": [
                            {
                                "name": attachment.name,
                                "content_type": attachment.content_type,
                                "source_name": f"email-{identifier}-{key}-attachment-{index}",
                            }
                            for index, attachment in enumerate(
                                message.attachments
                            )
                        ],
                    },
                }
                for index, attachment in enumerate(message.attachments):
                    await client.upload(
                        base64.b64decode(attachment.content, validate=True),
                        name=f"email-{identifier}-{key}-attachment-{index}",
                        content_type=attachment.content_type,
                    )
                receipt = await client.upload(
                    json.dumps(envelope, ensure_ascii=False).encode(),
                    name=f"email-{identifier}-{key}.json",
                    content_type="application/json",
                )
                await asyncio.to_thread(
                    self.store.mark_ingested,
                    actor,
                    identifier,
                    key,
                    source_key=receipt.key,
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
        thread = await asyncio.to_thread(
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
            message = await asyncio.to_thread(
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
                    evidence = await self.attachment_text(
                        actor, account, key, index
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
        await asyncio.to_thread(self.store.connection, actor, account, "read")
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
        message = await asyncio.to_thread(
            self.store.message, actor, account, message_id
        )
        if not 0 <= index < len(message.attachments):
            raise MailError("Attachment unavailable")
        attachment = message.attachments[index]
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
                    self.scribe + "/utils/parse",
                    headers={"x-utils-key": self.key},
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
        await asyncio.to_thread(self.store.connection, actor, account, "read")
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
        if delegated and value.operation not in {
            "accounts",
            "contacts",
            "messages",
            "message",
            "thread",
            "attachment",
            "drafts",
            "draft",
            "proposal_status",
            "save_draft",
            "label",
        }:
            raise MailError("FORBIDDEN")
        if value.operation == "contacts":
            return (
                await self.search_contacts(actor, value.query, value.account)
            ).model_dump(mode="json")
        if delegated and value.content and value.content.track_opens:
            raise MailError("FORBIDDEN")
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
        if value.operation == "accounts":
            accounts = await asyncio.to_thread(self.store.accounts, actor)
            if delegated:
                return [
                    {"id": item["id"], "rights": item["rights"]}
                    for item in accounts
                ]
            return [item for item in accounts]
        if value.operation == "providers":
            return list(self.oauth.clients)
        if value.operation == "discover" and value.domain:
            async with self._semaphore:
                result = await self.discovery.discover(value.domain)
                return result.model_dump(mode="json")
        if value.operation == "validate_servers" and value.servers:
            async with self._semaphore:
                await asyncio.to_thread(
                    self.transport.validate_servers,
                    value.servers.imap_host,
                    value.servers.smtp_host,
                    value.servers.smtp_port,
                )
            return {"ok": True}
        if value.operation == "oauth_start" and value.provider:
            validate_address(value.address)
            return {
                "url": await asyncio.to_thread(
                    self.oauth.start, actor, value.provider, value.address
                )
            }
        if value.operation == "oauth_finish" and value.state and value.code:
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
                smtp_host="smtp.gmail.com"
                if provider == "google"
                else "smtp.office365.com",
                smtp_port=465 if provider == "google" else 587,
            )
            await asyncio.to_thread(self.transport.test, config, credentials)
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
        identifier = value.account
        if identifier is None:
            raise MailError("Invalid email operation")
        # Authorize before creating per-account locks; all writes and remote effects serialize.
        required: dict[str, Right] = {
            "delete": "delete",
            "reveal": "reveal",
            "grant": "share",
            "grants": "share",
            "update": "edit",
            "save_profile": "edit",
            "messages": "read",
            "message": "read",
            "thread": "read",
            "attachment": "read",
            "drafts_page": "read",
            "drafts": "read",
            "draft": "read",
            "audit": "share",
            "opens": "read",
            "approve": "approve",
            "send": "send",
            "label": "edit",
        }
        await asyncio.to_thread(
            self.store.require_account_right,
            actor,
            identifier,
            required.get(value.operation, "use"),
        )
        async with self._semaphore, self.lock(actor, identifier):
            match value.operation:
                case "opens" if value.draft:
                    return await asyncio.to_thread(
                        self.tracking.history,
                        actor,
                        identifier,
                        value.draft,
                        before=value.before,
                    )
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
                    return [
                        item
                        for item in await asyncio.to_thread(
                            self.store.grants, actor, identifier
                        )
                    ]
                case "messages":
                    return await asyncio.to_thread(
                        self.store.message_page,
                        actor,
                        identifier,
                        query=value.query,
                        before=value.before,
                    )
                case "message" if value.message:
                    message = await asyncio.to_thread(
                        self.store.message, actor, identifier, value.message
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
                    result = message.model_dump(mode="json")
                    if delegated or "offset" in value.model_fields_set:
                        end = min(value.offset + 16384, len(message.body))
                        result["body"] = message.body[value.offset : end]
                        result["next_offset"] = (
                            end if end < len(message.body) else 0
                        )
                    return result
                case "drafts":
                    return [
                        item
                        for item in await asyncio.to_thread(
                            self.store.drafts, actor, identifier
                        )
                    ]
                case "thread" if value.message:
                    return await asyncio.to_thread(
                        self.store.thread, actor, identifier, value.message
                    )
                case "attachment" if (
                    value.message and value.attachment is not None
                ):
                    return await self.attachment_text(
                        actor,
                        identifier,
                        value.message,
                        value.attachment,
                        value.offset,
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
                    await self.send(
                        actor, identifier, value.draft, value.revision
                    )
                case "generate" if value.message:
                    return await self.generate(actor, identifier, value.message)
                case "profile":
                    profile = await asyncio.to_thread(
                        self.store.profile, actor, identifier
                    )
                    return profile.model_dump(mode="json") if profile else None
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
                    config, credentials = await self.credentials(
                        actor, identifier, "use"
                    )
                    try:
                        await asyncio.to_thread(
                            self.transport.test, config, credentials
                        )
                    except SmtpAuthenticationError:
                        await asyncio.to_thread(
                            self.store.sending_status,
                            actor,
                            identifier,
                            "authentication_failed",
                        )
                        logger.warning("utils.email.smtp_authentication_failed")
                        raise
                    await asyncio.to_thread(
                        self.store.sending_status, actor, identifier, "verified"
                    )
                case "label" if value.message:
                    await asyncio.to_thread(
                        self.store.label,
                        actor,
                        identifier,
                        value.message,
                        value.label,
                    )
                case "audit":
                    return [
                        item
                        for item in await asyncio.to_thread(
                            self.store.audit, actor, identifier
                        )
                    ]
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


def create_app(service: MailService) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/healthz")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/pipeline/decide")
    async def pipeline_decide(request: Request) -> JSONResponse:
        supplied = request.headers.getlist("x-utils-key")
        if len(supplied) != 1 or not hmac.compare_digest(
            service.key, supplied[0]
        ):
            raise HTTPException(403, "Email pipeline unavailable")
        try:
            async with service.pipeline_budget(150):
                body = bytearray()
                async for chunk in request.stream():
                    if len(body) + len(chunk) > 8192:
                        raise HTTPException(413, "Request exceeds limit")
                    body.extend(chunk)
                result = await service.pipeline_decide(
                    PipelineDecision.model_validate_json(body)
                )
        except (MailError, ValueError, TimeoutError):
            logger.warning("utils.email.pipeline_decision_refused")
            raise HTTPException(403, "Email pipeline unavailable") from None
        _OPERATIONS.add(
            1,
            {
                "operation": "pipeline_decide",
                "outcome": "not_required"
                if result.get("status") == "not_required"
                else "prepared",
            },
        )
        return JSONResponse(result, headers={"cache-control": "no-store"})

    @app.post("/pipeline/context")
    async def pipeline_context(request: Request) -> JSONResponse:
        supplied = request.headers.getlist("x-utils-key")
        if len(supplied) != 1 or not hmac.compare_digest(
            service.key, supplied[0]
        ):
            raise HTTPException(403, "Email pipeline unavailable")
        try:
            async with service.pipeline_budget(120):
                body = bytearray()
                async for chunk in request.stream():
                    if len(body) + len(chunk) > 4096:
                        raise HTTPException(413, "Request exceeds limit")
                    body.extend(chunk)
                result = await service.pipeline_snapshot(
                    PipelineSnapshot.model_validate_json(body)
                )
        except (MailError, ValueError, TimeoutError):
            logger.warning("utils.email.pipeline_context_refused")
            raise HTTPException(403, "Email pipeline unavailable") from None
        _OPERATIONS.add(1, {"operation": "pipeline_context", "outcome": "read"})
        return JSONResponse(result, headers={"cache-control": "no-store"})

    @app.post("/tracking/open")
    async def opened(request: Request) -> JSONResponse:
        supplied = request.headers.getlist("x-email-tracking-key")
        if (
            not service.tracking_key
            or len(supplied) != 1
            or not hmac.compare_digest(service.tracking_key, supplied[0])
        ):
            raise HTTPException(403, "Email service access denied")
        body = bytearray()
        async with asyncio.timeout(3):
            async for chunk in request.stream():
                if len(body) + len(chunk) > 1024:
                    raise HTTPException(413, "Request exceeds limit")
                body.extend(chunk)
        try:
            signal = OpeningSignal.model_validate_json(body)
        except ValidationError:
            raise HTTPException(422, "Invalid opening signal") from None
        await asyncio.to_thread(
            service.tracking.record, signal.token, signal.ip
        )
        _OPERATIONS.add(
            1, {"operation": "opening_signal", "outcome": "received"}
        )
        return JSONResponse({"ok": True}, headers={"cache-control": "no-store"})

    @app.post("/pipeline/compose")
    async def pipeline_compose(request: Request) -> JSONResponse:
        supplied = request.headers.getlist("x-utils-key")
        if len(supplied) != 1 or not hmac.compare_digest(
            service.key, supplied[0]
        ):
            raise HTTPException(403, "Email pipeline unavailable")
        body = bytearray()
        async with asyncio.timeout(10):
            async for chunk in request.stream():
                if len(body) + len(chunk) > 24576:
                    raise HTTPException(413, "Request exceeds limit")
                body.extend(chunk)
        try:
            result = await service.pipeline_compose(
                PipelineCompose.model_validate_json(body)
            )
        except (MailError, ValueError):
            logger.warning("utils.email.pipeline_compose_refused")
            raise HTTPException(403, "Email pipeline unavailable") from None
        _OPERATIONS.add(
            1, {"operation": "pipeline_compose", "outcome": "prepared"}
        )
        return JSONResponse(result, headers={"cache-control": "no-store"})

    @app.post("/pipeline/reply")
    async def pipeline_reply(request: Request) -> JSONResponse:
        supplied = request.headers.getlist("x-utils-key")
        if len(supplied) != 1 or not hmac.compare_digest(
            service.key, supplied[0]
        ):
            raise HTTPException(403, "Email pipeline unavailable")
        body = bytearray()
        async with asyncio.timeout(10):
            async for chunk in request.stream():
                if len(body) + len(chunk) > 4096:
                    raise HTTPException(413, "Request exceeds limit")
                body.extend(chunk)
        try:
            result = await service.pipeline_reply(
                PipelineMail.model_validate_json(body)
            )
        except (MailError, ValueError):
            logger.warning("utils.email.pipeline_refused")
            raise HTTPException(403, "Email pipeline unavailable") from None
        return JSONResponse(result, headers={"cache-control": "no-store"})

    @app.post("/operation")
    async def operation(request: Request) -> JSONResponse:
        supplied = request.headers.getlist("x-utils-key")
        if len(supplied) != 1 or not hmac.compare_digest(
            service.key, supplied[0]
        ):
            raise HTTPException(403, "Email service access denied")
        try:
            if (
                len(request.headers.getlist("x-utils-tenant")) != 1
                or len(request.headers.getlist("x-utils-user")) != 1
            ):
                raise MailError("FORBIDDEN")
            actor = Principal(
                tenant=request.headers.get("x-utils-tenant", ""),
                user=request.headers.get("x-utils-user", ""),
            )
            body = bytearray()
            async with asyncio.timeout(10):
                async for chunk in request.stream():
                    if len(body) + len(chunk) > 16 * 1024 * 1024:
                        raise HTTPException(413, "Request exceeds limit")
                    body.extend(chunk)
            value = Operation.model_validate_json(body)
            with trace.get_tracer(
                "galadril.plugins.utils"
            ).start_as_current_span(
                "utils.email.operation",
                record_exception=False,
                set_status_on_exception=False,
            ):
                result = await service.operate(
                    actor,
                    value,
                    delegated=request.headers.get("x-utils-delegated")
                    == "true",
                )
            _OPERATIONS.add(
                1, {"operation": value.operation, "outcome": "success"}
            )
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
                else "Email operation rejected; review configuration or delivery status",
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
        tracking_key_path = environment.get("UTILS_TRACKING_KEY_FILE")
        tracking_key = (
            Path(tracking_key_path).read_text().strip()
            if tracking_key_path
            else ""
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
                tracking_origin=environment.get(
                    "UTILS_TRACKING_PUBLIC_URL", ""
                ),
                tracking_key=tracking_key,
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
