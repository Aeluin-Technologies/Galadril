"""One private operation per process, with immutable JSON on standard input."""

import json
import sys
from pathlib import Path

from science.river_eval import Batch, Series, preprocess, score, var


def main() -> None:
    """Reject oversized requests and keep the labels out of the model mode."""
    _, operation, checkout = sys.argv
    root = Path(checkout)
    limit = 128 * 1024 * 1024
    raw = sys.stdin.buffer.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Request exceeds 128 MiB")
    if operation == "score":
        print(
            json.dumps(
                score(root, Batch.model_validate_json(raw)), allow_nan=False
            )
        )
    elif operation == "var":
        print(
            json.dumps(
                {"predictions": var(root, Series.model_validate_json(raw))},
                allow_nan=False,
            )
        )
    elif operation == "preprocess":
        print(
            preprocess(root, Series.model_validate_json(raw)).model_dump_json()
        )
    else:
        raise ValueError("Expected preprocess, var or score")


if __name__ == "__main__":
    main()
