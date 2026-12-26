"""Two-environment diagnostics on an already authorized independent projection."""

from dataclasses import dataclass
from importlib.metadata import version
from typing import Annotated, Self

import numpy as np
from causallearn.utils.cit import CIT
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    TypeAdapter,
    model_validator,
)

type Name = Annotated[str, Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_]{0,62}$")]


class _Contract(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        frozen=True,
        revalidate_instances="always",
        hide_input_in_errors=True,
    )


class Binding(_Contract):
    """Opaque references from the host, never authority or an access token."""

    tenant: Name
    projection: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class Environment(_Contract):
    """Describe scientific context separately from tenant and sampling period."""

    source: Name
    region: Name
    start: int
    end: int
    policy: Name
    regime: Name
    protocol: Name

    @model_validator(mode="after")
    def check_period(self) -> Self:
        """Require a nonempty half-open observation interval."""
        if self.end <= self.start:
            raise ValueError("Invalid environment period")
        return self

    def context(self) -> tuple[str, ...]:
        """Do not treat a mere change of window or source ID as independent evidence."""
        return self.region, self.policy, self.regime, self.protocol


class Unit(_Contract):
    """One independent unit with a projection-wide stable pseudonymous key."""

    key: Name
    parent: FiniteFloat
    target: FiniteFloat


class Cohort(_Contract):
    """One bounded sample of complete observations from a single context."""

    binding: Binding
    environment: Environment
    units: tuple[Unit, ...] = Field(min_length=64, max_length=128)


class Comparison(_Contract):
    """One prespecified mechanism and the assumptions needed to compare it."""

    parent: Name
    target: Name
    independent_units: bool
    comparable_measurement: bool
    common_support: bool
    no_outcome_selection: bool
    target_not_intervened: bool

    @model_validator(mode="after")
    def admit(self) -> Self:
        """Refuse designs that cannot support this comparison."""
        if self.parent == self.target or not (
            self.independent_units
            and self.comparable_measurement
            and self.common_support
            and self.no_outcome_selection
            and self.target_not_intervened
        ):
            raise ValueError("Unsupported environment comparison")
        return self


@dataclass(frozen=True)
class Diagnostic:
    """One approximate KCI probability in the predeclared family of three tests."""

    raw_p: float

    @property
    def rejected(self) -> bool:
        """Control this three-test family by Bonferroni if the inputs are valid."""
        return self.raw_p <= 0.05 / 3


@dataclass(frozen=True)
class Evidence:
    """Distributional evidence, without causal or invariance certification."""

    binding: Binding
    design: Comparison
    reference: Environment
    alternative: Environment
    per_environment: int
    parent_shift: Diagnostic
    target_shift: Diagnostic
    conditional_shift: Diagnostic


def _check(left: Cohort, right: Cohort) -> None:
    if left.binding != right.binding:
        raise ValueError("Incompatible projection")
    if left.environment.context() == right.environment.context():
        raise ValueError("No distinct scientific context")
    if len(left.units) != len(right.units):
        raise ValueError("This profile requires balanced cohorts")
    if len({u.key for u in left.units + right.units}) != 2 * len(left.units):
        raise ValueError("Reused sampling unit")
    intervals: list[tuple[float, float]] = []
    for cohort in (left, right):
        x = [u.parent for u in cohort.units]
        y = [u.target for u in cohort.units]
        if min(x) == max(x) or min(y) == max(y):
            raise ValueError("Constant measurement")
        intervals.append((min(x), max(x)))
    if max(lo for lo, _ in intervals) >= min(hi for _, hi in intervals):
        raise ValueError("No common parent support")


def compare(
    design: Comparison, reference: Cohort, alternative: Cohort
) -> Evidence:
    """Test marginal and conditional shifts for a single proposed parent.

    Preserve the prespecified order target, context, parent in the KCI call.
    Only numeric columns leave the boundary. The host must authenticate and
    authorize the complete projection before either cohort can be inspected.
    """
    design = Comparison.model_validate(design)
    left, right = (
        Cohort.model_validate(reference),
        Cohort.model_validate(alternative),
    )
    _check(left, right)
    if version("causal-learn") != "0.1.4.8":
        raise ValueError("Unsupported causal-learn version")
    inputs = np.asarray(
        [
            (u.target, label, u.parent)
            for label, cohort in enumerate((left, right))
            for u in cohort.units
        ],
        dtype=np.float64,
    )
    probability = TypeAdapter(Annotated[FiniteFloat, Field(ge=0, le=1)])
    with np.errstate(over="raise", divide="raise", invalid="raise"):
        test = CIT(
            inputs,
            method="kci",
            approx=True,
            est_width="empirical",
            use_gp=False,
        )

        def evaluate(variable: int, given: tuple[int, ...]) -> Diagnostic:
            raw = test(variable, 1, given)
            return Diagnostic(probability.validate_python(raw, strict=True))

        return Evidence(
            left.binding,
            design,
            left.environment,
            right.environment,
            len(left.units),
            evaluate(2, ()),
            evaluate(0, ()),
            evaluate(0, (2,)),
        )
