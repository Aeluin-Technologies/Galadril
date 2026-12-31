"""Translate a bounded Pengolo presentation preference without evaluating JSON Schema."""

import re

from pydantic import JsonValue, TypeAdapter
from pydantic_ai.output import OutputObjectDefinition

_SHAPE = TypeAdapter(dict[str, JsonValue])


def object_payload(text: str) -> str:
    """Accept one complete object, optionally wrapped in a single JSON fence."""
    payload = text.strip()
    if payload.startswith("```json\n") and payload.endswith("\n```"):
        payload = payload[8:-4]
    _SHAPE.validate_json(payload)
    return payload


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
        if isinstance(node, str) and re.fullmatch("code:[A-Z]{1,8}", node):
            return {
                "type": "string",
                "pattern": "^[" + node[5:] + "][0-9]{2,3}$",
            }
        if isinstance(node, str) and re.fullmatch("seen:[A-Z]", node):
            return {"type": "string", "pattern": "^" + node[5] + "[0-9]{2,3}$"}
        if isinstance(node, str) and node.startswith("serial:"):
            prefixes, _, width = node[7:].partition(":")
            names = prefixes.split("|")
            if (
                1 <= len(names) <= 8
                and len(set(names)) == len(names)
                and all(re.fullmatch("[A-Z]{1,12}", name) for name in names)
                and re.fullmatch(r"[1-9]|1[0-6]", width)
            ):
                # Presentation only. The caller must still check membership
                # against the authorized directory for the current request.
                return {
                    "type": "string",
                    "pattern": "^(" + prefixes + ")[0-9]{" + width + "}$",
                }
        if node == "date":
            return {"type": "string", "format": "date"}
        if isinstance(node, str) and node.startswith("enum:"):
            choices = node[5:].split("|")
            if (
                1 <= len(choices) <= 32
                and len(set(choices)) == len(choices)
                and all(
                    re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,47}", value)
                    for value in choices
                )
            ):
                return {"type": "string", "enum": list[JsonValue](choices)}
            raise ValueError("Invalid choice list")
        if isinstance(node, list) and len(node) == 3:
            item, lower, upper = node
            if (
                type(lower) is not int
                or type(upper) is not int
                or not 0 <= lower <= upper <= 64
            ):
                raise ValueError("Invalid list bounds")
            return {
                "type": "array",
                "items": schema(item, depth + 1),
                "minItems": lower,
                "maxItems": upper,
            }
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
