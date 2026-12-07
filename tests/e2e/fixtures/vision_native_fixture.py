"""Install the qualification ontology adapter in an isolated scientific worker."""

import sys
from collections.abc import Callable

from galadril_inference.core.registry import ModelRegistry
from vision_kafka_siglip2 import E2ESigLIP2Model


def run_with_siglip_fixture(main: Callable[[], int]) -> int:
    """Register the bundled model and delegate to the production scientific CLI."""
    if sys.argv[1:] != ["--verify-model-registration"]:
        return main()

    registry = ModelRegistry()
    registry.discover()
    if not sys.flags.isolated or not isinstance(
        registry.get("e2e_siglip2"), E2ESigLIP2Model
    ):
        raise RuntimeError("The isolated scientific launcher lacks its fixture")
    print("isolated scientific worker registered e2e_siglip2")
    return 0
