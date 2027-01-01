"""Private, append-only controller for the adversarial benchmark.

A worker receives the bytes returned by issue in a fresh environment. Never
mount the controller, another side's working files, or the grading inputs.
"""

import hashlib
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from valdorne_court import Side, View


class Phase(StrEnum):
    """Fixed before live calls. Filing, technical receipt and service differ."""

    PETITION = "petition"
    DEFENCE = "defence"
    REPLY = "reply"
    REJOINDER = "rejoinder"
    SUPPLEMENT = "supplement"


def gate(phase: object, milliseconds: int, tokens: int, micro_usd: int) -> bool:
    """Check the whole stage including retrieval, rendering and re-reading."""
    if not isinstance(phase, Phase):
        return False
    limits = {
        Phase.PETITION: 600,
        Phase.DEFENCE: 1500,
        Phase.REPLY: 1500,
        Phase.REJOINDER: 1200,
        Phase.SUPPLEMENT: 900,
    }
    return all(
        type(value) is int and 0 < value <= limit
        for value, limit in (
            (milliseconds, 1000 * limits[phase]),
            (tokens, 500000),
            (micro_usd, 2000000),
        )
    )


@dataclass(frozen=True, slots=True)
class Trial:
    """The common pin covers corpus, service, adverse briefs and limits."""

    arm: str
    run: str
    common: str
    passed: bool


def compare(runs: Sequence[Trial]) -> bool:
    """A necessary replication test only. Include failed and interrupted runs."""
    return (
        Counter(item.arm for item in runs)
        == {"single": 3, "sol": 3, "terra": 3}
        and len({item.common for item in runs}) == 1
        and len({item.run for item in runs}) == 9
        and all(
            item.run
            and item.passed is True
            and re.fullmatch("[a-f0-9]{64}", item.common)
            for item in runs
        )
    )


@dataclass(frozen=True, slots=True, repr=False)
class Bundle:
    """An immutable snapshot of public submissions or one private instruction."""

    entries: tuple[tuple[str, bytes], ...]

    @classmethod
    def freeze(cls, files: Mapping[str, bytes]) -> "Bundle":
        return cls(tuple(sorted(files.items())))

    def __post_init__(self) -> None:
        if not 1 <= len(self.entries) <= 512 or len(
            {name.casefold() for name, _ in self.entries}
        ) != len(self.entries):
            raise ValueError("Invalid bundle size or duplicate paths")
        total = 0
        for name, data in self.entries:
            if (
                not all(
                    re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,192}", component)
                    for component in name.split("/")
                )
                or not data
                or type(data) is not bytes
            ):
                raise ValueError("Unsafe bundle entry")
            total += len(data)
        if total > 128 * 1024 * 1024:
            raise ValueError("Oversized stage")

    def digest(self) -> str:
        value = hashlib.sha256(b"court-bundle-v3\0")
        for path, data in self.entries:
            value.update(
                path.encode("ascii") + b"\0" + hashlib.sha256(data).digest()
            )
        return value.hexdigest()


def _original_suffix(key: str, data: bytes) -> str:
    """Check a flat original's media signature after upstream content validation."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", key):
        raise ValueError("Invalid exhibit key")
    suffix = key.rpartition(".")[2].lower()
    if suffix == "pdf" and data.startswith(b"%PDF-"):
        return suffix
    if suffix == "png" and data.startswith(b"\x89PNG\r\n\x1a\n"):
        return suffix
    raise ValueError("Unsupported exhibit")


class Exchange:
    """Export a new allowlisted packet from the controller's current view."""

    def __init__(
        self,
        mandates: Mapping[Side, Bundle],
        *,
        historical: frozenset[str] = frozenset(),
    ) -> None:
        """Only the controller can pin pre-existing, previously communicated packets."""
        if (
            set(mandates) != set(Side)
            or len({item.digest() for item in mandates.values()}) != 2
        ):
            raise ValueError("Missing or shared mandates")
        self._approved = set(historical)
        self._own = dict(mandates)
        self._received: dict[str, Bundle] = {}

    def publication(
        self,
        side: Side,
        pleading: bytes,
        exhibits: Sequence[tuple[int, str, str]],
        *,
        first_number: int = 1,
    ) -> Bundle:
        """Freeze only the authorised brief and the author's numbered originals.

        The trusted controller supplies the checked PDF and the approved schedule
        of (number, original key, SHA-256). Neither deposit nor service occurs here.
        """
        if (
            type(side) is not Side
            or type(pleading) is not bytes
            or not pleading.startswith(b"%PDF-")
        ):
            raise ValueError("Expected an author and a PDF brief")
        if (
            type(first_number) is not int
            or not 1 <= first_number <= 9999
            or len(exhibits) > 511
        ):
            raise ValueError("Invalid schedule bounds")

        owned = dict(self._own[side].entries)
        selected = {"brief.pdf": pleading}
        seen = {hashlib.sha256(pleading).hexdigest()}
        for expected, (number, key, pin) in enumerate(exhibits, first_number):
            if type(number) is not int or number != expected or number > 9999:
                raise ValueError("Discontinuous exhibit schedule")
            original = owned.get(key)
            if original is None:
                raise ValueError("Exhibit outside author scope")
            suffix = _original_suffix(key, original)
            digest = hashlib.sha256(original).hexdigest()
            if digest != pin or digest in seen:
                raise ValueError("Unverified or duplicate exhibit")
            seen.add(digest)
            selected[f"E{number:02}.{suffix}"] = original
        packet = Bundle.freeze(selected)
        self._approved.add(packet.digest())
        return packet

    def deposit(self, name: str, publications: Bundle) -> str:
        """Register public bytes once. Service remains a distinct court act."""
        if (
            not re.fullmatch("[a-z_]{1,48}", name)
            or name in {"own", "court"}
            or name in self._received
            or publications in self._own.values()
            or publications.digest() not in self._approved
        ):
            raise ValueError("Invalid or repeated publication")
        self._received[name] = publications
        return publications.digest()

    def issue(self, recipient: Side, state: View) -> dict[str, bytes]:
        """Accept only a view from the trusted court, never worker input."""
        if recipient is not state.side:
            raise ValueError("Wrong recipient")
        result = {
            "own/" + path: data for path, data in self._own[recipient].entries
        }
        result["court.json"] = state.model_dump_json().encode()
        for name, digest in state.documents.items():
            published = self._received.get(name)
            if published is None or published.digest() != digest:
                raise ValueError("Unbound or stale publication")
            result.update(
                {name + "/" + path: data for path, data in published.entries}
            )
        return result
