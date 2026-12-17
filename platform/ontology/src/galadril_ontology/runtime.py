"""Bind immutable projections while Gateway owns calculation provenance."""

from __future__ import annotations

import asyncio
import hashlib
from abc import abstractmethod
from collections.abc import AsyncGenerator, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Literal, Protocol, runtime_checkable
from uuid import UUID

import orjson
from opentelemetry import trace
from pydantic import JsonValue
from structlog.stdlib import get_logger

from .contracts import (
    GolBlockContract,
    GolEffect,
    GolLease,
    GolOperation,
    GolRequest,
)
from .effect_deadline import RemoteEffect
from .errors import GolDenied
from .identity import normalize_tenant_id

logger = get_logger(__name__)
tracer = trace.get_tracer(__name__)


class RuntimeGateway(Protocol):
    async def open(self, request: GolRequest, admission: str) -> GolLease: ...
    async def resume(
        self, request: GolRequest, lineage: str, command_id: UUID
    ) -> str: ...
    def protected(
        self,
        request: GolRequest,
        selected: GolLease,
        admission: str,
        *,
        effects: Sequence[GolEffect],
    ) -> AbstractAsyncContextManager[tuple[str | None, ...]]: ...
    def authorized_reads(
        self,
        request: GolRequest,
        selected: GolLease,
        admission: str,
        *,
        effects: Sequence[GolEffect],
    ) -> AbstractAsyncContextManager[tuple[bool, ...]]: ...


@runtime_checkable
class PartitionReader(Protocol):
    """The host resolves the immutable published source, never a worker query."""

    @abstractmethod
    async def partition_read(
        self,
        request: GolRequest,
        lease: GolLease,
        admission: str,
        operation: Literal["scope", "result"],
    ) -> dict[str, JsonValue]:
        """Resolve the scope or prior result under this lease and admission."""


@runtime_checkable
class RemoteTransferGateway(Protocol):
    """The transport can retain a permit after an unconfirmed remote effect."""

    def protected_remote(
        self,
        request: GolRequest,
        selected: GolLease,
        admission: str,
        *,
        effects: Sequence[GolEffect],
        remote_effect: RemoteEffect,
    ) -> AbstractAsyncContextManager[tuple[str | None, ...]]: ...


@dataclass(slots=True)
class BoundCalculation:
    """Calculation inherited by child tasks while its owning scope is live."""

    manager: GolRuntimeManager
    request: GolRequest
    lease: GolLease
    contract: GolBlockContract
    admission: str = field(repr=False)
    active: bool = field(default=True, init=False)


_ACTIVE: ContextVar[BoundCalculation | None] = ContextVar(
    "gol_admitted_calculation", default=None
)


def _current_calculation() -> BoundCalculation | None:
    bound = _ACTIVE.get()
    return bound if bound is not None and bound.active else None


def active_gol_lease() -> GolLease | None:
    """Return the lease only while its owning scope is live."""
    bound = _current_calculation()
    return bound.lease if bound is not None else None


def active_gol_source_object_id() -> str | None:
    """Return the request source while its calculation scope is live.

    The source identifies the bound observation. Effects still require a permit.
    """
    bound = _current_calculation()
    return bound.request.source_object_id if bound is not None else None


@dataclass(slots=True)
class _HeldBatch:
    manager: GolRuntimeManager
    effects: tuple[bytes, ...]
    receipts: tuple[str | None, ...]
    owner_task: asyncio.Task[object] | None
    active: bool = True


_EFFECT_ACTIVE: ContextVar[_HeldBatch | None] = ContextVar(
    "gol_effect_active", default=None
)


def scoped_instance_id(local_id: str) -> str:
    """Scopes newly created values without renaming existing resolved entities."""
    bound = _current_calculation()
    if bound is None or not local_id or len(local_id) > 512:
        raise GolDenied("GOL instance identity unavailable")
    return (
        "gol:"
        + hashlib.sha256(bound.request.source_object_id.encode()).hexdigest()
        + ":"
        + hashlib.sha256(local_id.encode()).hexdigest()
    )


def make_gol_state_effect(
    *,
    operation: GolOperation,
    tenant_id: str,
    destination: str,
    purpose: str,
    proposal: dict[str, JsonValue] | None = None,
    instance_id: str | None = None,
    receipt: str | None = None,
    derived: bool = False,
) -> GolEffect:
    """Selecting an explicit state contract does not acquire permission."""
    bound = _current_calculation()
    if (
        bound is None
        or normalize_tenant_id(tenant_id) != bound.request.tenant_id
    ):
        raise GolDenied("Shared state requires GOL admission")
    target = (
        bound.contract.derived_symbol_key
        if derived
        else bound.contract.state_symbol_key
    )
    if not target:
        raise GolDenied("Shared state requires an explicit GOL contract")
    return GolEffect(
        operation=operation,
        target=target,
        destination=destination,
        purpose=purpose,
        proposal=proposal,
        instanceId=instance_id,
        receipt=receipt,
    )


@asynccontextmanager
async def protected_gol_effects(
    effects: Sequence[GolEffect],
    *,
    tenant_id: str | None = None,
    remote_effect: RemoteEffect | None = None,
) -> AsyncGenerator[tuple[str | None, ...], None]:
    """All effects in a transaction share one host-retained exclusion boundary."""
    bound = _current_calculation()
    if bound is None or (
        tenant_id is not None
        and normalize_tenant_id(tenant_id) != bound.request.tenant_id
    ):
        raise GolDenied("GOL effect unavailable")
    async with bound.manager.protected(
        effects, remote_effect=remote_effect
    ) as receipts:
        yield receipts


@asynccontextmanager
async def authorized_gol_reads(
    effects: Sequence[GolEffect], *, tenant_id: str
) -> AsyncGenerator[tuple[bool, ...], None]:
    """Selects signed reads under one host-owned effect boundary."""
    bound = _current_calculation()
    if (
        bound is None
        or normalize_tenant_id(tenant_id) != bound.request.tenant_id
    ):
        raise GolDenied("GOL read selection unavailable")
    async with bound.manager.authorized_reads(effects) as allowed:
        yield allowed


@asynccontextmanager
async def protected_gol_effect(
    *,
    operation: GolOperation,
    target: str,
    destination: str,
    purpose: str,
    proposal: dict[str, JsonValue] | None = None,
    instance_id: str | None = None,
    receipt: str | None = None,
    tenant_id: str | None = None,
    remote_effect: RemoteEffect | None = None,
) -> AsyncGenerator[str | None, None]:
    """The caller must place its actual I/O inside this scope."""
    effect = GolEffect(
        operation=operation,
        target=target,
        destination=destination,
        purpose=purpose,
        proposal=proposal,
        instanceId=instance_id,
        receipt=receipt,
    )
    async with protected_gol_effects(
        (effect,), tenant_id=tenant_id, remote_effect=remote_effect
    ) as receipts:
        yield next(iter(receipts))


@asynccontextmanager
async def protected_gol_state_effect(
    *,
    operation: GolOperation,
    tenant_id: str,
    destination: str,
    purpose: str,
    proposal: dict[str, JsonValue] | None = None,
    instance_id: str | None = None,
    receipt: str | None = None,
    derived: bool = False,
) -> AsyncGenerator[str | None, None]:
    effect = make_gol_state_effect(
        operation=operation,
        tenant_id=tenant_id,
        destination=destination,
        purpose=purpose,
        proposal=proposal,
        instance_id=instance_id,
        receipt=receipt,
        derived=derived,
    )
    async with protected_gol_effects(
        (effect,), tenant_id=tenant_id
    ) as receipts:
        yield next(iter(receipts))


async def read_partition_scope() -> dict[str, JsonValue]:
    """Resolve the current admitted manifest with fresh source authorization."""
    return await _partition_read("scope")


async def read_partition_result() -> dict[str, JsonValue]:
    """Read the exact signed result selected by this block's deployment."""
    return await _partition_read("result")


async def _partition_read(
    operation: Literal["scope", "result"],
) -> dict[str, JsonValue]:
    bound = _current_calculation()
    if not bound or _EFFECT_ACTIVE.get() is not None:
        raise GolDenied("Missing partition authority")
    return await bound.manager.partition_read(operation)


class GolRuntimeManager:
    """Task-local scope is never proof of independent information provenance."""

    __slots__ = ("_gateway",)

    def __init__(self, gateway: RuntimeGateway) -> None:
        self._gateway = gateway

    async def partition_read(
        self, operation: Literal["scope", "result"]
    ) -> dict[str, JsonValue]:
        """Do not carry a read grant outside its owning calculation."""
        bound = _current_calculation()
        if (
            bound is None
            or bound.manager is not self
            or _EFFECT_ACTIVE.get() is not None
            or not isinstance(self._gateway, PartitionReader)
        ):
            raise GolDenied("Partition authority unavailable")
        result = await self._gateway.partition_read(
            bound.request, bound.lease, bound.admission, operation
        )
        if _current_calculation() is not bound:
            raise GolDenied("Partition authority expired")
        return result

    async def resume(
        self, request: GolRequest, lineage: str, command_id: UUID
    ) -> str:
        """Keeps re-admission outside any open effect scope."""
        if _ACTIVE.get() is not None or not lineage:
            raise GolDenied("GOL admission unavailable")
        return await self._gateway.resume(request, lineage, command_id)

    @asynccontextmanager
    async def bind(
        self,
        request: GolRequest,
        contract: GolBlockContract | None = None,
        *,
        admission: str | None,
    ) -> AsyncGenerator[GolLease, None]:
        """Bind transport handles to the lifetime of the owning scope.

        Child tasks may inherit the binding while it is live. Exiting this
        scope also invalidates their copies of the context.
        """
        if not admission or _EFFECT_ACTIVE.get() is not None:
            raise GolDenied("GOL runtime unavailable")
        with tracer.start_as_current_span(
            "gol.runtime.open",
            record_exception=False,
            set_status_on_exception=False,
        ):
            lease = await self._gateway.open(request, admission)
        if lease.tenant_id != request.tenant_id:
            raise GolDenied("GOL runtime unavailable")
        if contract is not None:
            selectors = (
                *contract.required_symbol_keys,
                *(
                    key
                    for key in (
                        contract.state_symbol_key,
                        contract.derived_symbol_key,
                    )
                    if key
                ),
            )
            if any(lease.symbol(key) is None for key in selectors):
                raise GolDenied("GOL runtime unavailable")
            if contract.allowed_kinds and any(
                symbol.kind not in contract.allowed_kinds
                for symbol in lease.symbols
            ):
                raise GolDenied("GOL runtime unavailable")
        bound = BoundCalculation(
            self, request, lease, contract or GolBlockContract(), admission
        )
        token = _ACTIVE.set(bound)
        try:
            logger.info("gol.runtime.bound")
            yield lease
        finally:
            bound.active = False
            _ACTIVE.reset(token)

    @asynccontextmanager
    async def authorized_reads(
        self, effects: Sequence[GolEffect]
    ) -> AsyncGenerator[tuple[bool, ...], None]:
        """A selective read scope cannot admit another effect during consumption."""
        bound = _current_calculation()
        if (
            bound is None
            or bound.manager is not self
            or _EFFECT_ACTIVE.get() is not None
            or not 1 <= len(effects) <= 64
            or any(
                effect.operation != "read"
                or not effect.instance_id
                or effect.proposal is None
                or not effect.receipt
                or bound.lease.symbol(effect.target) is None
                for effect in effects
            )
        ):
            raise GolDenied("GOL read selection unavailable")
        async with self._gateway.authorized_reads(
            bound.request, bound.lease, bound.admission, effects=effects
        ) as allowed:
            if not bound.active or len(allowed) != len(effects):
                raise GolDenied("GOL read selection unavailable")
            held = _HeldBatch(self, (), (), asyncio.current_task())
            token = _EFFECT_ACTIVE.set(held)
            try:
                yield allowed
            finally:
                held.active = False
                _EFFECT_ACTIVE.reset(token)

    @asynccontextmanager
    async def protected(
        self,
        effects: Sequence[GolEffect],
        *,
        remote_effect: RemoteEffect | None = None,
    ) -> AsyncGenerator[tuple[str | None, ...], None]:
        """A preflight cannot release the exclusion boundary before its actual I/O."""
        bound = _current_calculation()
        if (
            bound is None
            or bound.manager is not self
            or not effects
            or any(
                bound.lease.symbol(effect.target) is None for effect in effects
            )
        ):
            raise GolDenied("GOL effect scope unavailable")
        if any(
            effect.operation in {"write", "execute"}
            and (effect.proposal is None or not effect.instance_id)
            for effect in effects
        ):
            raise GolDenied("GOL business proposal unavailable")
        try:
            canonical = tuple(
                orjson.dumps(
                    effect.model_dump(by_alias=True, exclude_none=True),
                    option=orjson.OPT_SORT_KEYS,
                )
                for effect in effects
            )
        except (TypeError, ValueError):
            raise GolDenied("GOL business proposal unavailable") from None
        held = _EFFECT_ACTIVE.get()
        if held is not None:
            if (
                remote_effect is not None
                or not held.active
                or held.manager is not self
                or held.owner_task is not asyncio.current_task()
            ):
                raise GolDenied("GOL effect scope unavailable")
            matching: list[str | None] = []
            for effect in canonical:
                index = next(
                    (
                        index
                        for index, prior in enumerate(held.effects)
                        if prior == effect
                    ),
                    None,
                )
                if index is None:
                    raise GolDenied(
                        "An effect cannot extend an active GOL batch"
                    )
                matching.append(held.receipts[index])
            yield tuple(matching)
            return
        with tracer.start_as_current_span(
            "gol.runtime.effect",
            record_exception=False,
            set_status_on_exception=False,
        ):
            if remote_effect is None:
                scope = self._gateway.protected(
                    bound.request, bound.lease, bound.admission, effects=effects
                )
            elif isinstance(self._gateway, RemoteTransferGateway):
                scope = self._gateway.protected_remote(
                    bound.request,
                    bound.lease,
                    bound.admission,
                    effects=effects,
                    remote_effect=remote_effect,
                )
            else:
                raise GolDenied("GOL remote effect authority unavailable")
            async with scope as receipts:
                if (
                    not bound.active
                    or len(receipts) != len(effects)
                    or any(
                        effect.operation in {"write", "execute"} and not receipt
                        for effect, receipt in zip(
                            effects, receipts, strict=True
                        )
                    )
                ):
                    raise GolDenied("GOL effect receipts unavailable")
                held = _HeldBatch(
                    self, canonical, receipts, asyncio.current_task()
                )
                token = _EFFECT_ACTIVE.set(held)
                try:
                    yield receipts
                finally:
                    held.active = False
                    _EFFECT_ACTIVE.reset(token)
