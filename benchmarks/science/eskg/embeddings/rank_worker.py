"""Dense and hybrid selection with a private document seal and no text access."""

import sys
from pathlib import Path
from typing import BinaryIO

from embeddings.encoder import Matrix, Vector, dense_order, hybrid_order
from embeddings.worker import (
    _SMALL,
    _Frame,
    _pack,
    _parse,
    _unpack,
    require_denied,
)
from pydantic import Field

_LIMIT = 4 << 20


class _Documents(_Frame):
    vectors: tuple[str, ...] = Field(min_length=1, max_length=256)


class _Request(_Frame):
    vector: str
    lexical: tuple[int, ...] = Field(max_length=256)


class _Order(_Frame):
    order: tuple[int, ...] = Field(min_length=1, max_length=256)


def encode_documents(vectors: Matrix) -> bytes:
    """Encode document vectors alone before search."""
    if not 1 <= len(vectors) <= 256:
        raise ValueError("Invalid feature count")
    return _Documents(vectors=tuple(map(_pack, vectors))).wire(_LIMIT)


def encode_request(vector: Vector, lexical: tuple[int, ...] = ()) -> bytes:
    """Encode the sealed query and any authorized lexical ranks."""
    return _Request(vector=_pack(vector), lexical=lexical).wire(_SMALL)


def decode_order(line: bytes, count: int) -> tuple[int, ...]:
    """Require a full permutation of the exact document set."""
    order = _parse(_Order, line, _SMALL).order
    if len(order) != count or sorted(order) != list(range(count)):
        raise ValueError("Incomplete or invalid permutation")
    return order


def serve(mode: str, source: BinaryIO, sink: BinaryIO) -> None:
    """Run one frozen ranker without access to the history or grader."""
    if mode not in ("dense", "hybrid"):
        raise ValueError("Invalid ranking method")
    docs = _parse(_Documents, source.readline(_LIMIT + 1), _LIMIT)
    vectors = tuple(map(_unpack, docs.vectors))
    sink.write(b"SEALED\n")
    sink.flush()
    request = _parse(_Request, source.readline(_SMALL + 1), _SMALL)
    if (
        source.read(1)
        or (mode == "dense" and request.lexical)
        or any(not 0 <= i < len(vectors) for i in request.lexical)
    ):
        raise ValueError("Invalid branch inputs")
    order = dense_order(_unpack(request.vector), vectors)
    if mode == "hybrid":
        order = hybrid_order(request.lexical, order)
    sink.write(_Order(order=order).wire(_SMALL))
    sink.flush()


def main(args: list[str]) -> int:
    """Require supervisor controls and expose no free-form diagnostics."""
    if len(args) != 4:
        return 2
    for target in args[:3]:
        require_denied(Path(target))
    print("DENIED", flush=True)
    serve(args[3], sys.stdin.buffer, sys.stdout.buffer)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception:
        sys.exit(1)
