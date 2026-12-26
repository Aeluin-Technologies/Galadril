"""Private single-history feature process and strict two-phase client codec."""

from __future__ import annotations

import base64
import struct
import sys
import tempfile
from contextlib import redirect_stdout
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, BinaryIO, Protocol

from embeddings.encoder import (
    DIMENSIONS,
    Encoder,
    Matrix,
    Quota,
    Tokenizer,
    Usage,
    Vector,
    _validated,
    profile,
)
from pydantic import BaseModel, ConfigDict, Field, model_validator

_INPUT = 16 << 20
_OUTPUT = 80 << 20
_SMALL = 32 << 10
_ROW = struct.Struct(f"<{DIMENSIONS}d")
_Text = Annotated[str, Field(min_length=1, max_length=16384)]


class _Frame(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    def wire(self, limit: int) -> bytes:
        line = self.model_dump_json().encode() + b"\n"
        if len(line) > limit:
            raise ValueError("Oversized frame")
        return line


def _parse[T: _Frame](frame: type[T], line: bytes, limit: int) -> T:
    if len(line) > limit or not line.endswith(b"\n"):
        raise ValueError("Invalid feature framing")
    value = frame.model_validate_json(line)
    if value.wire(limit) != line:
        raise ValueError("Noncanonical feature frame")
    return value


class _History(_Frame):
    texts: tuple[_Text, ...] = Field(min_length=1, max_length=256)
    anchors: tuple[_Text, ...] = Field(min_length=1, max_length=256)
    auxiliary: tuple[_Text, ...] = Field(max_length=6144)

    @model_validator(mode="after")
    def check_alignment(self) -> _History:
        if len(self.texts) != len(self.anchors) or len(
            self.auxiliary
        ) > 24 * len(self.texts):
            raise ValueError("Misaligned features")
        if any(
            not t.strip()
            for row in (self.texts, self.anchors, self.auxiliary)
            for t in row
        ):
            raise ValueError("Empty feature")
        return self


class _Query(_Frame):
    query: str = Field(min_length=1, max_length=2048)


class _Packet(_Frame):
    vectors: tuple[str, ...] = Field(min_length=1, max_length=256)
    extras: tuple[str, ...] = Field(max_length=6144)
    prefix_lengths: tuple[int, ...] = Field(min_length=1, max_length=256)
    profile: str
    usage: Usage


class _Answer(_Frame):
    vector: str
    usage: Usage


@dataclass(frozen=True, slots=True)
class Features:
    """Immutable document features in occurrence order, prior to query release."""

    vectors: Matrix
    extras: Matrix
    prefix_lengths: tuple[int, ...]
    profile: str
    usage: Usage


@dataclass(frozen=True, slots=True)
class Question:
    """Sealed-history query response with cumulative debits."""

    vector: Vector
    usage: Usage


def _pack(vector: Vector) -> str:
    return base64.b64encode(_ROW.pack(*_validated(vector))).decode("ascii")


def _unpack(text: str) -> Vector:
    if len(text) != 4 * ((_ROW.size + 2) // 3):
        raise ValueError("Wrong feature width")
    raw = base64.b64decode(text, validate=True)
    if len(raw) != _ROW.size or base64.b64encode(raw).decode("ascii") != text:
        raise ValueError("Invalid feature encoding")
    return _validated(_ROW.unpack(raw))


def encode_history(
    texts: tuple[str, ...], anchors: tuple[str, ...], auxiliary: tuple[str, ...]
) -> bytes:
    """Encode only admitted pre-query inputs."""
    return _History(texts=texts, anchors=anchors, auxiliary=auxiliary).wire(
        _INPUT
    )


def decode_history(
    line: bytes,
    texts: tuple[str, ...],
    anchors: tuple[str, ...],
    auxiliary: tuple[str, ...],
) -> Features:
    """Check shape and charges. The supervisor must match the pinned profile."""
    _History(texts=texts, anchors=anchors, auxiliary=auxiliary)
    packet = _parse(_Packet, line, _OUTPUT)
    usage = packet.usage
    if (
        len(packet.vectors) != len(texts)
        or len(packet.extras) != len(auxiliary)
        or len(packet.prefix_lengths) != len(anchors)
        or any(
            not 0 <= n <= len(t)
            for n, t in zip(packet.prefix_lengths, anchors, strict=True)
        )
        or packet.profile != profile(usage.device_peak > 0)
        or usage.query != 0
        or not len(texts) <= usage.document <= 8192 * len(texts)
        or not len(auxiliary) <= usage.auxiliary <= 8192 * len(auxiliary)
        or usage.probes != 2 * (usage.document + usage.auxiliary)
        or usage.prefix < len(texts)
    ):
        raise ValueError("Inconsistent history response")
    return Features(
        tuple(map(_unpack, packet.vectors)),
        tuple(map(_unpack, packet.extras)),
        packet.prefix_lengths,
        packet.profile,
        usage,
    )


def encode_query(query: str) -> bytes:
    """Encode exactly one query after the history seal."""
    if not query.strip():
        raise ValueError("Empty query")
    return _Query(query=query).wire(_SMALL)


def decode_query(line: bytes, previous: Features) -> Question:
    """Accept only a single query debit on the original feature ledger."""
    answer = _parse(_Answer, line, _SMALL)
    usage = answer.usage
    if (
        not 1 <= usage.query <= 2048
        or previous.profile != profile(usage.device_peak > 0)
        or usage
        != previous.usage.debit(
            query=usage.query,
            probes=2 * usage.query,
            device_peak=usage.device_peak,
        )
    ):
        raise ValueError("Inconsistent query response")
    return Question(_unpack(answer.vector), usage)


class _Backend(Protocol):
    profile: str
    meter: Usage

    def prefix(self, text: str, limit: int = 512) -> str: ...
    def encode(
        self,
        texts: tuple[str, ...],
        *,
        query: bool = False,
        auxiliary: bool = False,
    ) -> Matrix: ...


def decode_refusal(line: bytes) -> Usage:
    """Recover the last admitted cumulative usage from a terminal refusal."""
    if len(line) > _SMALL or not line.startswith(b"REFUSED "):
        raise ValueError("Invalid refusal")
    usage = Usage.model_validate_json(line[8:])
    if line != _refusal(usage):
        raise ValueError("Noncanonical refusal")
    return usage


def _refusal(usage: Usage) -> bytes:
    return f"REFUSED {usage.model_dump_json()}\n".encode()


def serve(encoder: _Backend, source: BinaryIO, sink: BinaryIO) -> None:
    """Refuse only known limits and let protocol or runtime failures propagate."""
    try:
        _serve(encoder, source, sink)
    except Quota:
        sink.write(_refusal(encoder.meter))
        sink.flush()


def _serve(encoder: _Backend, source: BinaryIO, sink: BinaryIO) -> None:
    """Seal the pre-query history before receiving the terminal query and EOF."""
    history = _parse(_History, source.readline(_INPUT + 1), _INPUT)
    lengths = tuple(len(encoder.prefix(t)) for t in history.anchors)
    vectors = tuple(map(_pack, encoder.encode(history.texts)))
    extras = (
        tuple(map(_pack, encoder.encode(history.auxiliary, auxiliary=True)))
        if history.auxiliary
        else ()
    )
    packet = _Packet(
        vectors=vectors,
        extras=extras,
        prefix_lengths=lengths,
        profile=encoder.profile,
        usage=encoder.meter,
    )
    sink.write(packet.wire(_OUTPUT))
    sink.write(b"SEALED\n")
    sink.flush()
    request = _parse(_Query, source.readline(_SMALL + 1), _SMALL)
    if source.read(1):
        raise ValueError("Trailing input")
    (vector,) = encoder.encode((request.query,), query=True)
    sink.write(_Answer(vector=_pack(vector), usage=encoder.meter).wire(_SMALL))
    sink.flush()


class Lengths(_Frame):
    """Common tokenizer receipt without any trained coordinates."""

    prefix_lengths: tuple[int, ...] = Field(min_length=1, max_length=256)
    profile: str
    usage: Usage


class _Count(_Frame):
    usage: Usage


class _Auxiliary(_Frame):
    auxiliary: tuple[_Text, ...] = Field(min_length=1, max_length=6144)


class _Rows(_Frame):
    extras: tuple[str, ...] = Field(min_length=1, max_length=6144)
    profile: str
    usage: Usage


@dataclass(frozen=True, slots=True)
class Extras:
    """An isolated graph inventory with no document or query features."""

    extras: Matrix
    profile: str
    usage: Usage


class _Vocabulary(Protocol):
    profile: str
    meter: Usage

    def prefix(self, text: str, limit: int = 512) -> str: ...
    def count(self, text: str, *, query: bool = False) -> int: ...


def decode_lengths(line: bytes, anchors: tuple[str, ...]) -> Lengths:
    """Verify admission counters and ordinal alignment without running inference."""
    packet = _parse(Lengths, line, _SMALL)
    usage = packet.usage
    if (
        len(packet.prefix_lengths) != len(anchors)
        or any(
            not 0 <= n <= len(t)
            for n, t in zip(packet.prefix_lengths, anchors, strict=True)
        )
        or packet.profile != profile(False)
        or usage != Usage(prefix=usage.prefix, probes=usage.probes)
        or not len(anchors) <= usage.probes <= 8192 * len(anchors)
        or usage.prefix < len(anchors)
    ):
        raise ValueError("Invalid tokenizer receipt")
    return packet


def decode_count(line: bytes, previous: Lengths) -> Usage:
    """Charge the sole tokenizer probe for the templated query."""
    usage = _parse(_Count, line, _SMALL).usage
    delta = usage.probes - previous.usage.probes
    if not 1 <= delta <= 2048 or previous.usage.debit(probes=delta) != usage:
        raise ValueError("Invalid query token count")
    return usage


def encode_extras(auxiliary: tuple[str, ...]) -> bytes:
    """Submit graph-only inputs without access to the common documents."""
    return _Auxiliary(auxiliary=auxiliary).wire(_INPUT)


def decode_extras(line: bytes, auxiliary: tuple[str, ...]) -> Extras:
    """Check graph inventory cardinality and the isolated inference charges."""
    packet = _parse(_Rows, line, _OUTPUT)
    usage = packet.usage
    if (
        len(packet.extras) != len(auxiliary)
        or packet.profile != profile(False)
        or not len(auxiliary) <= usage.auxiliary <= 8192 * len(auxiliary)
        or usage != Usage(auxiliary=usage.auxiliary, probes=2 * usage.auxiliary)
    ):
        raise ValueError("Invalid auxiliary receipt")
    return Extras(tuple(map(_unpack, packet.extras)), packet.profile, usage)


def serve_lengths(
    encoder: _Vocabulary, source: BinaryIO, sink: BinaryIO
) -> None:
    """Run only the vocabulary used for eligibility and context packing."""
    history = _parse(_History, source.readline(_INPUT + 1), _INPUT)
    if history.auxiliary:
        raise ValueError("Unexpected graph input")
    try:
        for text in history.texts:
            encoder.count(text)
        lengths = tuple(len(encoder.prefix(t)) for t in history.anchors)
        sink.write(
            Lengths(
                prefix_lengths=lengths,
                profile=encoder.profile,
                usage=encoder.meter,
            ).wire(_SMALL)
        )
        sink.write(b"SEALED\n")
        sink.flush()
        request = _parse(_Query, source.readline(_SMALL + 1), _SMALL)
        if source.read(1):
            raise ValueError("Trailing input")
        encoder.count(request.query, query=True)
        sink.write(_Count(usage=encoder.meter).wire(_SMALL))
    except Quota:
        sink.write(_refusal(encoder.meter))
    sink.flush()


def serve_extras(encoder: _Backend, source: BinaryIO, sink: BinaryIO) -> None:
    """Seal the graph-only inputs and accept a constant terminator instead of a query."""
    request = _parse(_Auxiliary, source.readline(_INPUT + 1), _INPUT)
    try:
        vectors = encoder.encode(request.auxiliary, auxiliary=True)
        response = _Rows(
            extras=tuple(map(_pack, vectors)),
            profile=encoder.profile,
            usage=encoder.meter,
        ).wire(_OUTPUT)
    except Quota:
        response = _refusal(encoder.meter)
    sink.write(b"SEALED\n")
    sink.flush()
    if source.readline(8) != b"FINISH\n" or source.read(1):
        raise ValueError("Unexpected auxiliary input")
    sink.write(response)
    sink.flush()


def require_denied(path: Path) -> None:
    """A missing file or readable source cannot establish isolation."""
    try:
        with path.open("rb"):
            raise RuntimeError("Readable protected source")
    except PermissionError:
        return


def main(args: list[str]) -> int:
    """Execute one supervised history. Keep text and errors off the wire."""
    if len(args) != 4 and (
        len(args) != 5 or args[-1] not in ("--metal", "--extras", "--tokenizer")
    ):
        return 2
    for target in args[:3]:
        require_denied(Path(target))
    print("DENIED", flush=True)
    # S3Loader resolves the cache default at import. Avoid probing for a writable path.
    tempfile.tempdir = str(Path.cwd())
    sink = sys.stdout.buffer
    with redirect_stdout(sys.stderr):
        device = None
        mode = args[4] if len(args) == 5 else ""
        if mode == "--tokenizer":
            vocabulary = Tokenizer(Path(args[3]))
            try:
                serve_lengths(vocabulary, sys.stdin.buffer, sink)
            finally:
                vocabulary.close()
            return 0
        if mode == "--metal":
            from meter.metal import allocated_bytes

            device = allocated_bytes
        encoder = Encoder(
            Path(args[3]), metal=device is not None, device=device
        )
        try:
            handler = serve_extras if mode == "--extras" else serve
            handler(encoder, sys.stdin.buffer, sink)
        finally:
            encoder.close()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception:
        sys.exit(1)
