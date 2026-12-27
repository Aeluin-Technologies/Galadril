"""Bounded acquisition of public inputs on isolated benchmark workers."""

import hashlib
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx

_HOSTS = frozenset(
    {
        "codeload.github.com",
        "datasets.ldbcouncil.org",
        "fastdl.mongodb.org",
        "files.pythonhosted.org",
        "github.com",
        "object-arbutus.alliancecan.ca",
        "raw.githubusercontent.com",
        "release-assets.githubusercontent.com",
        "repo.maven.apache.org",
        "zenodo.org",
    }
)


def publisher_client() -> httpx.Client:
    """Create a bounded client that identifies the study to its publishers."""
    return httpx.Client(
        trust_env=False,
        timeout=httpx.Timeout(90, connect=15),
        headers={
            "Accept-Encoding": "identity",
            "User-Agent": "Galadril-ESKG/1.0 (+https://github.com/Aeluin-Technologies)",
        },
    )


def fetch(
    url: str,
    dest: Path,
    *,
    max_bytes: int,
    sha256: str | None = None,
    size: int | None = None,
    md5: str | None = None,
) -> str:
    """Atomically publish a complete bounded object and return its SHA-256.

    Use an unpinned first capture for inventory only. MD5 is the supplementary
    legacy Zenodo transport checksum. Never execute a tool without a SHA-256 pin.

    Raises:
        ValueError: Invalid public origin, redirect, length or checksum.
        OSError: Destination storage failed.
        RuntimeError: Publisher unavailable.
    """
    if max_bytes <= 0 or (size is not None and not 0 < size <= max_bytes):
        raise ValueError("Invalid acquisition limit")
    address = httpx.URL(url)
    try:
        with publisher_client() as client:
            for _ in range(4):
                if (
                    address.scheme != "https"
                    or address.host not in _HOSTS
                    or address.userinfo
                    or address.port is not None
                ):
                    raise ValueError("Unexpected public fixture origin")
                with client.stream("GET", address) as response:
                    if response.has_redirect_location:
                        address = address.join(response.headers["location"])
                        continue
                    if response.status_code != 200:
                        raise RuntimeError(
                            f"Public fixture HTTP status {response.status_code}"
                        )
                    if (
                        response.headers.get("content-encoding", "identity")
                        != "identity"
                    ):
                        raise ValueError("Unexpected fixture encoding")
                    return _receive(
                        response, dest, max_bytes, size, sha256, md5
                    )
    except httpx.HTTPError as error:
        raise RuntimeError(
            f"Fixture transport failed ({type(error).__name__})"
        ) from None
    raise ValueError("Public redirect limit exceeded")


def _receive(
    response: httpx.Response,
    dest: Path,
    limit: int,
    size: int | None,
    sha256: str | None,
    md5: str | None,
) -> str:
    digest = hashlib.sha256()
    legacy = hashlib.md5(usedforsecurity=False) if md5 is not None else None
    received = 0
    with NamedTemporaryFile(dir=dest.parent, delete_on_close=False) as file:
        for chunk in response.iter_bytes(chunk_size=256 * 1024):
            received += len(chunk)
            if received > limit or (size is not None and received > size):
                raise ValueError("Fixture exceeds capture limit")
            file.write(chunk)
            digest.update(chunk)
            if legacy is not None:
                legacy.update(chunk)
        if not received or (size is not None and received != size):
            raise ValueError("Incomplete fixture")
        if sha256 is not None and digest.hexdigest() != sha256:
            raise ValueError("Fixture SHA-256 mismatch")
        if legacy is not None and legacy.hexdigest() != md5:
            raise ValueError("Archive transport checksum mismatch")
        file.close()
        Path(file.name).replace(dest)
    return digest.hexdigest()
