"""Meter disclosures independently of indexing, score calculation and model behavior."""

from collections.abc import Sequence
from dataclasses import dataclass, field


@dataclass(slots=True)
class EvidenceBudget:
    """Reserve unique opaque message IDs before giving a tool result to the solver."""

    _seen: set[str] = field(default_factory=set, init=False)
    _sealed: bool = field(default=False, init=False)
    calls: int = field(default=0, init=False)
    returned: int = field(default=0, init=False)

    @property
    def consulted(self) -> int:
        """Count unique messages disclosed across all tools in the trial."""
        return len(self._seen)

    def admit(self, ranked: Sequence[str]) -> tuple[str, ...]:
        """Keep repeat results available without charging them as novel evidence."""
        if self._sealed:
            raise ValueError("Closed trial")
        self.calls += 1
        admitted: list[str] = []
        for key in dict.fromkeys(ranked):
            if key in self._seen or self.consulted < 120:
                self._seen.add(key)
                admitted.append(key)
        self.returned += len(admitted)
        return tuple(admitted)

    def require_admitted(self, references: Sequence[str]) -> None:
        """Refuse references outside this open trial even when issued after initial ranking."""
        if self._sealed or not self._seen.issuperset(references):
            raise ValueError("Unmetered reference")

    def select(self, ranking: Sequence[str]) -> tuple[str, ...]:
        """Reject guesses, duplicate padding and overflow before closing the trace."""
        if (
            self._sealed
            or len(ranking) > 50
            or len(set(ranking)) != len(ranking)
            or not self._seen.issuperset(ranking)
        ):
            raise ValueError("Invalid trial ranking")
        self._sealed = True
        return tuple(ranking)
