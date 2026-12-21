"""Private audit records linking authenticated operator observations."""

import re
from dataclasses import dataclass
from enum import StrEnum


class Stage(StrEnum):
    """Required observation points for an end-to-end claim."""

    CAPTURE = "gateway_accepted_lease"
    BRONZE = "bronze_signed_publication"
    VISION = "vision_admission"
    SILVER = "silver_commit"
    GRAPH = "li_eskg_resolution"
    AMARTH = "amarth_inference"
    GOLD = "gold_publication"
    STUDIO = "studio_authorized_render"


@dataclass(frozen=True, kw_only=True)
class Batch:
    """Bind the frozen source bytes to one authorized source generation."""

    tenant: str
    run: str
    pipeline: str
    revision: str
    source: str
    generation: int
    selection: str
    payload_sha256: str
    rows: int
    index: int

    def __post_init__(self) -> None:
        if (
            not all(
                (
                    self.tenant,
                    self.run,
                    self.pipeline,
                    self.revision,
                    self.source,
                    self.selection,
                )
            )
            or min(self.rows, self.generation) < 1
            or self.index < 0
            or not re.fullmatch("[a-f0-9]{64}", self.payload_sha256)
        ):
            raise ValueError("Invalid benchmark binding")


@dataclass(frozen=True, kw_only=True)
class Proof:
    """A trusted collector's audit digest and input/output lineage commitments."""

    batch: Batch
    stage: Stage
    parent_sha256: str
    artifact_sha256: str
    evidence_sha256: str


def settle(batch: Batch, proofs: tuple[Proof, ...]) -> str:
    """Require one distinct authenticated record per stage in lineage order.

    Collectors authenticate records before constructing proofs. Digest
    continuity checks consistency only. A digest conveys no permission.
    """
    prior = batch.payload_sha256
    evidence: set[str] = set()
    for stage, proof in zip(Stage, proofs, strict=True):
        if (
            proof.batch != batch
            or proof.stage is not stage
            or proof.parent_sha256 != prior
            or not re.fullmatch("[a-f0-9]{64}", proof.artifact_sha256)
            or not re.fullmatch("[a-f0-9]{64}", proof.evidence_sha256)
            or proof.evidence_sha256 in evidence
        ):
            raise ValueError(f"Unverified evidence for {stage}")
        evidence.add(proof.evidence_sha256)
        prior = proof.artifact_sha256
    return prior
