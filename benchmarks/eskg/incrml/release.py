"""Bind a complete timestamp roster to both independently pinned carrier files."""

import hashlib
import lzma
import tarfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from eskg.incrml.inventory import regular_files
from eskg.incrml.materialize import Snapshot
from eskg.incrml.source import Contract, Digest, Table, project_table
from eskg.incrml.traffic import Boards
from eskg.incrml.weather import stash


class _ManifestRecord(BaseModel):
    model_config = ConfigDict(
        strict=True, frozen=True, hide_input_in_errors=True
    )


class _Parameters(_ManifestRecord):
    mapping_file: str = Field(min_length=1, max_length=1024)


class _Step(_ManifestRecord):
    parameters: _Parameters


class _Manifest(_ManifestRecord):
    steps: tuple[_Step, ...] = Field(min_length=1, max_length=28761)


def verify_manifest(content: bytes, stamps: tuple[str, ...]) -> None:
    """Check execution order using only mapping names. Ignore executable fields."""
    metadata = _Manifest.model_validate_json(content)
    scheduled = tuple(
        PurePosixPath(step.parameters.mapping_file).name
        for step in metadata.steps
    )
    if scheduled != tuple(f"mapping_{stamp}.rml.ttl" for stamp in stamps):
        raise ValueError(
            f"Manifest disagrees with source chronology ({len(scheduled)} positions)"
        )


def timeline(data: set[str], mappings: set[str], count: int) -> tuple[str, ...]:
    """Accept only distinct canonical producer timestamps, each with a mapping."""
    if len(data) != count or data != mappings:
        raise ValueError(
            f"Unmatched source and mapping positions ({len(data)}, {len(mappings)})"
        )
    result = tuple(sorted(data))
    for label in result:
        try:
            parsed = datetime.fromisoformat(label)
        except ValueError:
            raise ValueError("Invalid source timestamp") from None
        if parsed.isoformat() != label or parsed.tzinfo is not None:
            raise ValueError("Unexpected timestamp representation")
    return result


@dataclass(frozen=True, slots=True)
class Capture:
    """A complete source roster and optional projected release data."""

    manifest: tuple[tuple[str, str, str], ...]
    history: tuple[Snapshot, ...]


def capture(
    path: Path,
    count: int,
    tables: frozenset[str],
    select: Callable[[str], tuple[str, str] | None],
    project: Callable[[str, bytes, dict[bytes, bytes]], None] | None,
) -> Capture:
    """Read pinned source bytes once in TAR order. Sort only by release labels.

    A selection yields (timestamp, table), using the empty table for a mapping.
    The second carrier needs only a digest comparison after admission of all
    scheduled source bodies and mappings.
    """
    folder = PurePosixPath(path.name.removesuffix(".tar.xz"), "data", "shared")
    metadata: bytes | None = None
    mappings: set[str] = set()
    signatures: dict[tuple[str, str], str] = {}
    states: dict[str, dict[bytes, bytes]] = {}
    weather = tables == frozenset({"observations"})
    maximum = (256 if weather else 128) << 20
    remaining = (
        288_000_000
        if weather
        else (100_000_000 if tables == frozenset({"boards"}) else 20_000_000)
    )
    with (
        lzma.LZMAFile(path, "rb") as decoded,
        tarfile.open(fileobj=decoded, mode="r|", bufsize=65536) as archive,
    ):
        for member in regular_files(archive):
            name = PurePosixPath(member.name)
            if name == folder.parent.parent / "metadata.json":
                if member.size > 32 << 20:
                    raise ValueError("Oversized metadata")
                source = archive.extractfile(member)
                if source is None:
                    raise ValueError("Missing metadata")
                with source:
                    metadata = source.read()
                continue
            if not name.is_relative_to(folder):
                continue
            pair = select(str(name.relative_to(folder)))
            if pair is None:
                continue
            stamp, table = pair
            if not table:
                if stamp in mappings or not member.size:
                    raise ValueError("Invalid or repeated mapping")
                mappings.add(stamp)
                continue
            if (
                pair in signatures
                or table not in tables
                or member.size > maximum
            ):
                raise ValueError("Unexpected source member")
            reader = archive.extractfile(member)
            if reader is None:
                raise ValueError("Missing selected source member")
            with reader:
                body = reader.read()
            signatures[pair] = hashlib.sha256(body).hexdigest()
            if project:
                state = states.setdefault(stamp, {})
                before = len(state)
                project(table, body, state)
                remaining -= len(state) - before
                if remaining < 0:
                    raise ValueError("Projected history exceeds budget")

    stamps = timeline({stamp for stamp, _ in signatures}, mappings, count)
    if metadata is None:
        raise ValueError("Missing source schedule")
    verify_manifest(metadata, stamps)
    if len(signatures) != len(tables) * count:
        raise ValueError("Incomplete projected tables")
    return Capture(
        tuple(
            (stamp, table, digest)
            for (stamp, table), digest in sorted(signatures.items())
        ),
        tuple(Snapshot(i, states[stamp]) for i, stamp in enumerate(stamps))
        if project
        else (),
    )


def timestamped(name: str) -> tuple[str, str]:
    """Pair each extensionless capture with its published RML mapping."""
    if name.startswith("mapping_") and name.endswith(".rml.ttl"):
        return name.removeprefix("mapping_").removesuffix(".rml.ttl"), ""
    return name, "station"


def rail(name: str) -> tuple[str, str] | None:
    """Select the timetable projection and the exact mapping positions."""
    if name.startswith("mapping_"):
        return timestamped(name)
    for table in ("trips", "calendar", "routes", "stops"):
        suffix = f"-{table}.txt"
        if name.endswith(suffix):
            return name.removesuffix(suffix), table
    return None


def traffic(name: str) -> tuple[str, str] | None:
    """Ignore derived RDF output. Select original XML and RML timestamps."""
    if name.endswith(".nt"):
        return None
    stamp, table = timestamped(name)
    return (stamp, "boards") if table else (stamp, "")


def observations(name: str) -> tuple[str, str] | None:
    """Select the original weather captures and exclude generated N-Triples."""
    pair = traffic(name)
    if pair is None:
        return None
    stamp, table = pair
    return (stamp, "observations") if table else (stamp, "")


class Profile(Contract):
    """Fixed archive digests and audited selection of complete source tables."""

    layout: Literal["BlueBike", "NMBS", "VVC", "KMI"] = "BlueBike"
    all_versions: Digest | None = None
    changes: Digest
    tables: tuple[Table, ...] = ()

    def require_all(self) -> str:
        """Refuse a paired comparison when only CHANGE was captured."""
        if self.all_versions is None:
            raise ValueError("Missing ALL archive pin")
        return self.all_versions

    def read(
        self, path: Path, count: int, *, project: bool, by_board: bool = False
    ) -> Capture:
        """Check source identity on both sides and materialize the ALL arm."""
        if self.layout == "KMI":

            def append_weather(
                _name: str, body: bytes, state: dict[bytes, bytes]
            ) -> None:
                state[b"release"] = stash(path.parent, body)

            return capture(
                path,
                count,
                frozenset({"observations"}),
                observations,
                append_weather if project else None,
            )
        if self.layout == "VVC":
            boards = Boards(by_board=by_board)

            def append_board(
                _name: str, body: bytes, state: dict[bytes, bytes]
            ) -> None:
                boards.project(body, state)

            return capture(
                path,
                count,
                frozenset({"boards"}),
                traffic,
                append_board if project else None,
            )
        schema = {item.name: item for item in self.tables}
        if not schema or len(schema) != len(self.tables):
            raise ValueError("Invalid source profile")

        def append(name: str, body: bytes, state: dict[bytes, bytes]) -> None:
            project_table(body, schema[name], state, 5_000_000)

        return capture(
            path,
            count,
            frozenset(schema),
            rail if self.layout == "NMBS" else timestamped,
            append if project else None,
        )


PROFILES: dict[str, Profile] = {
    "KMI": Profile(
        all_versions="e61ad5617e7269360524e007e4ab21fcde09fa733a4adecb5502490d85b45d9a",
        layout="KMI",
        changes="a59a9c94d28bc12d1a2e3c29e53fe7535eaddfb9e92875265b6980fbac256076",
    ),
    "VVC": Profile(
        all_versions="a44dbce4c62653597f9db5729e0ebe31412734edc41e1165df1a7fd80ab2a81b",
        layout="VVC",
        changes="cb5e04ac22c6e010dce2fa0d40c09fb9b03092b869d57041e795b043bfd07fa8",
    ),
    "BlueBike": Profile(
        all_versions="22be08dbffd9beb70dbe29b2b0c6beed73e0c05f8b93cdd41f72e3754739e8d2",
        changes="6e4b1bf04d8dcb1a25f13806212853a53a0a5a0c2f1d9f764cbba2d689e6e36f",
        tables=(
            Table(
                name="station",
                kind="json",
                keys=("id",),
                values=("bikes_available",),
            ),
        ),
    ),
    "NMBS": Profile(
        layout="NMBS",
        all_versions="21c8cfc81e2aea65ced49387c16f29d1f8b01135368523576abb71ca939f6b8a",
        changes="76df269bb7ea9adb49438b0dd5f221d61906cf3dd8ae40b24e4d40a5dd902913",
        tables=(
            Table(
                name="trips",
                kind="csv",
                keys=("trip_id",),
                values=(
                    "route_id",
                    "service_id",
                    "trip_headsign",
                    "direction_id",
                    "shape_id",
                ),
            ),
            Table(
                name="routes",
                kind="csv",
                keys=("route_id",),
                values=(
                    "agency_id",
                    "route_short_name",
                    "route_long_name",
                    "route_type",
                ),
            ),
            Table(
                name="calendar",
                kind="csv",
                keys=("service_id",),
                values=(
                    "monday",
                    "tuesday",
                    "wednesday",
                    "thursday",
                    "friday",
                    "saturday",
                    "sunday",
                    "start_date",
                    "end_date",
                ),
            ),
            Table(
                name="stops",
                kind="csv",
                keys=("stop_id",),
                values=(
                    "stop_name",
                    "stop_lat",
                    "stop_lon",
                    "location_type",
                    "parent_station",
                    "platform_code",
                ),
            ),
        ),
    ),
}
