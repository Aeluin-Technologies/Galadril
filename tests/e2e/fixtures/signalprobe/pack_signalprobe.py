"""Package the exact Signalprobe ELF bytes into a deterministic OCI layout."""

from __future__ import annotations

import hashlib
import io
import json
import sys
import tarfile
from pathlib import Path
from typing import Final

_MANIFEST_TYPE: Final = "application/vnd.oci.image.manifest.v1+json"
_ARTIFACT_TYPE: Final = "application/vnd.galadril.plugin.executable.v1"
_CONFIG_TYPE: Final = "application/vnd.oci.empty.v1+json"
_LAYER_TYPE: Final = "application/vnd.galadril.plugin.elf.v1"


def json_bytes(value: object) -> bytes:
    """Use one stable JSON encoding for content-addressed OCI blobs."""
    return json.dumps(value, separators=(",", ":"), sort_keys=True).encode(
        "utf-8"
    )


def pack(executable: bytes, layout: Path, expected_digest: Path) -> None:
    """Expose the manifest digest independently of the unprivileged program."""
    if not executable.startswith(b"\x7fELF"):
        raise ValueError("Signalprobe fixture requires Linux ELF bytes")
    blobs: dict[str, bytes] = {}

    def describe(data: bytes, media_type: str) -> dict[str, object]:
        digest = hashlib.sha256(data).hexdigest()
        blobs[f"blobs/sha256/{digest}"] = data
        return {
            "mediaType": media_type,
            "digest": f"sha256:{digest}",
            "size": len(data),
        }

    manifest = json_bytes(
        {
            "schemaVersion": 2,
            "mediaType": _MANIFEST_TYPE,
            "artifactType": _ARTIFACT_TYPE,
            "config": describe(b"{}", _CONFIG_TYPE),
            "layers": [describe(executable, _LAYER_TYPE)],
        }
    )
    manifest_descriptor = describe(manifest, _MANIFEST_TYPE)
    files = blobs | {
        "oci-layout": b'{"imageLayoutVersion":"1.0.0"}',
        "index.json": json_bytes(
            {"schemaVersion": 2, "manifests": [manifest_descriptor]}
        ),
    }
    with tarfile.open(layout, "w", format=tarfile.USTAR_FORMAT) as archive:
        for name, data in sorted(files.items()):
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            entry.mode = 0o444
            archive.addfile(entry, io.BytesIO(data))
    expected_digest.write_text(
        hashlib.sha256(manifest).hexdigest() + "\n", encoding="ascii"
    )


if __name__ == "__main__":
    _, executable_path, layout_path, digest_path = (
        Path(arg) for arg in sys.argv
    )
    pack(executable_path.read_bytes(), layout_path, digest_path)
