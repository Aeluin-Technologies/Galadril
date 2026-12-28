"""Pin the official Ubuntu 22.04 Soufflé interpreter in an isolated worker."""

import hashlib
import subprocess
from pathlib import Path

from eskg.download import fetch

SHA256 = "7543cd52d6f3a90e4854a3a43123121ff8863e0810752a3586d22c8fb583a6fb"
URL = "https://github.com/souffle-lang/souffle/releases/download/2.5/x86_64-ubuntu-2204-souffle-2.5-Linux.deb"
SHA512 = (
    "c21e2f8153c140499f5b2aa30a148dddec7be5663e36071466cdc225a6682f9f"
    "e699b939241c7c28258ee96d1e2c2fe5585e9e8e6b74fb20172f06d2b40774da"
)


def verify(artifact: Path) -> None:
    """Check the publisher's sha512sum.txt pin before extraction."""
    with artifact.open("rb") as stream:
        if hashlib.file_digest(stream, "sha512").hexdigest() != SHA512:
            raise ValueError("Unrecognized Soufflé release")


def interpreter(root: Path) -> Path:
    """Extract only in disposable scratch space without running installer scripts."""
    package = root / "souffle.deb"
    digest = fetch(URL, package, max_bytes=8 << 20, sha256=SHA256)
    verify(package)
    print("verified Souffle 2.5 sha256", digest, flush=True)
    subprocess.run(
        ["dpkg-deb", "-x", package, root / "release"], check=True, timeout=30
    )
    binary = root / "release/usr/bin/souffle"
    subprocess.run([binary, "--version"], check=True, timeout=15)
    return binary
