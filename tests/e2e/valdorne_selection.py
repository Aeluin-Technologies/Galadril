"""Replay only Valdorne mail admission. This produces no live journey or grade."""

import asyncio
import json
import os
import tempfile
from pathlib import Path

from benchmark_mail import collect_accounts
from business_documents import DocumentIndex, ExtractionCache
from business_retrieval import MailIndex
from evidence_budget import EvidenceBudget
from valdorne_inputs import MANIFEST_SHA256, Scenario, verify_public_mail


async def replay() -> None:
    """Freeze the same ranked identifiers as Library ingestion before any evaluation."""
    inputs = Scenario.load(Path(os.environ["GALADRIL_PUBLIC_CORPUS"]))
    cache = ExtractionCache.load(
        Path(os.environ["GALADRIL_EXTRACTION_FILE"]),
        os.environ["GALADRIL_EXTRACTION_SHA256"],
    )
    with tempfile.TemporaryDirectory() as work:
        accounts = await collect_accounts(
            Path(work), inputs.primary, inputs.negative
        )
        await asyncio.to_thread(verify_public_mail, inputs, accounts)
        rows = await asyncio.to_thread(accounts.primary.messages)
        documents = await DocumentIndex.build(
            rows, inputs.documents, cache=cache
        )
        budget = EvidenceBudget()
        ranking = MailIndex.create(rows, documents).search(
            inputs.mission, budget, attachments=True, threads=True, limit=50
        )
        if not ranking or len(ranking) != budget.consulted:
            raise ValueError("Invalid evidence count")
        output = (
            Path(os.environ["TEST_UNDECLARED_OUTPUTS_DIR"]) / "selection.json"
        )
        with output.open("x") as stream:
            output.chmod(0o600)
            json.dump(
                {
                    "manifest_sha256": MANIFEST_SHA256,
                    "ranking": ranking,
                    "consulted": budget.consulted,
                },
                stream,
            )


if __name__ == "__main__":
    asyncio.run(replay())
