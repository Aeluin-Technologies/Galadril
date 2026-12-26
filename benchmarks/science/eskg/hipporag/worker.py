"""One private two-phase retrieval. Requires the external denial supervisor."""

import sys
from pathlib import Path
from typing import BinaryIO

from official import Index, prepare
from official_client import (
    MAX_FRAME,
    Documents,
    HiddenError,
    MissingSeeds,
    Question,
    Refused,
    Vector,
    auxiliary,
    decode,
)


def _index(parent: Path, docs: Documents) -> Index:
    scope = prepare(docs.texts, docs.facts)
    # Scribe is authoritative. Fail before indexing if our pure planning mirror drifts.
    extra = auxiliary(docs.texts, docs.facts)
    expected = dict.fromkeys(scope.inputs)
    for text in docs.texts:
        expected.pop(text, None)
    if tuple(expected) != extra:
        raise Refused
    vectors: dict[str, Vector] = {}
    for text, encoded in zip(docs.texts, docs.vectors, strict=True):
        vector = decode(encoded)
        if vectors.setdefault(text, vector) != vector:
            raise Refused
    for term, value in zip(extra, docs.extras, strict=True):
        vectors[term] = decode(value)
    return Index(
        parent, scope, tuple(vectors[t] for t in scope.inputs), docs.profile
    )


def _line(source: BinaryIO, limit: int) -> bytes:
    line = source.readline(limit)
    if not line.endswith(b"\n"):
        raise Refused
    return line[:-1]


def exchange(parent: Path, source: BinaryIO, sink: BinaryIO) -> None:
    """Seal after complete upstream indexing. Write no ranking until EOF and cleanup."""
    try:
        with _index(parent, Documents.parse(_line(source, MAX_FRAME))) as index:
            sink.write(b"SEALED\n")
            sink.flush()
            query = Question.parse(_line(source, 32768))
            if source.read(1):
                raise Refused
            result = index.retrieve(query.query, decode(query.vector)).wire()
    except HiddenError:
        result = b"HIDDEN_ERROR\n"
    except MissingSeeds:
        result = b"MISSING_SEEDS\n"
    except Exception:
        result = b"REFUSED\n"
    sink.write(result)
    sink.flush()


def denied(paths: tuple[Path, ...]) -> bool:
    """Require explicit denial of all three prevalidated canaries before ingest."""
    if len(set(paths)) != 3 or len(paths) != 3:
        return False
    for path in paths:
        try:
            with path.open("rb"):
                return False
        except PermissionError:
            continue
        except OSError:
            return False
    return True


def main() -> int:
    """Run in the supervisor's fresh disposable scratch directory."""
    if not denied(tuple(map(Path, sys.argv[1:]))):
        return 2
    sys.stdout.buffer.write(b"DENIED\n")
    sys.stdout.buffer.flush()
    exchange(Path.cwd(), sys.stdin.buffer, sys.stdout.buffer)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
