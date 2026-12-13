"""Trusted host adapter for the fixed, authenticated instance operations.

Keep this adapter and its credential provider outside isolated plugin workers.
Every call returns a fresh projection. Only the host approves a proposed write.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable, Coroutine, Mapping
from functools import wraps
from typing import Literal, Self
from urllib.parse import urlsplit

import httpx
from galadril_pipeline.capabilities import CapabilityId
from galadril_plugin_sdk.frontend import BusinessContext
from galadril_plugin_sdk.instances import (
    DefinitionPin,
    Instance,
    InstanceBody,
    InstanceCommit,
    InstanceContext,
    InstanceDescription,
    InstanceGraphSearch,
    InstanceHit,
    InstanceId,
    InstanceProposal,
    InstanceSearch,
    ModelContext,
    VaultIntent,
    VaultPseudonym,
)
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    TypeAdapter,
    model_validator,
)

_ID = TypeAdapter(InstanceId)
_ROWS = TypeAdapter(tuple[Instance, ...])
_HITS = TypeAdapter(tuple[InstanceHit, ...])
_OBJECT = TypeAdapter(dict[str, JsonValue])
_ARGS = "($capabilityId:String!,$version:String!,$revision:String!,$workspaceId:String!,$request:JSON!)"
_FIELDS = "(capabilityId:$capabilityId,version:$version,revision:$revision,workspaceId:$workspaceId,request:$request)"
_QUERY = f"query{_ARGS}{{pluginContext{_FIELDS}}}"
_MUTATION = f"mutation{_ARGS}{{commitPluginInstance{_FIELDS}}}"
# GraphQL encodes GOL JSON as a string. Reserve twice the 64 KiB body
# budget per node plus 16 KiB for the escaped pin, scope and envelope.
_PAGE_BYTES = 64 * (2 * 64 + 16) * 1024


class InstanceRejected(RuntimeError):
    """No usable result. Reconcile ambiguous writes with the same request ID."""


def _protected[**P, T](
    fn: Callable[P, Awaitable[T]],
) -> Callable[P, Coroutine[object, None, T]]:
    """Hide all upstream details and preserve cooperative cancellation."""

    @wraps(fn)
    async def run(*args: P.args, **kwargs: P.kwargs) -> T:
        try:
            return await fn(*args, **kwargs)
        except Exception:
            pass
        raise InstanceRejected("Instance operation unavailable")

    return run


class InstanceSettings(BaseModel):
    """Deployment endpoint and expected identity from the authenticated host."""

    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, hide_input_in_errors=True
    )
    gateway_url: str = Field(max_length=2048, repr=False)
    tenant_id: str = Field(min_length=1, max_length=256, repr=False)
    actor_id: str = Field(min_length=1, max_length=256, repr=False)
    capability_id: CapabilityId
    version: str = Field(min_length=1, max_length=64)
    installation_id: InstanceId
    workspace_id: InstanceId
    context: BusinessContext
    timeout_seconds: float = Field(default=15.0, ge=0.001, le=60.0)

    @model_validator(mode="after")
    def endpoint(self) -> Self:
        """Forbid credential-bearing URLs, redirects and alternate API paths."""
        parsed = urlsplit(self.gateway_url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port == 0
            or parsed.path != "/graphql"
            or parsed.query
            or parsed.fragment
            or "\\" in self.gateway_url
            or any(
                ord(char) < 33 or ord(char) > 126 for char in self.gateway_url
            )
        ):
            raise ValueError("Invalid Gateway endpoint")
        return self


class _Envelope(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, hide_input_in_errors=True
    )
    data: dict[str, str] = Field(min_length=1, max_length=1, repr=False)
    errors: list[JsonValue] = Field(
        default_factory=list, max_length=0, repr=False
    )


def _canonical(value: JsonValue) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        allow_nan=False,
        separators=(",", ":"),
    )


def _body(body: InstanceBody) -> str:
    return _canonical(_OBJECT.validate_json(body.model_dump_json()))


class GatewayInstances:
    """Issue only fixed Gateway operations against one exact installation."""

    def __init__(
        self,
        settings: InstanceSettings,
        http: httpx.AsyncClient,
        token: Callable[[], Awaitable[str]],
    ) -> None:
        self._settings = settings
        self._http = http
        self._token = token

    async def _invoke(
        self, request: dict[str, JsonValue], *, write: bool = False
    ) -> str:
        settings = self._settings
        encoded = _canonical(request)
        if len(encoded.encode()) > 128 * 1024:
            raise InstanceRejected()
        page = request.get("operation") in (
            "search",
            "context",
            "model_context",
        )
        payload = await self._send(
            "/graphql",
            {
                "query": _MUTATION if write else _QUERY,
                "variables": {
                    "capabilityId": settings.capability_id,
                    "version": settings.version,
                    "revision": settings.installation_id,
                    "workspaceId": settings.workspace_id,
                    "request": encoded,
                },
            },
            limit=_PAGE_BYTES if page else 4 * 1024 * 1024,
        )
        result = _Envelope.model_validate_json(payload)
        return result.data["commitPluginInstance" if write else "pluginContext"]

    async def _send(
        self,
        path: Literal["/graphql", "/plugin-vault/v1"],
        payload: dict[str, JsonValue],
        *,
        limit: int,
    ) -> bytearray:
        settings = self._settings
        async with asyncio.timeout(settings.timeout_seconds):
            token = await self._token()
            if not token or any(ord(ch) < 33 or ord(ch) > 126 for ch in token):
                raise InstanceRejected()
            message = httpx.Request(
                "POST",
                httpx.URL(settings.gateway_url).copy_with(path=path),
                headers={
                    "authorization": f"Bearer {token}",
                    "cache-control": "no-store",
                    "accept-encoding": "identity",
                },
                json=payload,
            )
            response = await self._http.send(
                message, stream=True, auth=None, follow_redirects=False
            )
            try:
                if (
                    response.status_code != 200
                    or response.headers.get("content-encoding", "identity")
                    != "identity"
                ):
                    raise InstanceRejected()
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > limit:
                        raise InstanceRejected()
                    body.extend(chunk)
                return body
            finally:
                await response.aclose()

    @_protected
    async def pseudonymize(
        self, intent: VaultIntent, identifier: str
    ) -> VaultPseudonym:
        """Ask the authenticated owner's Gateway to compute a pseudonym."""
        intent = VaultIntent.model_validate(intent)
        settings = self._settings
        if (
            intent.purpose != "service_use"
            or not 1 <= len(identifier.encode()) <= 1024
            or not any(
                slot.slot == intent.slot
                and slot.kind == "secret"
                and "service_use" in slot.purposes
                for slot in settings.context.vault
            )
        ):
            raise InstanceRejected()
        payload = await self._send(
            "/plugin-vault/v1",
            {
                "capability_id": settings.capability_id,
                "version": settings.version,
                "installation_id": settings.installation_id,
                "workspace_id": settings.workspace_id,
                "resource_id": intent.resource_id,
                "slot": intent.slot,
                "command": {
                    "operation": "pseudonymize",
                    "identifier": identifier,
                    "reference": intent.secret.reference,
                    "revision": intent.secret.revision,
                },
            },
            limit=4096,
        )
        result = VaultPseudonym.model_validate_json(payload)
        if (
            result.reference != intent.secret.reference
            or result.revision != intent.secret.revision
        ):
            raise InstanceRejected()
        return result

    def _symbol(self, symbol: str) -> Literal["entity", "relation"]:
        context = self._settings.context
        if symbol in context.roots:
            return "entity"
        if symbol in context.relations:
            return "relation"
        raise InstanceRejected()

    def _pin(self, pin: DefinitionPin) -> None:
        if (
            pin.ontology_id != self._settings.context.ontology_id
            or self._symbol(pin.symbol) != pin.kind
        ):
            raise InstanceRejected()

    def _scope(self, row: Instance) -> None:
        settings = self._settings
        self._pin(row.definition)
        if (
            row.tenant_id != settings.tenant_id
            or row.actor_id != settings.actor_id
            or row.workspace_id != settings.workspace_id
            or row.installation_id != settings.installation_id
            or (row.body.documents and not settings.context.documents)
        ):
            raise InstanceRejected()

    @_protected
    async def describe(self, symbol: str) -> InstanceDescription:
        """Resolve the current generation before constructing a new write."""
        kind = self._symbol(symbol)
        result = InstanceDescription.model_validate_json(
            await self._invoke({"operation": "describe", "symbol": symbol})
        )
        self._pin(result.definition)
        if (
            result.definition.symbol != symbol
            or result.projection.name != symbol
            or result.projection.kind != kind
        ):
            raise InstanceRejected()
        return result

    @_protected
    async def get(self, instance_id: str) -> Instance:
        """Read one authorized revision without caching its payload."""
        row = Instance.model_validate_json(
            await self._invoke(
                {
                    "operation": "get",
                    "instance_id": _ID.validate_python(instance_id),
                }
            )
        )
        self._scope(row)
        if row.instance_id != instance_id:
            raise InstanceRejected()
        return row

    @_protected
    async def search(self, query: InstanceSearch) -> tuple[Instance, ...]:
        """Run an exact, bounded structured query."""
        query = InstanceSearch.model_validate(query)
        self._symbol(query.symbol)
        context = self._settings.context
        if query.limit > context.max_nodes or (
            query.document_id and not context.documents
        ):
            raise InstanceRejected()
        request = _OBJECT.validate_json(
            query.model_dump_json(exclude_none=True)
        )
        rows = _ROWS.validate_json(
            await self._invoke({"operation": "search", **request})
        )
        if len(rows) > query.limit or len(
            {row.instance_id for row in rows}
        ) != len(rows):
            raise InstanceRejected()
        for row in rows:
            self._scope(row)
            if (
                row.definition.symbol != query.symbol
                or (
                    query.document_id
                    and query.document_id not in row.body.documents
                )
                or any(
                    k not in row.body.fields
                    or _canonical(row.body.fields[k]) != _canonical(v)
                    for k, v in query.fields.items()
                )
            ):
                raise InstanceRejected()
        return rows

    @_protected
    async def graph_search(
        self, query: InstanceGraphSearch
    ) -> tuple[InstanceHit, ...]:
        """Read a fresh ordinal ranking. Use get for any later disclosure."""
        query = InstanceGraphSearch.model_validate(query)
        if query.limit > self._settings.context.max_nodes:
            raise InstanceRejected()
        request = _OBJECT.validate_json(query.model_dump_json())
        hits = _HITS.validate_json(
            await self._invoke({"operation": "graph_search", **request})
        )
        if (
            not 1 <= len(hits) <= query.limit
            or len({hit.instance_id for hit in hits}) != len(hits)
            or any(hit.rank != rank for rank, hit in enumerate(hits, 1))
        ):
            raise InstanceRejected()
        return hits

    async def _context[T: InstanceContext](
        self, instance_id: str, projection: type[T]
    ) -> T:
        operation = "model_context" if projection is ModelContext else "context"
        context = projection.model_validate_json(
            await self._invoke(
                {
                    "operation": operation,
                    "instance_id": _ID.validate_python(instance_id),
                }
            )
        )
        if len(context.instances) > self._settings.context.max_nodes or not any(
            row.instance_id == instance_id and row.definition.kind == "entity"
            for row in context.instances
        ):
            raise InstanceRejected()
        for row in context.instances:
            self._scope(row)
            if row.state != "active":
                raise InstanceRejected()
        return context

    @_protected
    async def context(self, instance_id: str) -> InstanceContext:
        """Read a human-facing projection, never for model disclosure."""
        return await self._context(instance_id, InstanceContext)

    @_protected
    async def model_context(self, instance_id: str) -> ModelContext:
        """Request independent model authorization with no human fallback."""
        return await self._context(instance_id, ModelContext)

    @_protected
    async def commit(self, command: InstanceCommit) -> Instance:
        """Submit an authorized write with CAS and explicit idempotency."""
        command = InstanceCommit.model_validate(command)
        self._pin(command.definition)
        if command.migrate_from is not None:
            self._pin(command.migrate_from)
        if command.body.documents and not self._settings.context.documents:
            raise InstanceRejected()
        request = _OBJECT.validate_json(
            command.model_dump_json(exclude_none=True)
        )
        row = Instance.model_validate_json(
            await self._invoke(request, write=True)
        )
        self._scope(row)
        if (
            row.instance_id != command.instance_id
            or row.revision != command.expected_revision + 1
            or row.state != command.state
            or row.definition != command.definition
            or _body(row.body) != _body(command.body)
        ):
            raise InstanceRejected()
        return row

    @_protected
    async def commit_proposal(
        self,
        result: Mapping[str, JsonValue],
        *,
        output_key: str,
        approved: InstanceCommit,
    ) -> Instance:
        """Match one pinned Vision output to a separately reviewed host command.

        The trusted caller supplies the approved release's output key and
        command. Proposals cannot authorize retirement or generation migration.
        """
        outputs = result.get("algorithm_results")
        if (
            not isinstance(outputs, dict)
            or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,63}", output_key)
            or approved.state != "active"
            or approved.migrate_from is not None
        ):
            raise InstanceRejected()
        candidate = InstanceProposal.model_validate_json(
            _canonical(outputs[output_key])
        )
        if candidate.symbol != approved.definition.symbol or _body(
            candidate.body
        ) != _body(approved.body):
            raise InstanceRejected()
        return await self.commit(approved)
