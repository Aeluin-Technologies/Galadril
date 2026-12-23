"""Verify a fresh interpreter gets the model from the packaged startup hook."""

import sys

from galadril_inference.core.registry import ModelRegistry


def main() -> None:
    """Check registration without importing the fixture main or model."""
    registry = ModelRegistry()
    registry.discover()
    if (
        not sys.flags.isolated
        or registry.get("science_machine").meta().version != "1.0.0"
        or registry.get("science_river").meta().version != "1.0.0"
        or registry.get("e2e_siglip2").meta().version != "2.1.0"
    ):
        raise RuntimeError(
            "The isolated scientific interpreter lacks its fixture"
        )
    print("isolated scientific worker registered e2e_siglip2")


if __name__ == "__main__":
    main()
