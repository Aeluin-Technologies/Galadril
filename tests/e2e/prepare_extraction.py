"""Prepare immutable Scribe parser results on a trusted host without ranking evidence."""

import argparse
import asyncio
import json
import tempfile
from pathlib import Path
from time import perf_counter

from benchmark_mail import collect_accounts
from business_documents import DocumentIndex, ExtractionCache
from valdorne_inputs import Scenario, verify_public_mail


async def prepare(root: Path, destination: Path) -> None:
    """Resolve the live account first and verify cold and cached materializations."""
    scenario = Scenario.load(root)
    with tempfile.TemporaryDirectory() as work:
        accounts = await collect_accounts(
            Path(work), scenario.primary, scenario.negative
        )
        await asyncio.to_thread(verify_public_mail, scenario, accounts)
        rows = await asyncio.to_thread(accounts.primary.messages)
        started = perf_counter()
        original = await DocumentIndex.build(rows, scenario.documents)
        digest = await asyncio.to_thread(original.save, destination)
        prepared = perf_counter()
        cache = await asyncio.to_thread(
            ExtractionCache.load, destination, digest
        )
        reused = await DocumentIndex.build(
            rows, scenario.documents, cache=cache
        )
        if (reused.units, reused.library, reused.parts) != (
            original.units,
            original.library,
            original.parts,
        ):
            raise ValueError("Inconsistent cached extraction")
        print(
            json.dumps(
                {
                    "sha256": digest,
                    "profile": cache.profile,
                    "files": reused.reused_files,
                    "ocr_pages": original.ocr_pages,
                    "ocr_empty": original.ocr_empty,
                    "replayed_ocr_pages": reused.ocr_pages,
                    "prepare_ms": round(1000 * (prepared - started)),
                    "verify_ms": round(1000 * (perf_counter() - prepared)),
                }
            )
        )


def main() -> None:
    """No correction directory, candidate set or prior model output is accepted."""

    class Options(argparse.Namespace):
        corpus: Path
        destination: Path

    parser = argparse.ArgumentParser()
    parser.add_argument("corpus", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args(namespace=Options())
    asyncio.run(prepare(args.corpus, args.destination))


if __name__ == "__main__":
    main()
