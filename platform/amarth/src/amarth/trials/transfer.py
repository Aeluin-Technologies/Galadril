"""Present the original reviewed field study to an independent consumer."""

from hashlib import sha256
from typing import Annotated, Literal

from amarth.trials.paired import verify
from amarth.trials.plots import Allocation, pairs
from amarth.trials.proposal import Digest
from pydantic import BaseModel, ConfigDict, Field

_PLAN = "72267bd419937e506b4f82613da768937aea68bda6684cd044ac5a900c66f479"


class FieldPresentation(BaseModel):
    """Untrusted proposal. Positions follow pair order, then increasing dose.

    The archive remains the original UTF-8 byte sequence after transport.
    The host supplies the declarations, authority and independently sealed
    manifest. Possession of this document conveys no permissions.
    """

    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, hide_input_in_errors=True
    )
    version: Literal[1] = 1
    source: Digest
    plan: Digest
    archive: Annotated[str, Field(min_length=1, max_length=16384)]
    allocations: Annotated[
        tuple[Allocation, ...], Field(min_length=18, max_length=18)
    ]


def present(data: bytes, protocol: bytes, archive: bytes) -> FieldPresentation:
    """Bind the physical layout to an exact replay of the frozen analysis."""
    if len(protocol) > 16384 or sha256(protocol).hexdigest() != _PLAN:
        raise ValueError("Unrecognized study protocol")
    if len(archive) > 16384:
        raise ValueError("Oversized study archive")
    study = verify(data, archive)
    layout = pairs(data)
    if tuple(pair.label for pair in layout) != study.pair_order:
        raise ValueError("Unrecognized allocation order")
    return FieldPresentation(
        source=study.sha256,
        plan=_PLAN,
        archive=archive.decode("utf-8"),
        allocations=tuple(pair.positions for pair in layout),
    )
