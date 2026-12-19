"""Select the production Ray launcher with the bundled SigLIP2 fixture."""

from galadril_scientific_worker.__main__ import run_worker
from vision_native_fixture import run_with_siglip_fixture
from workload_probe import probe

if __name__ == "__main__":
    probe("vision")
    raise SystemExit(run_with_siglip_fixture(run_worker))
