"""Diagnostic-only HTTPS range request. No source body or output is persisted."""

import hashlib
import json
import sys

import httpx

from eskg.incrml.catalog import SERIES
from eskg.incrml.prefix import LIMIT, layout, preview


def discover() -> None:
    """Require a matching publisher range and never feed it into a replay."""
    audit = len(sys.argv) > 1
    prefix = sys.argv[1] if audit else "KMI"
    name, file = next(item for item in SERIES if item.prefix == prefix).files()[
        0 if audit else 1
    ]
    limit = 1 << 20 if audit else LIMIT
    url = f"https://zenodo.org/records/10171157/files/{name}?download=1"
    headers = {
        "Accept-Encoding": "identity",
        "User-Agent": "Galadril-ESKG/1.0 (+https://github.com/Aeluin-Technologies)",
        "Range": f"bytes=0-{limit - 1}",
    }
    with httpx.stream(
        "GET",
        url,
        headers=headers,
        trust_env=False,
        timeout=90,
        follow_redirects=False,
    ) as response:
        if (
            response.status_code != 206
            or response.headers.get("content-range")
            != f"bytes 0-{limit - 1}/{file.size}"
            or response.headers.get("content-encoding", "identity")
            != "identity"
        ):
            raise RuntimeError(
                f"No valid Zenodo range (HTTP {response.status_code})"
            )
        body = bytearray()
        for chunk in response.iter_raw(chunk_size=65536):
            if len(body) + len(chunk) > limit:
                raise ValueError("Oversized prefix")
            body.extend(chunk)
    if len(body) != limit:
        raise ValueError("Truncated prefix")
    print(
        json.dumps(
            {
                "discovery_only": True,
                "range_sha256": hashlib.sha256(body).hexdigest(),
                "schema": layout(bytes(body))
                if audit
                else preview(bytes(body)),
            }
        )
    )


if __name__ == "__main__":
    discover()
