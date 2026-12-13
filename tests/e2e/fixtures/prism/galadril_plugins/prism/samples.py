"""Transform one approved input projection into an untrusted sample proposal."""

from pydantic import BaseModel, ConfigDict, Field, JsonValue


class Observation(BaseModel):
    """The pipeline provides an identifier and a document-backed observation."""

    model_config = ConfigDict(
        extra="forbid", strict=True, hide_input_in_errors=True
    )
    code: str = Field(pattern=r"^[A-Z][A-Z0-9]{0,15}$")
    title: str = Field(min_length=1, max_length=128)
    document: str = Field(pattern=r"^[0-9a-f]{32}$")


async def propose(
    data: JsonValue, parameters: dict[str, JsonValue]
) -> dict[str, JsonValue]:
    """Normalize whitespace without choosing a tenant, resource or write target."""
    if parameters:
        raise ValueError("No parameters expected")
    observation = Observation.model_validate(data)
    title = " ".join(observation.title.split())
    if not title:
        raise ValueError("Missing title")
    return {
        "symbol": "Sample",
        "body": {
            "fields": {"code": observation.code, "title": title},
            "documents": [observation.document],
            "assertions": [
                {"field": "title", "document": observation.document}
            ],
        },
    }
