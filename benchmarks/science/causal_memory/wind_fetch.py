"""Fetch only the pinned CC BY 4.0 release in a separate public action."""

from hashlib import sha256
from sys import stdout

import httpx

_SOURCE = "https://causalchamber.s3.eu-central-1.amazonaws.com/downloadables/wt_validate_v1.zip"
_DIGEST = "7dcb885b1bf69ae0a15a3652fec9707234d5b06a57a37d924a3c9839bb745c72"


def fetch() -> bytes:
    """Accept one bounded, unencoded response without proxies or redirects."""
    data = bytearray()
    with httpx.stream(
        "GET",
        _SOURCE,
        trust_env=False,
        follow_redirects=False,
        headers={"Accept-Encoding": "identity"},
        timeout=30,
    ) as response:
        if response.status_code != 200:
            raise ValueError("Wind release unavailable")
        for chunk in response.iter_raw():
            if len(data) + len(chunk) > 890_221:
                raise ValueError("Oversized release")
            data.extend(chunk)
    if sha256(data).hexdigest() != _DIGEST:
        raise ValueError("Unexpected release")
    return bytes(data)


if __name__ == "__main__":
    _ = stdout.buffer.write(fetch())
