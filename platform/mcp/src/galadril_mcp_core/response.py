"""Decode bounded HTTP responses at the MCP provider boundary."""

import httpx
from pydantic import JsonValue, TypeAdapter

JSON_OBJECT = TypeAdapter(dict[str, JsonValue])
PROVIDER_RESPONSE_LIMIT = 2 * 1024 * 1024


class ResponseTooLarge(ValueError):
    """A decoded response exceeded the caller's byte limit."""


async def read_json[T](
    response: httpx.Response, schema: TypeAdapter[T], *, limit: int
) -> T:
    """Validate streamed JSON while bounding the accumulated decoded bytes.

    Args:
        response: An open response owned and closed by the caller.
        schema: Runtime contract for the decoded JSON.
        limit: Maximum decoded body size in bytes.

    Raises:
        ResponseTooLarge: The decoded body exceeds the byte limit.
        ValidationError: The body does not match the JSON contract.
    """

    body = bytearray()
    async for chunk in response.aiter_bytes():
        if len(body) + len(chunk) > limit:
            raise ResponseTooLarge(
                "Decoded provider response exceeds its limit"
            )
        body.extend(chunk)

    return schema.validate_json(body, strict=True)
