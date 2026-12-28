"""Two-environment diagnostics on an already authorized independent projection."""

from hashlib import sha256
from importlib.metadata import version
from typing import Annotated, Literal, Self

import numpy as np
from causallearn.utils.cit import CIT
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    TypeAdapter,
    field_validator,
    model_validator,
)

type Name = Annotated[str, Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_]{0,62}$")]
type Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
type Profile = Literal["causal-learn.0.1.4.8.kci.yex.v1"]
_PROFILE: Profile = "causal-learn.0.1.4.8.kci.yex.v1"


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
    projection: Digest


class Environment(_Contract):
    """Describe scientific context separately from tenant and sampling period."""

    source: Name
    region: Name
    start: int
    end: int
    policy: Name
    regime: Name
    protocol: Name
    context_origin: Literal["exogenous", "endogenous", "inferred", "unknown"]
    assignment_record: Name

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
    """One observation and its projection-wide independent sampling cluster.

    The host must resolve aliases before assigning these pseudonymous keys.
    This independent-unit profile admits only one record per cluster.
    """

    key: Name
    cluster: Name
    parent: FiniteFloat
    target: FiniteFloat

    @field_validator("parent", "target", mode="before")
    @classmethod
    def require_binary64(cls, value: object) -> float:
        """Reject a lossy measurement before hashing the numerical matrix."""
        if type(value) is float:
            return value
        if type(value) is int:
            try:
                converted = float(value)
            except OverflowError as error:
                raise ValueError("Outside binary64 range") from error
            if converted == value:
                return converted
        raise ValueError("Expected an exact binary64 measurement")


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


class _Inputs(_Contract):
    """Commit to the exact ordered input, including keys withheld from KCI."""

    profile: Profile
    design: Comparison
    reference: Cohort
    alternative: Cohort

    def digest(self) -> str:
        """Bind this profile's ordered serialization to the private replay."""
        return sha256(self.model_dump_json().encode()).hexdigest()


class Diagnostic(_Contract):
    """One approximate KCI p-value in the predeclared family of three tests."""

    raw_p: FiniteFloat = Field(ge=0, le=1)

    @property
    def rejected(self) -> bool:
        """Apply the local Bonferroni threshold under valid test assumptions."""
        return self.raw_p <= 0.05 / 3


class Evidence(_Contract):
    """Private distributional evidence requiring source replay before reuse."""

    profile: Profile
    input_sha256: Digest
    binding: Binding
    design: Comparison
    reference: Environment
    alternative: Environment
    per_environment: int = Field(ge=64, le=128)
    reference_in_overlap: int = Field(ge=1, le=128)
    alternative_in_overlap: int = Field(ge=1, le=128)
    parent_shift: Diagnostic
    target_shift: Diagnostic
    conditional_shift: Diagnostic

    @property
    def conditional_status(self) -> Literal["challenged", "indeterminate"]:
        """Non-rejection cannot establish an invariant mechanism."""
        return (
            "challenged" if self.conditional_shift.rejected else "indeterminate"
        )

    def archive(self) -> bytes:
        """Serialize a private replay record without individual observations."""
        return self.model_dump_json().encode()


def _check(left: Cohort, right: Cohort) -> tuple[int, int]:
    """Screen declared sampling conditions before fitting any kernel."""
    if left.binding != right.binding:
        raise ValueError("Incompatible projection")
    if any(c.environment.context_origin != "exogenous" for c in (left, right)):
        raise ValueError("This profile requires declared exogenous contexts")
    if left.environment.context() == right.environment.context():
        raise ValueError("No distinct scientific context")
    if len(left.units) != len(right.units):
        raise ValueError("This profile requires balanced cohorts")
    units = left.units + right.units
    if len({u.key for u in units}) != len(units):
        raise ValueError("Reused sampling unit")
    if len({u.cluster for u in units}) != len(units):
        raise ValueError("Reused sampling cluster")
    return _observed_support(left, right)


def _observed_support(left: Cohort, right: Cohort) -> tuple[int, int]:
    """Count rows in the shared parent range without trimming either sample."""
    intervals: list[tuple[float, float]] = []
    for cohort in (left, right):
        x = [u.parent for u in cohort.units]
        y = [u.target for u in cohort.units]
        if min(x) == max(x) or min(y) == max(y):
            raise ValueError("Constant measurement")
        intervals.append((min(x), max(x)))
    lo = max(low for low, _ in intervals)
    hi = min(high for _, high in intervals)
    # A range can straddle a hole containing the entire other cohort.
    # This empirical guard cannot establish overlap in the population.
    left_count = sum(lo <= unit.parent <= hi for unit in left.units)
    right_count = sum(lo <= unit.parent <= hi for unit in right.units)
    if lo >= hi or not left_count or not right_count:
        raise ValueError("No observed common parent support")
    return left_count, right_count


def compare(
    design: Comparison, reference: Cohort, alternative: Cohort
) -> Evidence:
    """Test marginal and conditional shifts for a single proposed parent.

    Preserve the prespecified order target, context, parent in the KCI call.
    Only numeric columns leave the boundary. The host must authenticate and
    authorize the complete projection before either cohort can be inspected.
    """
    study = _Inputs(
        profile=_PROFILE,
        design=design,
        reference=reference,
        alternative=alternative,
    )
    left, right = study.reference, study.alternative
    left_count, right_count = _check(left, right)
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
            return Diagnostic(
                raw_p=probability.validate_python(raw, strict=True)
            )

        return Evidence(
            profile=study.profile,
            input_sha256=study.digest(),
            binding=left.binding,
            design=study.design,
            reference=left.environment,
            alternative=right.environment,
            per_environment=len(left.units),
            reference_in_overlap=left_count,
            alternative_in_overlap=right_count,
            parent_shift=evaluate(2, ()),
            target_shift=evaluate(0, ()),
            conditional_shift=evaluate(0, (2,)),
        )


def verify(
    design: Comparison,
    reference: Cohort,
    alternative: Cohort,
    archive: bytes,
) -> Evidence:
    """Replay from independently authorized inputs and reject any byte drift.

    A digest alone neither authenticates a caller nor authorizes a result.
    The host supplies the original selection and verifies current rights.
    """
    if type(archive) is not bytes:
        raise ValueError("Expected a private KCI byte archive")
    fresh = compare(design, reference, alternative)
    if fresh.archive() != archive:
        raise ValueError("KCI evidence disagrees with replay")
    return fresh
