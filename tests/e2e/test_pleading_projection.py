"""Exercise GOL to native PDF with disposable data and no model or scoring inputs."""

import asyncio
import hashlib
import json
import os
from dataclasses import replace
from datetime import date
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from authentication import login_user
from business_library import Library
from business_persistence import persist
from business_submission import close_trial, model_output
from clients import UPLOADER_ID, gateway_tls_context
from evidence_budget import EvidenceBudget
from galadril_plugins.recours_contentieux_administratif.pleadings import (
    prepare_pleading,
)
from gateway_scenario import GatewayScenario, gateway_scenario
from gateway_scenario import require_nonempty_string_field as string
from official_applications import install, official_catalog
from pengolo_library import execute_pengolo_object_mutation, upload_pengolo_file

from tests.e2e.law_document.pdf_test import compile_pleading


async def _sources(session: GatewayScenario) -> Library:
    """Create distinct authorized originals for the two citation namespaces."""
    project = await execute_pengolo_object_mutation(
        session.gateway,
        "savePengoloProject",
        {
            "name": "Projet témoin",
            "icon": "folder",
            "color": "#d97706",
            "shared": False,
            "roles": [],
            "contextMode": "project",
        },
    )
    scope = string(project, "id")

    async def put(name: str, content: bytes) -> str:
        record = await upload_pengolo_file(
            session.gateway,
            content=content,
            name=name,
            mime="text/plain",
            project=scope,
        )
        assert record.get("projectId") == scope
        return string(record, "id")

    decision = b"Decision de test du 4 mars 2026"
    digest = hashlib.sha256(decision).hexdigest()
    exhibit = await put("acte.txt", decision)
    message = await put("temoin.txt", b"Reception du refus le 5 mars 2026")
    budget = EvidenceBudget()
    (key,) = budget.admit((hashlib.sha256(b"<fixture@case.test>").hexdigest(),))
    return Library(
        scope,
        {digest: exhibit},
        {message: key},
        budget,
        {},
        (exhibit,),
        (digest,),
        0,
    )


async def _exercise() -> None:
    async with (
        gateway_scenario(
            models=True,
            scribe_plugins=(
                "utils",
                "law",
                "recours_contentieux_administratif",
            ),
            approved_catalog=official_catalog(),
        ) as session,
        httpx.AsyncClient(
            verify=gateway_tls_context(), timeout=60, trust_env=False
        ) as http,
    ):
        workspace = str(uuid4())
        base = await install(
            "law", "law.algorithm.open_case", session, http, workspace
        )
        specialist = await install(
            "recours_contentieux_administratif",
            "recours_contentieux_administratif.algorithm.propose_evidence",
            session,
            http,
            workspace,
            foundation=base,
        )
        library = await _sources(session)
        scope = str(UUID(library.project))
        app = replace(
            specialist,
            project=True,
            workspace=scope,
            store=specialist.app.client(
                http,
                session.uploader_token,
                specialist.installation,
                scope,
                workspace_kind="project",
            ),
        )
        print("E2E stage: authorized sources ready", flush=True)
        proposal = json.dumps(
            {
                "title": "Annulation du refus fictif",
                "claimant": "Association témoin",
                "respondent": "Commune fictive",
                "court": "Tribunal administratif de test",
                "court_address": "1 rue du Test",
                "contested": "Refus fictif",
                "decision_date": "2026-03-04",
                "events": [
                    {
                        "date": "2026-03-05",
                        "statement": "Réception du refus.",
                        "sources": ["M01"],
                    }
                ],
                "exhibits": [
                    {"digest": "D01", "title": "Refus du 4 mars 2026"}
                ],
                "grounds": [
                    {
                        "status": "weak",
                        "argument": "Motivation à vérifier.",
                        "objection": "Dossier fictif incomplet.",
                        "sources": ["M01"],
                    }
                ],
                "discussion": "Document de contrôle interne. Le refus a été reçu le 5 mars 2026. La pièce produite sert uniquement à contrôler la chaîne de génération.",
                "relief": "Annuler le refus fictif.",
            }
        )
        draft = model_output(
            proposal, tuple(library.mail.values()), library.selected_documents
        )
        close_trial(library.budget, draft)
        saved = await persist(app, draft, library, date(2026, 3, 6))
        print("E2E stage: persisted independent control", flush=True)
        owner = await login_user(UPLOADER_ID)
        async with httpx.AsyncClient(
            verify=gateway_tls_context(), timeout=60, trust_env=False
        ) as fresh:
            reopened = app.app.client(
                fresh, owner, app.installation, scope, workspace_kind="project"
            )
            projection = await prepare_pleading(reopened, saved.selection)
            assert projection.variables["body"] == draft.discussion
            assert draft.exhibits[0].title in projection.variables["exhibits"]
            assert projection.variables["relief"] == draft.relief
        output = Path(os.environ["TEST_UNDECLARED_OUTPUTS_DIR"]) / "control"
        output.mkdir(mode=0o700)
        await asyncio.to_thread(
            compile_pleading, dict(projection.variables), output
        )
        assert (output / "requete.pdf").is_file()
        assert len(list(output.glob("page-*.png"))) >= 2
        assert not (output / "journey.json").exists()


def test_independent_project_projection() -> None:
    """A fixed test proposal checks persistence and rendering, never live authorship."""
    asyncio.run(_exercise())


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [__file__, "--import-mode=importlib", "--capture=no", "--tb=short"]
        )
    )
