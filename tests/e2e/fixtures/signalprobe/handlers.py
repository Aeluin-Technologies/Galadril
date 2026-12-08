"""Independent qualification artifact with no application or infrastructure imports."""

from pydantic import JsonValue


async def propose(
    data: JsonValue, parameters: dict[str, JsonValue]
) -> dict[str, JsonValue]:
    """Count words in the single text value selected by the host."""
    if not isinstance(data, str) or parameters:
        raise ValueError("The word-count input must be text with no parameters")
    return {"words": len(data.split())}
