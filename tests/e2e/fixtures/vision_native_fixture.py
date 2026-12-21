"""Install the qualification ontology adapter in an isolated scientific worker."""

import subprocess
import sys
from collections.abc import Callable, Sequence

from e2e_inference_model import E2EDeterministicModel as E2EDeterministicModel
from vision_kafka_siglip2 import E2ESigLIP2Model as E2ESigLIP2Model


def run_with_siglip_fixture(
    launch: Callable[[Sequence[str] | None, frozenset[str]], int],
) -> int:
    """Register the bundled model and delegate to the production scientific CLI."""
    if sys.argv[1:] != ["--verify-model-registration"]:
        # These registrations exist only in the isolated E2E binaries.
        # The launcher discards them whenever any broker setting is present.
        return launch(
            None,
            frozenset(
                {
                    "e2e_deterministic",
                    "e2e_siglip2",
                    "science_machine",
                    "science_river",
                    "galadril_inference.models.temporal.partition.PartitionTimesFM",
                }
            ),
        )

    if not sys.flags.isolated:
        raise RuntimeError("The scientific launcher must keep Python isolated")
    # Ray actors start in a fresh interpreter that never imports this main.
    return subprocess.run(
        [sys.executable, "-I", "-m", "vision_native_fixture_probe"],
        check=True,
        timeout=30,
    ).returncode
