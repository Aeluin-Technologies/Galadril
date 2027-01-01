"""Private study reads under an independent Gateway computation."""

import asyncio
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
from time import monotonic
from uuid import uuid5

from study_checkpoint import Handoff

type _Request = Callable[
    [str, Mapping[str, object]], Awaitable[Mapping[str, object]]
]


class ReviewPurpose(StrEnum):
    """Keep the replay, two withdrawals and all fresh controls distinct."""

    REPLAY = "study-review-v1"
    DECOY = "study-with-decoy-v1"
    DECOY_RESTORED = "study-after-decoy-v1"
    HISTORY = "study-with-history-v1"
    ISOLATED = "study-without-history-v1"
    RESTORED = "study-after-restoration-v1"


def _required(data: Mapping[str, object], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value:
        raise ValueError("Incomplete review authority")
    return value


@dataclass(frozen=True, slots=True, repr=False)
class ReviewAccess:
    """One bounded reader. A sealed execution may only resume transfer."""

    call: _Request
    resource: tuple[tuple[str, str], ...]

    @classmethod
    async def open(
        cls,
        call: _Request,
        original: Handoff,
        lineage: str,
        *,
        purpose: ReviewPurpose = ReviewPurpose.REPLAY,
    ) -> "ReviewAccess":
        """Request new authority from the original authenticated source.

        Raises:
            ValueError: Ordinary metadata is missing or the delivery handoff
                was offered in place of input provenance.
        """
        if not lineage or lineage == original.proof:
            raise ValueError("Expected the original input receipt")
        resource = original.resource()
        reader = uuid5(original.command, purpose.value)
        authorization = await call(
            "runtime",
            {**resource, "lineage": lineage, "commandId": str(reader)},
        )
        resource["admission"] = _required(authorization, "admission")
        lease = await call(
            "runtime", {**resource, "metadataTarget": original.target}
        )
        if lease.get("tenantId") != original.tenant:
            raise ValueError("Foreign review authority")
        for key in ("contextId", "generationId"):
            resource[key] = _required(lease, key)
        return cls(call, tuple(resource.items()))


class AdmissionSeries:
    """Compare fresh controls without retaining their reusable credentials."""

    def __init__(self) -> None:
        self._scope: dict[str, str] | None = None
        self._handles: set[bytes] = set()

    def accept(self, access: ReviewAccess) -> None:
        """Refuse reused admissions or contexts, even across control phases.

        Raises:
            PermissionError: Either handle was seen or study scope changed.
        """
        scope = dict(access.resource)
        handles = {
            sha256(scope.pop(k).encode()).digest()
            for k in ("admission", "contextId")
        }
        if len(handles) != 2 or not self._handles.isdisjoint(handles):
            raise PermissionError("Repeated study review authority")
        if self._scope is not None and self._scope != scope:
            raise PermissionError("A control changed the study scope")
        self._scope = scope
        self._handles.update(handles)


async def _settle(host: ReviewAccess, token: str, succeeded: bool) -> None:
    """Keep terminal transport refusals distinct from denied admission."""
    completion = {
        **dict(host.resource),
        "completion": token,
        "succeeded": succeeded,
    }
    pending = asyncio.ensure_future(host.call("effect", completion))
    cancelled = False
    while not pending.done():
        try:
            await asyncio.wait((pending,))
        except asyncio.CancelledError:
            cancelled = True
    try:
        settled = pending.result()
    except RuntimeError:
        raise PermissionError("Study read settlement unavailable") from None
    if (
        settled.get("allowed") is not True
        or settled.get("receipts") != []
        or settled.get("permit") is not None
    ):
        raise PermissionError("Study read settlement unavailable")
    if cancelled:
        raise asyncio.CancelledError


async def checked_read[T](
    host: ReviewAccess,
    effects: Sequence[Mapping[str, object]],
    review: Callable[[], Awaitable[T]],
) -> T:
    """Run a local review under a read permit. Never issue or publish.

    Raises:
        ValueError: A request is outside the private transport limits.
        PermissionError: The read or its settlement was not granted.
        TimeoutError: The calculation exceeded the live effect budget.
    """
    if not 1 <= len(effects) <= 64 or any(
        item.get("operation") != "read" for item in effects
    ):
        raise ValueError("Expected a bounded set of reads")
    context = dict(host.resource)
    request = {**context, "effects": list(effects)}
    if len(json.dumps(request, allow_nan=False).encode()) > 160 * 1024:
        raise ValueError("Oversized review request")
    deadline = monotonic() + 20.0
    decision = await host.call("effect", request)
    if decision.get("allowed") is not True:
        raise PermissionError("Study read denied")
    token = decision.get("permit")
    if not isinstance(token, str) or not 1 <= len(token) <= 4096:
        raise PermissionError("Study read permit unavailable")
    succeeded = False
    try:
        # The host returns one null per ordinary read. Masks are reserved
        # for selectReadable and cannot authorize the complete computation.
        if (
            decision.get("receipts") != [None] * len(effects)
            or "allowedReads" in decision
        ):
            raise PermissionError("Expected complete study read authority")
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError("Study read authority arrived too late")
        async with asyncio.timeout(remaining):
            value = await review()
        if monotonic() >= deadline:
            raise TimeoutError("Study review exceeded its budget")
        succeeded = True
    finally:
        await _settle(host, token, succeeded)
    return value
