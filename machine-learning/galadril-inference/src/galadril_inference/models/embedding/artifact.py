"""Identify the bytes in an immutable Hugging Face model snapshot."""

import hashlib
import json
import stat
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class _Asset:
    name: str
    device: int
    inode: int
    size: int
    modified: int
    changed: int


def _assets(root: Path) -> tuple[_Asset, ...]:
    assets: list[_Asset] = []
    for path in root.rglob("*"):
        info = path.stat()
        if stat.S_ISDIR(info.st_mode) and not path.is_symlink():
            continue
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_size <= 0
            or len(assets) >= 256
        ):
            raise ValueError("Invalid embedding snapshot asset")
        assets.append(
            _Asset(
                path.relative_to(root).as_posix(),
                info.st_dev,
                info.st_ino,
                info.st_size,
                info.st_mtime_ns,
                info.st_ctime_ns,
            )
        )
    return tuple(sorted(assets, key=lambda item: item.name))


@dataclass(frozen=True, slots=True)
class ModelArtifact:
    """Bind the checksum to the files seen on both sides of native loading."""

    directory: Path
    assets: tuple[_Asset, ...]
    sha256: str

    @classmethod
    def measure(cls, directory: Path) -> "ModelArtifact":
        """Stream sorted assets once per load, including the tokenizer and processor."""
        assets = _assets(directory)
        names = {asset.name for asset in assets}
        if (
            not {"config.json", "tokenizer.json", "tokenizer_config.json"}
            <= names
            or not names.intersection(
                {"preprocessor_config.json", "processor_config.json"}
            )
            or not any(name.endswith(".safetensors") for name in names)
        ):
            raise ValueError("Embedding snapshot is incomplete")
        manifest: dict[str, str] = {}
        for asset in assets:
            with (directory / asset.name).open("rb") as stream:
                manifest[asset.name] = hashlib.file_digest(
                    stream, "sha256"
                ).hexdigest()
        payload = json.dumps(
            manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
        measured = cls(directory, assets, hashlib.sha256(payload).hexdigest())
        measured.verify()
        return measured

    def verify(self) -> None:
        """Reject a changed snapshot, including replaced memory-mapped weights."""
        if _assets(self.directory) != self.assets:
            raise ValueError("Embedding snapshot changed")
