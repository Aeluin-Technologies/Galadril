"""Evidence and decisions for a predeclared paired, split-plot contrast."""

from hashlib import sha256
from statistics import fmean
from typing import Annotated, Literal, Self

from amarth.experiment import Hypothesis, Method
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    model_validator,
)

type Six = Annotated[tuple[FiniteFloat, ...], Field(min_length=6, max_length=6)]
type Differences = Annotated[
    tuple[FiniteFloat, ...], Field(min_length=18, max_length=18)
]
type Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


def block_means(differences: Differences) -> Six:
    """Keep blocks in numerical order, each containing three variety contrasts."""
    return tuple(fmean(differences[i : i + 3]) for i in range(0, 18, 3))


class Proposal(BaseModel):
    """Preserve the conditional claim, the rival and evidence on the same units.

    Only the study runner computes evidence. A parsed copy alone carries no
    authority. Replay against the independently pinned source before reuse.
    """

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        frozen=True,
        allow_inf_nan=False,
        hide_input_in_errors=True,
    )
    version: Literal[1] = 1
    question: str
    population: str
    graph: Hypothesis
    rival: str
    source: str
    sha256: Digest
    protocol: str
    method: Method
    adjustment: tuple[Literal["pair"]]
    estimate: FiniteFloat
    pair_order: Annotated[tuple[str, ...], Field(min_length=18, max_length=18)]
    differences: Differences
    p_value: Annotated[FiniteFloat, Field(gt=0, le=1)]
    permutations: Literal[262144]
    interval: tuple[FiniteFloat, FiniteFloat] | None
    challenges: tuple[str, ...]

    @model_validator(mode="after")
    def check_evidence(self) -> Self:
        """Refuse inconsistent numerical and structural evidence on deserialization."""
        self.graph.validate_scope({"pair": 0, "arm": 0, "grain": 0})
        if self.graph.status != "assumed" or self.graph.latent:
            raise ValueError("Unsupported design graph")
        if self.pair_order != tuple(
            f"B{block}_{variety}"
            for block in range(1, 7)
            for variety in ("GoldenRain", "Marvellous", "Victory")
        ):
            raise ValueError("Unexpected pair ordering")
        if abs(self.estimate - fmean(self.differences)) > 1e-9:
            raise ValueError("Inconsistent paired estimate")
        # SciPy's two-sided probability doubles the smaller tail count.
        if self.p_value * self.permutations % 2:
            raise ValueError("Impossible exact two-sided probability")
        if (min(self.block_means) == max(self.block_means)) != (
            self.interval is None
        ):
            raise ValueError("Unexpected block variance")
        if self.interval is not None and not (
            self.interval[0] < fmean(self.differences) < self.interval[1]
        ):
            raise ValueError("Invalid sensitivity interval")
        return self

    @property
    def block_means(self) -> Six:
        """Compute summaries for the six blocks in declared order."""
        return block_means(self.differences)

    @property
    def omissions(self) -> Six:
        """Assess the leverage of each entire block without changing the estimator."""
        blocks = self.block_means
        return tuple(fmean(blocks[:i] + blocks[i + 1 :]) for i in range(6))

    @property
    def sharp_null(self) -> Literal["refuted", "indeterminate"]:
        """Evaluate the sharp null conditional on the allocation assumptions."""
        return "refuted" if self.p_value <= 0.05 else "indeterminate"

    @property
    def direction(self) -> Literal["positive", "negative", "indeterminate"]:
        """Require model-based sensitivity and sign stability in addition to rejection."""
        if self.sharp_null == "refuted" and self.interval is not None:
            if self.interval[0] > 0 and min(self.omissions) > 0:
                return "positive"
            if self.interval[1] < 0 and max(self.omissions) < 0:
                return "negative"
        return "indeterminate"

    def currency(self, source: bytes) -> Literal["current", "obsolete"]:
        """Check source freshness only, independently of scientific assessment."""
        return (
            "current"
            if self.sha256 == sha256(source).hexdigest()
            else "obsolete"
        )

    def archive(self) -> bytes:
        """Attach derived decisions for review, without accepting them on input."""
        return (
            _Archive(
                evidence=self,
                block_means=self.block_means,
                omissions=self.omissions,
                sharp_null=self.sharp_null,
                direction=self.direction,
            )
            .model_dump_json()
            .encode()
        )


class _Archive(BaseModel):
    """Output projection of a replay, never an input to a scientific decision."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    evidence: Proposal
    block_means: Six
    omissions: Six
    sharp_null: Literal["refuted", "indeterminate"]
    direction: Literal["positive", "negative", "indeterminate"]
