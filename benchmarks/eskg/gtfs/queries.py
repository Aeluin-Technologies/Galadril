"""Fixed SELECT roster and explicit Madrid parameter policy."""

import re
from contextlib import ExitStack
from datetime import date
from hashlib import sha256
from heapq import merge
from pathlib import Path
from typing import Self


def bind(query: str, agency: str, route: str, day: str) -> str:
    """Bind the raw source templates only with validated non-executable terms."""
    if not all(
        re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_-]*", key)
        for key in (agency, route)
    ):
        raise ValueError("Unsafe GTFS identifier")
    date_term = f'"{date.fromisoformat(day).isoformat()}"'
    typed = date_term + "^^xsd:date"
    parameters = {
        "%DATE%^^xsd:date": typed,
        "%AGENCYID%": agency,
        "%ROUTEID%": route,
        "%LATMEAN%": "40.4",
        "%AVERAGELAT%": "40.4",
        "%STRING%": '"a"',
        "%DATE1%": '"1900-01-01"^^xsd:date',
        "%DATE2%": '"2100-01-01"^^xsd:date',
        "%DATE%": typed,
    }
    for key, value in parameters.items():
        query = query.replace(key, value)
    if re.search(
        r"%\w+%|\sSERVICE\s*(?:SILENT\s*)?[<?$]", query, re.IGNORECASE
    ):
        raise ValueError("Unexpected parameter or federated operation")
    return query


def result_hash(rows: list[bytes]) -> str:
    """Commit to the entire binding bag, preserving duplicates and unbound terms."""
    digest = sha256()
    for row in sorted(rows):
        digest.update(len(row).to_bytes(8, "big"))
        digest.update(row)
    return digest.hexdigest()


class SolutionBag:
    """Bound the sort working set while preserving the original byte commitments."""

    def __init__(self, root: Path | None, limit: int = 128 << 20) -> None:
        self.root = root
        self.limit = limit
        self.rows: list[bytes] = []
        self.pending = 0
        self.count = 0
        self.parts: list[Path] = []

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        for path in self.parts:
            path.unlink()

    def add(self, row: bytes) -> None:
        """Append one compact JSON binding in original solution order."""
        if b"\n" in row:
            raise ValueError("Invalid compact JSON row")
        if self.root is None and self.count >= 2_000_000:
            raise ValueError("Solution materialization budget exhausted")
        self.rows.append(row)
        self.count += 1
        self.pending += len(row) + 1
        if self.root is not None and self.pending >= self.limit:
            self._flush()

    def _flush(self) -> None:
        if self.root is None or len(self.parts) >= 384:
            raise ValueError("External sort capacity exceeded")
        path = self.root / f"bag-{len(self.parts)}.jsonl"
        with path.open("xb") as file:
            self.parts.append(path)
            for row in sorted(self.rows):
                file.write(row + b"\n")
        self.rows.clear()
        self.pending = 0

    def digest(self) -> str:
        """Merge sorted runs with duplicate rows intact."""
        if not self.parts:
            return result_hash(self.rows)
        if self.rows:
            self._flush()
        digest = sha256()
        with ExitStack() as stack:
            files = [
                stack.enter_context(path.open("rb")) for path in self.parts
            ]
            for line in merge(*files):
                row = line.removesuffix(b"\n")
                digest.update(len(row).to_bytes(8, "big"))
                digest.update(row)
        return digest.hexdigest()
