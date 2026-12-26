"""Data-only client for the isolated native lexical and walk process."""

import math


def _text(value: str, limit: int) -> bytes:
    if (
        len(value) > limit
        or not value.strip()
        or "\n" in value
        or "\r" in value
    ):
        raise ValueError("Invalid native text")
    return value.encode("utf-8") + b"\n"


def _vector(values: tuple[float, ...]) -> bytes:
    if len(values) != 1024 or any(
        not math.isfinite(x) or abs(x) > 2 for x in values
    ):
        raise ValueError("Invalid embedding")
    if abs(math.fsum(x * x for x in values) - 1) > 1e-5:
        raise ValueError("Unnormalized embedding")
    return (" ".join(map(repr, values)) + "\n").encode("ascii")


def documents(
    texts: tuple[str, ...], vectors: tuple[tuple[float, ...], ...]
) -> bytes:
    """Encode the ordered units for one fresh index, with no query."""
    if not 1 <= len(texts) <= 128 or (vectors and len(texts) != len(vectors)):
        raise ValueError("Invalid document count")
    result = bytearray(
        f"{len(texts)} {1024 if vectors else 0}\n".encode("ascii")
    )
    for i, text in enumerate(texts):
        result.extend(_text(text, 16384))
        if vectors:
            result.extend(_vector(vectors[i]))
    return bytes(result)


def question(query: str, vector: tuple[float, ...]) -> bytes:
    """Encode one post-seal question. The empty tuple means lexical only."""
    return _text(query, 2048) + (_vector(vector) if vector else b"")


def ranking(result: bytes, count: int) -> tuple[int, ...]:
    """Parse the positive ordinal list after removing the final LF."""
    if not 1 <= count <= 128 or len(result) > 4 * count:
        raise ValueError("Invalid response size")
    if not result:
        return ()
    values: list[int] = []
    for token in result.split(b" "):
        if (
            not token.isdigit()
            or len(token) > 3
            or (len(token) > 1 and token.startswith(b"0"))
        ):
            raise ValueError("Invalid ordinal")
        index = int(token)
        if index >= count or index in values:
            raise ValueError("Invalid ranking")
        values.append(index)
    return tuple(values)
