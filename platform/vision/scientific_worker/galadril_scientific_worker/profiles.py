"""Operator-owned scientific profiles pinned to an immutable publication."""

from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

RuntimeIdentifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9._/:-]{1,128}$")]

_MAX_PROFILE_FILE_BYTES = 1 << 20


class WorkerProfile(BaseModel):
    """Bind one worker capability to an exact Registry publication and step."""

    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, hide_input_in_errors=True
    )

    tenant_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
    pipeline_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
    revision_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{20,128}$")]
    step_id: RuntimeIdentifier

    @property
    def execution_id(self) -> str:
        """Return the versioned execution identity used on PipelineCommand."""
        return f"{self.tenant_id}/{self.pipeline_id}/{self.revision_id}"


_PROFILES = TypeAdapter(dict[RuntimeIdentifier, WorkerProfile])


def read_profiles(path: Path) -> dict[str, WorkerProfile]:
    """Read the approved capability table from a bounded provisioning file."""
    with path.open("rb") as source:
        encoded = source.read(_MAX_PROFILE_FILE_BYTES + 1)
    if len(encoded) > _MAX_PROFILE_FILE_BYTES:
        raise ValueError("Scientific profile table is too large")

    profiles = _PROFILES.validate_json(encoded)
    if not profiles:
        raise ValueError("At least one scientific profile is required")
    return profiles
