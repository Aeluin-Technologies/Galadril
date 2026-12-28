"""Bounded range acquisition for the large public Zenodo carriers."""

import hashlib
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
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
            with httpx.Client(
                timeout=90, trust_env=False, follow_redirects=False
            ) as client:
                download_span(client, url, scratch, artifact.size, bounds)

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


def delay(attempt: int, header: str | None, now: float) -> float:
    """Never shorten a server-requested delay to fit the retry budget."""
    minimum = 0.0
    if header is not None:
        value = header.strip()
        if value.isascii() and value.isdigit():
            minimum = float(value)
        else:
            stamp = parsedate_to_datetime(value)
            if stamp.tzinfo is None:
                raise ValueError("Unknown retry timezone")
            minimum = stamp.timestamp() - now
        if minimum > 90:
            raise RuntimeError("Server delay exceeds range retry budget")
    return max(float(2 << attempt), minimum)


def download_span(
    client: httpx.Client,
    url: str,
    scratch: Path,
    size: int,
    bounds: tuple[int, int],
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Retry transient responses at most three times, rewriting the complete span."""
    start, end = bounds
    label = f"{start}-{end - 1}"
    headers = {
        "User-Agent": "Galadril-ESKG/1.0 (+https://github.com/Aeluin-Technologies)",
        "Accept-Encoding": "identity",
        "Range": f"bytes={label}",
    }
    for attempt in range(4):
        retry_after = None
        try:
            with client.stream("GET", url, headers=headers) as response:
                if response.status_code in {429, 500, 502, 503, 504}:
                    retry_after = (
                        response.headers["retry-after"]
                        if "retry-after" in response.headers
                        else None
                    )
                elif (
                    response.status_code != 206
                    or response.headers.get("content-range")
                    != f"bytes {label}/{size}"
                    or response.headers.get("content-encoding", "identity")
                    != "identity"
                ):
                    raise RuntimeError(
                        f"Zenodo range rejected ({response.status_code})"
                    )
                else:
                    with scratch.open("r+b") as output:
                        output.seek(start)
                        for chunk in response.iter_raw(chunk_size=256 << 10):
                            if output.tell() + len(chunk) > end:
                                raise ValueError("Excess bytes in range")
                            output.write(chunk)
                        if output.tell() != end:
                            raise ValueError("Incomplete range")
                    return
        except (httpx.TimeoutException, httpx.ReadError):
            pass
        if attempt == 3:
            raise RuntimeError("Exhausted Zenodo range retries")
        sleep(delay(attempt, retry_after, time.time()))
