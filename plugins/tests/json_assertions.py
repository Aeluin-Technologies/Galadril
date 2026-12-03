"""Assert the container shape of JSON paths examined by plugin tests."""

from typing import overload

from pydantic import JsonValue


@overload
def json_at[T](
    value: JsonValue, key: str | int, *remaining: str | int, expected: type[T]
) -> T: ...


@overload
def json_at(
    value: JsonValue, key: str | int, *remaining: str | int
) -> JsonValue: ...


def json_at[T](
    value: JsonValue,
    key: str | int,
    *remaining: str | int,
    expected: type[T] | None = None,
) -> JsonValue | T:
    """Read a JSON path and require an object for keys or an array for indices."""

    for step in (key, *remaining):
        if isinstance(step, str) and isinstance(value, dict):
            value = value[step]
        elif isinstance(step, int) and isinstance(value, list):
            value = value[step]
        else:
            raise AssertionError(
                f"Invalid JSON container for path step {step!r}"
            )
    if expected is not None and not isinstance(value, expected):
        raise AssertionError(f"Expected a {expected.__name__} at the JSON path")
    return value
