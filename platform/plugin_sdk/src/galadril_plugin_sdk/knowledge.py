"""Typed transport for finite observations and Gateway-verified conclusions.

Only GOL resolves predicates and validates deductions. Every field in a
knowledge response is protected, including negative and unknown results.
A receipt requests a new check. It conveys no read, write or execution grant.
"""

from __future__ import annotations

import base64
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    model_validator,
)

from galadril_plugin_sdk.instances import InstanceId


class _Contract(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        hide_input_in_errors=True,
        revalidate_instances="always",
    )


type _Name = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")]


class _Tuple(_Contract):
    predicate: _Name = Field(repr=False)
    arguments: tuple[_Name, ...] = Field(min_length=1, max_length=8, repr=False)


class Observation(_Tuple):
    """One explicit input polarity. Refutation must be stated by the source."""

    refuted: bool = Field(repr=False)


type _Rows = Annotated[tuple[Observation, ...], Field(max_length=4096)]
_ROWS = TypeAdapter(_Rows)


class Observations(_Contract):
    """One complete replacement, including an explicit empty retraction."""

    rows: _Rows = Field(repr=False)

    @model_validator(mode="after")
    def bounded(self) -> Self:
        """Allow opposed premises but reject repetition and excessive bytes."""
        if (
            len(set(self.rows)) != len(self.rows)
            or len(_ROWS.dump_json(self.rows)) > 65536
        ):
            raise ValueError("Invalid observations")
        return self

    def field_value(self) -> str:
        """Encode the GOL String field before the enclosing body size check."""
        return _ROWS.dump_json(self.rows).decode("ascii")

    @classmethod
    def from_field(cls, value: object) -> Self:
        """Require a bounded array with explicit polarity on every tuple."""
        if not isinstance(value, str) or len(value.encode()) > 65536:
            raise ValueError("Invalid observations")
        return cls(rows=_ROWS.validate_json(value, strict=True))


def _canonical(value: str) -> str:
    """Check the unique unpadded base64url spelling, including unused bits."""
    if len(value) % 4 == 1:
        raise ValueError("Invalid evidence")
    raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    if base64.urlsafe_b64encode(raw).rstrip(b"=") != value.encode("ascii"):
        raise ValueError("Invalid evidence")
    return value


type _Proof = Annotated[
    str,
    Field(pattern=r"^[a-zA-Z0-9_-]{1,1024}$"),
    AfterValidator(_canonical),
]
type _Certificate = Annotated[
    str,
    Field(min_length=1, max_length=10972, pattern=r"^[a-zA-Z0-9_-]+$"),
    AfterValidator(_canonical),
]


class KnowledgeQuery(_Tuple):
    """One exact proposition in a named program on the authorized entity."""

    program: _Name = Field(repr=False)


class KnowledgeRequest(_Tuple):
    """Fixed selector. Gateway obtains every premise from the current record."""

    program: _Name = Field(repr=False)
    instance_id: InstanceId = Field(repr=False)
    expected_revision: str = Field(pattern=r"^[1-9][0-9]{0,19}$", repr=False)
    proof: _Proof | None = Field(default=None, repr=False)
    previous_proof: _Proof | None = Field(default=None, repr=False)

    @model_validator(mode="after")
    def one_mode(self) -> Self:
        """Choose full recomputation, exact replay or incremental correction."""
        if self.proof is not None and self.previous_proof is not None:
            raise ValueError("Conflicting knowledge requests")
        return self

    @classmethod
    def for_revision(
        cls,
        instance_id: InstanceId,
        revision: int,
        query: KnowledgeQuery,
        *,
        proof: str | None = None,
        previous_proof: str | None = None,
    ) -> Self:
        """Validate selectors before committing or reading a specific revision."""
        if revision < 1 or (revision == 1 and previous_proof is not None):
            raise ValueError("Invalid predecessor")
        return cls(
            instance_id=instance_id,
            expected_revision=str(revision),
            program=query.program,
            predicate=query.predicate,
            arguments=query.arguments,
            proof=proof,
            previous_proof=previous_proof,
        )


class KnowledgeResult(_Contract):
    """Opaque server-checked evidence for a single authorized revision."""

    status: Literal["supported", "refuted", "conflicting", "unknown"] = Field(
        repr=False
    )
    revision: str = Field(pattern=r"^[1-9][0-9]{0,19}$", repr=False)
    proof: _Proof = Field(repr=False)
    certificate: _Certificate = Field(repr=False)

    @model_validator(mode="after")
    def bounded(self) -> Self:
        """Keep the original canonical decimal through JSON transport."""
        if int(self.revision) >= 2**64:
            raise ValueError("Invalid revision")
        return self
