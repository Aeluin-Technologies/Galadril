"""Build a deterministic offline fixture from hash-pinned official TeX files."""

import gzip
import hashlib
import struct
import sys
from pathlib import Path

from pydantic import BaseModel, Field, RootModel


class FixtureFile(BaseModel):
    """Content digest for a file staged by the fixture repository rule."""

    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class FixtureManifest(RootModel[dict[str, FixtureFile]]):
    """Map staged filenames to the content digests used by the packer."""


def offline_bundle(manifest_path: Path, destination: Path) -> None:
    """Build a TTB fixture from verified staged files without network access.

    Raises:
        ValueError: The manifest is invalid or a staged file has the wrong digest.
        OSError: The manifest or a staged file cannot be read, or writing fails.
    """
    manifest = FixtureManifest.model_validate_json(manifest_path.read_bytes())

    payload = bytearray(70)
    entries: list[str] = []
    for name, metadata in sorted(manifest.root.items()):
        data = (manifest_path.parent / "content" / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != metadata.sha256:
            raise ValueError("Fixture digest mismatch")
        if name == "language.dat":
            data = b"english hyphen.tex\n"
        compressed = gzip.compress(data, mtime=0)
        entries.append(
            f"{len(payload)} {len(compressed)} {len(data)} {hashlib.sha256(data).hexdigest()} {name}"
        )
        payload.extend(compressed)
    index = (
        "[DEFAULTSEARCH]\nmain\n[SEARCH:main]\n/\n[FILELIST]\n"
        + "\n".join(entries)
        + "\n"
    ).encode()
    compressed = gzip.compress(index, mtime=0)
    header = struct.pack(
        "<14sIQII32sI",
        b"tectonicbundle",
        1,
        len(payload),
        len(compressed),
        len(index),
        hashlib.sha256(index).digest(),
        0,
    )
    payload[:70] = header
    payload.extend(compressed)
    destination.write_bytes(payload)


if __name__ == "__main__":
    _, manifest, output = sys.argv
    offline_bundle(Path(manifest), Path(output))
