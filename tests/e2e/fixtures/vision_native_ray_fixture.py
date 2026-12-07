"""Select the production Ray launcher with the bundled SigLIP2 fixture."""

from galadril_scientific_worker.__main__ import main
from vision_native_fixture import run_with_siglip_fixture

if __name__ == "__main__":
    raise SystemExit(run_with_siglip_fixture(main))
