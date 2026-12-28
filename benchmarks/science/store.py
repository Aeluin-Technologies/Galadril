"""Private content-addressed store for reviewed public benchmark releases."""

import hashlib
import os
import secrets
from collections.abc import Iterator
from io import BufferedRandom, BufferedReader
from pathlib import Path
from typing import Self
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from science.contracts import Artifact
from science.files import directory, regular_reader

_HOSTS = frozenset(
    {
        "github.com",
        "api.github.com",
        "release-assets.githubusercontent.com",
        "objects.githubusercontent.com",
        "raw.githubusercontent.com",
        "codeload.github.com",
        "zenodo.org",
    }
)


class Dataset(BaseModel):
    """Versioned release manifest without executable configuration."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    dataset: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,62}$")
    version: str = Field(min_length=1, max_length=128)
    source: str = Field(pattern=r"^https://")
    license: str = Field(min_length=1)
    artifacts: tuple[Artifact, ...] = Field(min_length=1, max_length=256)

    @model_validator(mode="after")
    def unique_keys(self) -> Self:
        """Aliases must have a single meaning within one release."""
        if len({a.key for a in self.artifacts}) != len(self.artifacts):
            raise ValueError("Ambiguous artifact key")
        return self


def _check_url(url: str) -> None:
    origin = urlsplit(url)
    if origin.scheme != "https" or origin.netloc not in _HOSTS:
        raise ValueError("Unreviewed release origin")


def download(url: str) -> Iterator[bytes]:
    """Stream without cookies, proxies, or redirects to unreviewed origins."""
    for _ in range(6):
        _check_url(url)
        with httpx.stream(
            "GET",
            url,
            headers={
                "Accept-Encoding": "identity",
                "User-Agent": (
                    "Galadril-Science/1.0 (+https://github.com/Aeluin-Technologies)"
                ),
            },
            trust_env=False,
            timeout=30,
        ) as response:
            if response.is_redirect:
                url = str(response.url.join(response.headers["location"]))
                continue
            if response.status_code != 200:
                raise ValueError(
                    f"Dataset download returned {response.status_code}"
                )
            yield from response.iter_raw(chunk_size=262144)
            return
    raise ValueError("Excessive dataset redirects")


def _check_contents(
    artifact: Artifact, stream: BufferedReader | BufferedRandom
) -> None:
    if (
        os.fstat(stream.fileno()).st_size != artifact.size
        or hashlib.file_digest(stream, "sha256").hexdigest() != artifact.sha256
    ):
        raise ValueError("Cached object differs from the release pin")


def verify(artifact: Artifact, path: Path) -> None:
    """Verify a local regular file before handing it to a dataset reader."""
    with regular_reader(path) as stream:
        _check_contents(artifact, stream)


def _publish(artifact: Artifact, parent: int) -> None:
    """Stage and link within one held directory, even across renames."""
    name = secrets.token_hex(16)
    flags = os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW
    descriptor = os.open(name, flags, 0o600, dir_fd=parent)
    try:
        with os.fdopen(descriptor, "w+b") as output:
            total = 0
            for block in download(artifact.url):
                total += len(block)
                if total > artifact.size:
                    raise ValueError("Oversized download")
                output.write(block)
            output.flush()
            os.fsync(output.fileno())
            output.seek(0)
            _check_contents(artifact, output)
            try:
                os.link(
                    name,
                    artifact.sha256,
                    src_dir_fd=parent,
                    dst_dir_fd=parent,
                    follow_symlinks=False,
                )
            except FileExistsError:
                pass
    finally:
        os.unlink(name, dir_fd=parent)


def materialize(artifact: Artifact, cache: Path) -> Path:
    """Publish only complete, verified objects under the caller's private root."""
    _check_url(artifact.url)
    target = cache / artifact.sha256
    with directory(cache, create=True) as parent:
        info = os.fstat(parent)
        if info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise ValueError("Expected a private cache directory")
        try:
            os.stat(artifact.sha256, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            _publish(artifact, parent)
    verify(artifact, target)
    return target
