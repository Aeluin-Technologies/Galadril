"""Private HippoRAG wire types. No engine, model or grader dependency."""

from base64 import b64decode, b64encode
from math import isfinite
from struct import Struct
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field

MAX_FRAME = 80 * 1024 * 1024
_VECTOR = Struct("<1024d")
type Vector = tuple[float, ...]
type FieldText = Annotated[str, Field(min_length=1, max_length=256)]
type Triples = Annotated[
    tuple[tuple[FieldText, FieldText, FieldText], ...], Field(max_length=8)
]
type Unit = Annotated[str, Field(min_length=1, max_length=16384)]
type Encoded = Annotated[str, Field(min_length=10924, max_length=10924)]


class Refused(ValueError):
    """The grader counts this history as a failure with zero credit."""


class HiddenError(Refused):
    """The retriever swallowed an error before returning a ranking."""


class MissingSeeds(Refused):
    """No seeds survived despite the nonempty approved inventory."""


class _Frame(BaseModel):
    model_config = ConfigDict(
        strict=True, frozen=True, extra="forbid", hide_input_in_errors=True
    )

    def wire(self) -> bytes:
        """Serialize exactly one bounded frame including its LF."""
        payload = self.model_dump_json().encode() + b"\n"
        if len(payload) > MAX_FRAME:
            raise Refused
        return payload

    @classmethod
    def parse(cls, raw: bytes) -> Self:
        """Require one canonical payload, rejecting duplicate fields."""
        if len(raw) >= MAX_FRAME:
            raise Refused
        try:
            frame = cls.model_validate_json(raw)
            if frame.wire() != raw + b"\n":
                raise Refused
            return frame
        except ValueError:
            raise Refused from None


class Ranking(_Frame):
    """Complete unit ordinals and the observed retrieval path."""

    order: tuple[int, ...] = Field(min_length=1, max_length=256)
    used_graph: bool
    upstream_order: tuple[int, ...] = Field(min_length=1, max_length=256)
    aliases: int = Field(ge=0, lt=256)


class Documents(_Frame):
    """All history features supplied before question exposure."""

    texts: tuple[Unit, ...] = Field(min_length=1, max_length=256)
    facts: tuple[Triples, ...] = Field(min_length=1, max_length=256)
    vectors: tuple[Encoded, ...] = Field(min_length=1, max_length=256)
    extras: tuple[Encoded, ...] = Field(max_length=6144)
    profile: str = Field(pattern="^[a-f0-9]{64}$")


class Question(_Frame):
    """Single normalized query with a trained vector."""

    query: str = Field(min_length=1, max_length=2048)
    vector: Encoded


def _normalized(text: str) -> str:
    return " ".join(
        "".join(c if c.isalnum() else " " for c in text.casefold()).split()
    )


def auxiliary(
    texts: tuple[str, ...], facts: tuple[Triples, ...]
) -> tuple[str, ...]:
    """Plan unique extra encoder inputs. The worker verifies against Scribe before seal."""
    if not 1 <= len(texts) <= 256 or len(facts) != len(texts):
        raise Refused
    endpoints: dict[str, None] = {}
    literals: dict[tuple[str, ...], str] = {}
    for rows in facts:
        if len(rows) > 8:
            raise Refused
        for row in rows:
            key = tuple(map(_normalized, row))
            if len(key) != 3 or not all(key):
                raise Refused
            endpoints[key[0]] = endpoints[key[2]] = None
            value = " ".join(row)
            literals[key] = min(literals.get(key, value), value)
    for value in literals.values():
        endpoints[value] = None
    for text in texts:
        endpoints.pop(text, None)
    return tuple(endpoints)


def _encode(vector: Vector) -> str:
    if len(vector) != 1024 or not all(map(isfinite, vector)):
        raise Refused
    return b64encode(_VECTOR.pack(*vector)).decode("ascii")


def decode(encoded: str) -> Vector:
    """Restore one exact, fixed-width finite little-endian embedding."""
    raw = b64decode(encoded, validate=True)
    if len(raw) != _VECTOR.size:
        raise Refused
    vector: Vector = _VECTOR.unpack(raw)
    if _encode(vector) != encoded:
        raise Refused
    return vector


def documents(
    texts: tuple[str, ...],
    facts: tuple[Triples, ...],
    vectors: tuple[Vector, ...],
    extras: tuple[Vector, ...],
    profile: str,
) -> bytes:
    """Bind all occurrence vectors and ordered auxiliary embeddings before query."""
    if len(texts) != len(vectors) or len(extras) != len(
        auxiliary(texts, facts)
    ):
        raise Refused
    aliases: dict[str, Vector] = {}
    for text, vector in zip(texts, vectors, strict=True):
        if aliases.setdefault(text, vector) != vector:
            raise Refused
    try:
        return Documents(
            texts=texts,
            facts=facts,
            vectors=tuple(map(_encode, vectors)),
            extras=tuple(map(_encode, extras)),
            profile=profile,
        ).wire()
    except ValueError:
        raise Refused from None


def question(query: str, vector: Vector) -> bytes:
    """Encode the sole post-seal question including LF."""
    try:
        return Question(query=query, vector=_encode(vector)).wire()
    except ValueError:
        raise Refused from None


def ranking(result: bytes) -> Ranking:
    """Parse a terminal reply after the caller has removed the LF."""
    if result == b"HIDDEN_ERROR":
        raise HiddenError
    if result == b"MISSING_SEEDS":
        raise MissingSeeds
    if len(result) > 4096:
        raise Refused
    row = Ranking.parse(result)
    expected = list(range(len(row.order)))
    if (
        sorted(row.order) != expected
        or sorted(row.upstream_order) != expected
        or row.aliases >= len(expected)
    ):
        raise Refused
    return row
