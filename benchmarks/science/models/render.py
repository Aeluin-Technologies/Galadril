"""Write a single review artifact to stdout without deployment side effects."""

import sys

from science.models import author


def main() -> None:
    """Select a finite protocol and print its GOL or Gateway JSON."""
    match sys.argv[1:]:
        case [dataset, tenant, model, path, kind] if kind in {"gol", "json"}:
            bundle = author(dataset, tenant, model=model, artifact_path=path)
            sys.stdout.write(
                bundle.source if kind == "gol" else bundle.definition
            )
        case _:
            raise SystemExit("usage: render DATASET TENANT MODEL PATH gol|json")


if __name__ == "__main__":
    main()
