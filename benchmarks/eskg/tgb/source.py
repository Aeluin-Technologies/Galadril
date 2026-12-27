"""Allowlisted TGB 2.0 archives, used exclusively as inert data."""

import re
import stat
from dataclasses import dataclass
from enum import StrEnum
from pathlib import PurePosixPath
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

REGISTRY = "c41fde52ff814eb9f1b462759f67af729d27bdf7"
ROOT = (
    "https://object-arbutus.alliancecan.ca/swift/v1/"
    "14c95234f6cd4a21a47deafe20cce2a7/tgb/"
)
MAX_ARCHIVE = 10 << 30


class Dataset(StrEnum):
    """Registry file version one, two approved cohorts only."""

    POLECAT = "tkgl-polecat"
    GITHUB = "thgl-github"

    @property
    def url(self) -> str:
        """Return the exact URL from the locked dataset registry."""
        return f"{ROOT}{self.value}.zip"


@dataclass(frozen=True)
class Members:
    """Archive paths, without extracting anything from the ZIP."""

    edges: str
    types: str | None


def inspect_archive(source: ZipFile, dataset: Dataset) -> Members:
    """Check all CRCs and sizes, including inert files outside the projection.

    Raises:
        ValueError: Unexpected layout, unsafe name or oversized payload.
        zipfile.BadZipFile: Corrupt compressed member.
    """
    entries = source.infolist()
    if (
        not 1 <= len(entries) <= 128
        or sum(m.file_size for m in entries) > 40 << 30
    ):
        raise ValueError("TGB archive budget")
    paths: dict[str, str] = {}
    for entry in entries:
        name = entry.filename
        path = PurePosixPath(name)
        if (
            not name
            or name != entry.orig_filename
            or len(name) > 256
            or path.is_absolute()
            or ".." in path.parts
            or "\\" in name
            or stat.S_ISLNK(entry.external_attr >> 16)
            or entry.flag_bits & 1
            or entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
        ):
            raise ValueError("Unexpected TGB member")
        if entry.is_dir():
            continue
        if path.name in paths:
            raise ValueError("Ambiguous TGB member")
        paths[path.name] = name
        with source.open(entry) as stream:
            total = 0
            while chunk := stream.read(1024 * 1024):
                total += len(chunk)
            if total != entry.file_size:
                raise ValueError("Truncated TGB member")
    try:
        edges = paths[f"{dataset}_edgelist.csv"]
        types = (
            paths[f"{dataset}_nodetype.csv"]
            if dataset == Dataset.GITHUB
            else None
        )
    except KeyError:
        raise ValueError("Missing TGB member") from None
    return Members(edges, types)


def header(source: ZipFile, name: str) -> str:
    """Read a bounded identifier-only CSV column list for inventory."""
    with source.open(name) as stream:
        raw = stream.readline(257)
    if len(raw) > 256 or not re.fullmatch(rb"[A-Za-z_][A-Za-z_, -]*\r?\n", raw):
        raise ValueError("Unexpected TGB header")
    return raw.decode("ascii").strip()
