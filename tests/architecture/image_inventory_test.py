"""Verify every content-addressed OCI layer, including files hidden by whiteouts."""

import hashlib
import sys
import tarfile
from pathlib import Path, PurePosixPath

from pydantic import BaseModel, Field


class Descriptor(BaseModel):
    """The digest is the only permitted locator inside the OCI layout."""

    digest: str = Field(pattern=r"^sha256:[a-f0-9]{64}$")
    size: int = Field(ge=0)

    def verify(self, layout: Path) -> Path:
        blob = layout / "blobs" / "sha256" / self.digest.removeprefix("sha256:")
        assert blob.stat().st_size == self.size
        with blob.open("rb") as stream:
            assert (
                "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()
                == self.digest
            )
        return blob


class Index(BaseModel):
    manifests: tuple[Descriptor]


class Manifest(BaseModel):
    config: Descriptor
    layers: tuple[Descriptor, ...] = Field(min_length=1)


def inspect_image(layout: Path, expected: str) -> None:
    """Check core absence and positive controls on the independently built plugins."""
    (entry,) = Index.model_validate_json(
        (layout / "index.json").read_bytes()
    ).manifests
    manifest = Manifest.model_validate_json(entry.verify(layout).read_bytes())
    manifest.config.verify(layout)
    found: set[str] = set()
    studio = expected == "studio"
    chunks = 0
    for layer in manifest.layers:
        with tarfile.open(layer.verify(layout), mode="r|*") as archive:
            for member in archive:
                path = PurePosixPath(member.name)
                if (
                    studio
                    and member.isfile()
                    and path.suffix in {".js", ".mjs", ".cjs"}
                    and ".output" in path.parts
                ):
                    stream = archive.extractfile(member)
                    assert stream is not None
                    with stream:
                        chunk = stream.read()
                        for marker in (
                            b"imap_host",
                            b"utils.input.email",
                            b"utils.skill.email",
                            b"law.mcp.research",
                            b"settings_update_servers",
                            b"settings_account_grants",
                            b"settings_reveal_login",
                            b"oauth_start",
                            b"oauth_finish",
                            b"validate_servers",
                        ):
                            assert marker not in chunk, (path, marker)
                    if "_nuxt" in path.parts:
                        chunks += 1
                if "galadril_plugins" in path.parts:
                    suffix = path.parts[
                        path.parts.index("galadril_plugins") + 1 :
                    ]
                    if not suffix:
                        continue
                    assert expected != "core" and suffix[0] == expected, path
                    if member.isfile():
                        found.add("/".join(suffix[1:]))
                elif expected in {"core", "studio"}:
                    assert path.name not in {
                        "email.avsc",
                        "recoursadmin.cls",
                        "piste_api.py",
                        "librejustice.py",
                        "mail.gol",
                        "delivery.gol",
                    }, path
    if studio:
        assert chunks > 0
    elif expected != "core":
        assert "plugin.json" in found, found
        assert (
            "mcp_provider.py" if expected == "law" else "service.py"
        ) in found, found


if __name__ == "__main__":
    inspect_image(Path("tests/architecture/image-under-test"), sys.argv[1])
