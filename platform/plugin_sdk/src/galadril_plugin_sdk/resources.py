"""Public contract for the resource_links member of an admitted JSON object."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

type ResourceName = Annotated[
    str, Field(pattern=r"^[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,254}$")
]


class SecondaryResource(BaseModel):
    """Commit a finalized object and the exact bytes expected at transfer."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    name: ResourceName
    key: str = Field(min_length=1, max_length=1024)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    media_type: str = Field(
        max_length=128, pattern=r"^[A-Za-z0-9.+-]+/[A-Za-z0-9.+-]+$"
    )


class ResourceLinks(BaseModel):
    """The host binds these references to the authenticated primary revision."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    version: Literal[1] = 1
    primary_name: ResourceName
    secondary: tuple[SecondaryResource, ...] = Field(max_length=32)

    @model_validator(mode="after")
    def distinct_names(self) -> "ResourceLinks":
        """A selector identifies exactly one related resource in this revision."""
        names = {item.name for item in self.secondary}
        if self.primary_name in names or len(names) != len(self.secondary):
            raise ValueError("Duplicate resource name")
        return self
