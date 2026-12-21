"""Blind stdin-only worker for a single frozen method role."""

import json
import sys
from contextlib import redirect_stdout
from hashlib import sha256

from science.engine.runner import predict


def main() -> None:
    """Bind the untrusted prediction to the exact request and preserve refusals."""
    source = sys.stdin.buffer
    for _ in range(128):
        line = source.readline((16 << 20) + 2)
        if not line:
            return
        if len(line) > (16 << 20) + 1 or not line.endswith(b"\n"):
            raise ValueError("Oversized or incomplete job")
        raw = line[:-1]
        try:
            with redirect_stdout(sys.stderr):
                result = predict(raw)
        except (ValueError, ArithmeticError) as error:
            reason = {
                "Unidentified linear baseline": "rank_deficient",
                "Unidentified residual scale": "residual_scale",
                "Unmatched channels or cadence": "unmatched_cadence",
            }.get(str(error), "invalid_case")
            result = json.dumps(
                {"error": reason}, separators=(",", ":")
            ).encode()
        digest = sha256(raw).hexdigest().encode()
        sys.stdout.buffer.write(
            b'{"sha256":"' + digest + b'","prediction":' + result + b"}\n"
        )
        sys.stdout.buffer.flush()
    if source.read(1):
        raise ValueError("Too many trials")


if __name__ == "__main__":
    main()
