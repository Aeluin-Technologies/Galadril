"""Read a discovery projection in an isolated algorithm without scientific dependencies."""

from math import isclose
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

type _Key = Annotated[str, Field(pattern="^[a-f0-9]{32}$")]
type _Name = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z_0-9]{0,127}$")]
type _Probability = Annotated[StrictFloat, Field(ge=0, le=1)]


class DiscoverySignal(BaseModel):
    """One evaluated comparison. No signal is an authorization or causal effect."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        allow_inf_nan=False,
        hide_input_in_errors=True,
    )

    key: _Key
    node: _Key
    phenomenon: Annotated[str, Field(min_length=1, max_length=128)]
    kind: Literal["observation", "score", "test", "prediction", "hypothesis"]
    active: StrictBool
    value: StrictFloat
    threshold: StrictFloat
    evidence: Annotated[
        dict[_Name, StrictFloat], Field(min_length=1, max_length=16)
    ]
    p_value: _Probability | None = None
    adjusted_p: _Probability | None = None
    probability: _Probability | None = None

    @model_validator(mode="after")
    def check_kind(self) -> Self:
        """Keep predictive and statistical quantities distinct."""
        if (self.kind == "prediction") != (self.probability is not None):
            raise ValueError("Invalid prediction")
        if any(
            (self.kind == "test") != (v is not None)
            for v in (self.p_value, self.adjusted_p)
        ):
            raise ValueError("Invalid test")
        return self


class _Projection(BaseModel):
    """Consume only the released observations and family controls."""

    model_config = ConfigDict(allow_inf_nan=False, hide_input_in_errors=True)
    series: _Name
    alpha: Annotated[StrictFloat, Field(gt=0, lt=1)]
    family_size: Annotated[StrictInt, Field(ge=0, le=4096)]
    findings: Annotated[tuple[DiscoverySignal, ...], Field(max_length=512)]


def discovery_signals(
    projection: object, *, active_only: bool = True
) -> tuple[DiscoverySignal, ...]:
    """Select findings from an approved data.prediction.partition.discovery input.

    The host owns authentication, lease, routing and effects. The plugin may
    propose further work. Missing rows provide no negative evidence.
    """
    report = _Projection.model_validate(projection)
    findings = report.findings
    if len(findings) > report.family_size or len(
        {f.key for f in findings}
    ) != len(findings):
        raise ValueError("Inconsistent discovery family")
    for item in findings:
        if item.p_value is not None:
            corrected = min(1.0, item.p_value * report.family_size)
            if (
                item.adjusted_p is None
                or not isclose(corrected, item.adjusted_p, rel_tol=1e-14)
                or (item.active and item.adjusted_p > report.alpha)
            ):
                raise ValueError("Inconsistent test decision")
    return tuple(f for f in findings if f.active or not active_only)
