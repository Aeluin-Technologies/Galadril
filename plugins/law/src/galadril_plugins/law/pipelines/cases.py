"""Propose the initial case label without assuming a forum or procedural role."""

from typing import Annotated

from galadril_plugin_sdk.instances import InstanceBody, InstanceProposal
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    TypeAdapter,
)

type _Label = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, pattern=r"^[^\p{Cc}\p{Zl}\p{Zp}]+$"
    ),
]
_RECORD = TypeAdapter(dict[str, JsonValue])


class _Opening(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, hide_input_in_errors=True
    )

    title: _Label = Field(max_length=256, repr=False)
    reference: Annotated[_Label, Field(max_length=128)] | None = Field(
        default=None, repr=False
    )


async def open_case(
    data: JsonValue, parameters: dict[str, JsonValue]
) -> dict[str, JsonValue]:
    """Return one Case proposal. A separate human-reviewed command owns creation."""
    if parameters:
        raise ValueError("Case opening takes no parameters")
    opening = _Opening.model_validate(data)
    fields: dict[str, JsonValue] = {"title": opening.title}
    if opening.reference is not None:
        fields["reference"] = opening.reference
    proposal = InstanceProposal(symbol="Case", body=InstanceBody(fields=fields))
    return _RECORD.validate_json(
        proposal.model_dump_json(exclude_defaults=True)
    )
