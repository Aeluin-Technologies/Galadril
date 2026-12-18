"""Shared numeric and policy types for simulation and optimization."""

from collections.abc import Mapping
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    model_validator,
)

type Name = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,62}$")]
type Key = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
type Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
type Tick = Annotated[StrictInt, Field(ge=1, le=96)]
type Scalar = Annotated[StrictFloat, Field(ge=-(2**53 - 1), le=2**53 - 1)]
type Ports = Annotated[dict[Name, Name], Field(min_length=1, max_length=32)]


class Contract(BaseModel):
    """Reject extra fields, coercions of quantities and unbounded identifiers."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        allow_inf_nan=False,
        hide_input_in_errors=True,
    )


class Variable(Contract):
    """Initialize from a constant, observed feature, or scoped partition metric."""

    name: Name
    field: (
        Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")] | None
    ) = None
    metric: (
        Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_.]{0,255}$")] | None
    ) = None
    value: Scalar | None = None
    mutable: StrictBool = False
    min: Scalar | None = None
    max: Scalar | None = None
    spread: Scalar = Field(default=0, ge=0)

    @model_validator(mode="after")
    def check_origin(self) -> Self:
        """A writable control always has a finite intervention domain."""
        if (
            sum(x is not None for x in (self.field, self.metric, self.value))
            != 1
        ):
            raise ValueError("Ambiguous variable origin")
        if self.mutable or self.min is not None or self.max is not None:
            if self.min is None or self.max is None or self.min > self.max:
                raise ValueError("Invalid variable limits")
            if (
                self.value is not None
                and not self.min <= self.value <= self.max
            ):
                raise ValueError("Invalid initial value")
        return self


class Condition(Contract):
    """Compare a state variable to an explicit numerical threshold."""

    variable: Name
    op: Literal["le", "ge"]
    threshold: Scalar

    def holds(self, state: Mapping[str, float]) -> bool:
        """Evaluate against a single immutable observation of state."""
        value = state[self.variable]
        return (
            value <= self.threshold
            if self.op == "le"
            else value >= self.threshold
        )


class Change(Contract):
    """Hold a control within an inclusive time window, optionally in one partition."""

    variable: Name
    value: Scalar
    at: Tick = 1
    until: Tick | None = None
    when: Condition | None = None
    node: Key | None = None
