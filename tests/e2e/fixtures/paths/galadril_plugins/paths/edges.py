"""Transform explicit assertions into an untrusted, unaddressed proposal."""

from galadril_plugin_sdk.knowledge import Observations
from pydantic import JsonValue, TypeAdapter


async def propose(
    data: JsonValue, parameters: dict[str, JsonValue]
) -> dict[str, JsonValue]:
    """Accept an entire bounded edge partition without inferring any tuples."""
    if parameters:
        raise ValueError("Unexpected parameters")
    source = Observations.model_validate_json(
        TypeAdapter(JsonValue).dump_json(data)
    )
    if any(
        row.predicate != "Edge" or len(row.arguments) != 2
        for row in source.rows
    ):
        raise ValueError("Expected binary edges")
    return {
        "symbol": "Graph",
        "body": {"fields": {"observations": source.field_value()}},
    }
