"""Translate a bounded Pengolo presentation preference without evaluating JSON Schema."""

import re

from pydantic import JsonValue, TypeAdapter
from pydantic_ai.output import OutputObjectDefinition

_SHAPE = TypeAdapter(dict[str, JsonValue])


def project_output(preference: str) -> OutputObjectDefinition | None:
    """Accept only a closed record of primitive types and homogeneous arrays.

    The declaration must occupy the entire project preference. A field cannot
    inject a description, a schema reference, a URL or a tool definition.
    """
    header, separator, body = preference.partition("\n")
    if header.strip() != "application/json" or not separator:
        return None
    if len(body) > 2000:
        raise ValueError("Oversized presentation contract")
    try:
        shape = _SHAPE.validate_json(body)
    except ValueError:
        raise ValueError("Invalid presentation contract") from None

    def schema(node: JsonValue, depth: int) -> dict[str, JsonValue]:
        if depth > 4:
            raise ValueError("Excessive schema depth")
        if isinstance(node, str) and node in {
            "string",
            "boolean",
            "integer",
            "number",
        }:
            return {"type": node}
        if isinstance(node, list) and len(node) == 1:
            return {"type": "array", "items": schema(node[0], depth + 1)}
        if (
            isinstance(node, dict)
            and 1 <= len(node) <= 32
            and all(
                re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,47}", name)
                for name in node
            )
        ):
            properties: dict[str, JsonValue] = {
                key: schema(value, depth + 1) for key, value in node.items()
            }
            return {
                "type": "object",
                "properties": properties,
                "required": list(node),
                "additionalProperties": False,
            }
        raise ValueError("Unsupported presentation contract")

    return OutputObjectDefinition(
        json_schema=schema(shape, 0), name="project_answer", strict=True
    )
