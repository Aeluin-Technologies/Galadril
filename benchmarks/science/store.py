"""Private content-addressed store for reviewed public benchmark releases."""

import hashlib
import os
import stat
from collections.abc import Iterator
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Self
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from science.contracts import Artifact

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
            headers={"Accept-Encoding": "identity"},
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


def verify(artifact: Artifact, path: Path) -> None:
    """Verify a local regular file before handing it to a dataset reader."""
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("Invalid cached object")
    with os.fdopen(
        os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
    ) as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_size != artifact.size
            or hashlib.file_digest(stream, "sha256").hexdigest()
            != artifact.sha256
        ):
            raise ValueError("Cached object differs from the release pin")


def materialize(artifact: Artifact, cache: Path) -> Path:
    """Publish only complete, verified objects under the caller's private root."""
    _check_url(artifact.url)
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = cache / artifact.sha256
    if not target.exists() and not target.is_symlink():
        with NamedTemporaryFile(dir=cache) as output:
            total = 0
            for block in download(artifact.url):
                total += len(block)
                if total > artifact.size:
                    raise ValueError("Oversized download")
                output.write(block)
            output.flush()
            os.fsync(output.fileno())
            verify(artifact, Path(output.name))
            try:
                os.link(output.name, target)
            except FileExistsError:
                pass
    verify(artifact, target)
    return target
