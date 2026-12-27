"""Check ALL source identities against the verified CHANGE manifest."""

import hashlib
import json
import lzma
import re
import tarfile
from collections import Counter
from pathlib import Path, PurePosixPath

from eskg.incrml.inventory import regular_files
from eskg.incrml.release import timeline, verify_manifest

EXPECTED = {
    "KMI": (
        "observations",
        "cea0c508f01f88ca33a81447fdebd75c5062f8afe33b823a7c176f45638fd896",
    ),
    "VVC": (
        "boards",
        "fe6e0432cfb48b9e6ded953d7ca19afb8930ec17830f62f3be6ff31b95ed532d",
    ),
}


def verify(path: Path, count: int, table: str, expected: str) -> None:
    """Never infer source identity from the archive name or generated results."""
    root = PurePosixPath(path.name.removesuffix(".tar.xz"))
    shapes: Counter[str] = Counter()
    stamps: dict[str, str] = {}
    mappings: set[str] = set()
    metadata: bytes | None = None
    with (
        lzma.LZMAFile(path, "rb") as decoded,
        tarfile.open(fileobj=decoded, mode="r|", bufsize=65536) as archive,
    ):
        for member in regular_files(archive):
            name = PurePosixPath(member.name)
            shape = re.sub(r"\d+", "#", str(name))
            if len(shapes) < 40 or shape in shapes:
                if re.fullmatch(r"[a-zA-Z#_./:+ -]{1,200}", shape):
                    shapes[shape] += 1
            if name == root / "metadata.json":
                if member.size > 32 << 20:
                    raise ValueError("Oversized metadata")
                reader = archive.extractfile(member)
                if reader is None:
                    raise ValueError("Missing metadata")
                with reader:
                    metadata = reader.read()
                continue
            if not name.is_relative_to(root) or name.is_relative_to(
                root / "results"
            ):
                continue
            if re.fullmatch(r"mapping_[0-9T:-]{19}\.rml\.ttl", name.name):
                stamp = name.name.removeprefix("mapping_").removesuffix(
                    ".rml.ttl"
                )
                if not member.size or stamp in mappings:
                    raise ValueError("Repeated or empty mapping")
                mappings.add(stamp)
            elif re.fullmatch(r"[0-9T:-]{19}", name.name):
                if name.name in stamps or member.size > 256 << 20:
                    raise ValueError("Repeated or oversized source")
                body = archive.extractfile(member)
                if body is None:
                    raise ValueError("Missing source")
                digest = hashlib.sha256()
                with body:
                    while chunk := body.read(1 << 20):
                        digest.update(chunk)
                stamps[name.name] = digest.hexdigest()
    print(
        json.dumps(
            {
                "layouts": dict(shapes),
                "sources": len(stamps),
                "mappings": len(mappings),
                "metadata": metadata is not None,
            }
        ),
        flush=True,
    )
    labels = timeline(set(stamps), mappings, count)
    if metadata is None:
        raise ValueError("Missing schedule")
    verify_manifest(metadata, labels)
    manifest = [(label, table, stamps[label]) for label in labels]
    actual = hashlib.sha256(
        json.dumps(manifest, separators=(",", ":")).encode("ascii")
    ).hexdigest()
    if actual != expected:
        raise ValueError("ALL and CHANGE source commitments differ")
    print(
        json.dumps({"verified_change_manifest": actual, "sources": count}),
        flush=True,
    )
