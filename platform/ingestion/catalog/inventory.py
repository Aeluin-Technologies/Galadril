"""Generate fixed, non-executable Java names for the private image check."""

import sys
from pathlib import Path

from pydantic import BaseModel

from projection import Entry


class Catalog(BaseModel, strict=True, extra="forbid"):
    """Read only the reviewed version, schemes and definitions."""

    version: str
    components: list[Entry]
    kamelets: list[Entry]


def names(entries: list[Entry]) -> list[str]:
    """Fail closed on an empty, duplicate or unbounded name set."""
    values = [item.id for item in entries]
    if not 1 <= len(values) <= 512 or values != sorted(set(values)):
        raise ValueError("Invalid catalog inventory")
    return values


def render(catalog: Catalog) -> str:
    """Emit only Entry-validated ASCII identifiers, never route content."""
    components = " ".join(names(catalog.components))
    kamelets = " ".join(names(catalog.kamelets))
    return f"""package galadril.acquisition;

final class CatalogNames {{
    static final String SCHEMES = "{components}";
    static final String SOURCES = "{kamelets}";

    private CatalogNames() {{}}
}}
"""


if __name__ == "__main__":
    source, output = map(Path, sys.argv[1:])
    document = Catalog.model_validate_json(source.read_bytes())
    output.write_text(render(document), encoding="ascii")
