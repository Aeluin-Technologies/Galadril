"""Compile only the trial's public GOL projection in a network-disabled VM."""

import os
from pathlib import Path

from tests.e2e.law_document.pdf_test import compile_pleading
from tests.e2e.law_document.render_exchange import Receipt, public_fields


def main() -> None:
    """Return a receipt for the job runner after checking all rendered pages."""
    data = Path(__file__).absolute().with_name("render-input.json").read_bytes()
    out = Path(os.environ["TEST_UNDECLARED_OUTPUTS_DIR"])
    compile_pleading(public_fields(data), out)
    receipt = Receipt.measure(data, (out / "requete.pdf").read_bytes())
    (out / "render.json").write_text(receipt.model_dump_json())


if __name__ == "__main__":
    main()
