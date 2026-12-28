"""Report schema names and framing only. Do not retain or print data values."""

import json
import re
import tarfile
from pathlib import Path, PurePosixPath

from pydantic import JsonValue, TypeAdapter, ValidationError

from eskg.incrml.inventory import regular_files

_JSON = TypeAdapter(JsonValue)


def _columns(pattern: bytes, body: bytes) -> list[bytes]:
    return [
        body[match.start(1) : match.end(1)]
        for match in re.finditer(pattern, body)
    ]


def structure(body: bytes) -> list[str]:
    """Collect bounded JSON column paths or XML element names."""
    fields: list[str] = []

    def walk(node: JsonValue, prefix: str, depth: int) -> None:
        if depth > 7 or len(fields) >= 96:
            return
        if isinstance(node, dict):
            for key, child in node.items():
                if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,47}", key):
                    walk(child, f"{prefix}.{key}" if prefix else key, depth + 1)
        elif isinstance(node, list) and node:
            walk(node[0], prefix + "[]", depth + 1)
        else:
            fields.append(prefix)

    try:
        walk(_JSON.validate_json(body, strict=True), "", 0)
    except ValidationError:
        if body.lstrip().startswith((b"{", b"[")):
            keys = _columns(
                rb'"([A-Za-z_][A-Za-z0-9_-]{0,48})"\s*:', body[:65536]
            )
            return [
                "json:" + key.decode("ascii") for key in sorted(set(keys))[:96]
            ]
        header = body[:1024].partition(b"\n")[0].strip()
        if re.fullmatch(
            rb'["a-zA-Z_]["a-zA-Z0-9_]*(?:[,;\t]["a-zA-Z_]["a-zA-Z0-9_]*)+',
            header,
        ):
            return ["csv:" + header.decode("ascii")]
        if b"<rss_bord" in body:
            attributes = {
                f"{body[match.start(1) : match.end(1)].decode('ascii')}@{key.decode('ascii')}"
                for match in re.finditer(
                    rb"<([A-Za-z_][A-Za-z0-9_-]{0,40})\s+([^>]{1,2048})>",
                    body[:131072],
                )
                for key in _columns(
                    rb"([A-Za-z_][A-Za-z0-9_-]{0,40})\s*=",
                    body[match.start(2) : match.end(2)],
                )
            }
            flags = _columns(
                rb"<inDienst[^>]*>\s*([^<> ]+)\s*</inDienst>", body
            )
            scheme = "other"
            for key, allowed in (
                ("digits", {b"0", b"1"}),
                ("boolean", {b"true", b"false"}),
                ("dutch", {b"ja", b"nee"}),
            ):
                if flags and all(value.lower() in allowed for value in flags):
                    scheme = key
                    break
            return [
                *sorted(attributes)[:96],
                "service-" + scheme,
                f"boards={body.count(b'<rss_bord')}",
                f"flags={len(flags)}",
            ]
        tags = _columns(
            rb"<([A-Za-z_][a-zA-Z0-9_.:-]{0,63})[ />]", body[:131072]
        )
        return sorted({tag.decode("ascii") for tag in tags})[:96] or ["unknown"]
    return fields


def probe(path: Path) -> None:
    """Inspect one member per layout, then stop after a bounded sample."""
    seen: set[str] = set()
    with tarfile.open(path, "r|xz", bufsize=1 << 20) as archive:
        for index, member in enumerate(regular_files(archive)):
            if index >= 512 or len(seen) >= 12:
                break
            name = PurePosixPath(member.name)
            if "results" in name.parts or name.suffix == ".ttl":
                continue
            layout = re.sub(r"[0-9]+", "#", str(name))
            if layout in seen:
                continue
            seen.add(layout)
            reader = archive.extractfile(member)
            if reader is None:
                raise ValueError("Missing data member")
            with reader:
                body = reader.read(
                    16 << 20 if name.name == "metadata.json" else 1 << 20
                )
            print(
                json.dumps(
                    {
                        "layout": layout,
                        "size": member.size,
                        "schema": structure(body),
                    }
                ),
                flush=True,
            )
