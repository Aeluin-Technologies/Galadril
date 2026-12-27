"""Bounded range acquisition for the large public Zenodo carriers."""

import hashlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from eskg.incrml.catalog import SERIES, Artifact


def intervals(size: int, step: int) -> tuple[tuple[int, int], ...]:
    """Partition one complete release into non-overlapping half-open ranges."""
    return tuple(
        (start, min(start + step, size)) for start in range(0, size, step)
    )


def acquire(path: Path, artifact: Artifact, pin: str | None) -> str:
    """Download only reviewed keys and publish after full digest verification."""
    if (path.name, artifact) not in {
        pair for series in SERIES for pair in series.files()
    }:
        raise ValueError("Unknown carrier")
    url = f"https://zenodo.org/records/10171157/files/{path.name}?download=1"
    with TemporaryDirectory(dir=path.parent) as temp:
        scratch = Path(temp) / "archive.part"
        with scratch.open("xb") as target:
            target.truncate(artifact.size)

        def request(bounds: tuple[int, int]) -> None:
            start, end = bounds
            label = f"{start}-{end - 1}"
            headers = {
                "User-Agent": "Galadril-ESKG/1.0 (+https://github.com/Aeluin-Technologies)",
                "Accept-Encoding": "identity",
                "Range": f"bytes={label}",
            }
            with httpx.stream(
                "GET",
                url,
                headers=headers,
                timeout=90,
                trust_env=False,
                follow_redirects=False,
            ) as response:
                if (
                    response.status_code != 206
                    or response.headers.get("content-range")
                    != f"bytes {label}/{artifact.size}"
                    or response.headers.get("content-encoding", "identity")
                    != "identity"
                ):
                    raise RuntimeError(
                        f"Zenodo range rejected ({response.status_code})"
                    )
                with scratch.open("r+b") as output:
                    output.seek(start)
                    for chunk in response.iter_raw(chunk_size=256 << 10):
                        if output.tell() + len(chunk) > end:
                            raise ValueError("Excess bytes in range")
                        output.write(chunk)
                    if output.tell() != end:
                        raise ValueError("Incomplete range")

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(request, intervals(artifact.size, 128 << 20)))
        checksum = hashlib.sha256()
        legacy = hashlib.md5(usedforsecurity=False)
        with scratch.open("rb") as source:
            while chunk := source.read(1 << 20):
                checksum.update(chunk)
                legacy.update(chunk)
        digest = checksum.hexdigest()
        if legacy.hexdigest() != artifact.md5 or (
            pin is not None and digest != pin
        ):
            raise ValueError("Unexpected carrier checksum")
        scratch.replace(path)
        return digest
