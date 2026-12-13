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
from business_persistence import open_case, persist
from business_submission import Owner, close_trial, model_output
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
        owner_data = Owner(
            claimant="Association témoin",
            respondent="Commune fictive",
            court="Tribunal administratif de test",
            court_address="1 rue du Test",
            seat="2 rue du Test",
            claimant_representative="sa présidente",
            respondent_representative="son maire",
        )
        opened = await open_case(
            app,
            owner_data,
            "Recours en annulation",
            claimant_kind="legal_person",
            respondent_kind="legal_person",
        )
        proposal = json.dumps(
            {
                "captions": [
                    {"source": "D01", "title": "Refus du 4 mars 2026"}
                ],
                "contested": "du refus fictif du 4 mars 2026",
                "decision_date": "2026-03-04",
                "events": [
                    {
                        "date": "2026-03-05",
                        "statement": "L’association reçoit le refus.",
                        "sources": ["D01", "M01"],
                    }
                ],
                "admissibility": "La réception du refus est documentée.",
                "external": [],
                "ancillary": "",
                "grounds": [
                    {
                        "status": "weak",
                        "argument": "Motivation à vérifier.",
                        "objection": "Dossier fictif incomplet.",
                        "sources": ["M01"],
                    }
                ],
                "internal": [
                    {
                        "heading": "Sur le motif retenu",
                        "body": "Document de contrôle interne. La pièce produite sert uniquement à contrôler la chaîne de génération.",
                    }
                ],
                "relief": [
                    "d’annuler le refus fictif",
                    "de rejeter le surplus",
                ],
            }
        )
        draft = model_output(
            proposal,
            tuple(library.mail.values()),
            library.selected_documents,
            owner=owner_data,
            titles={library.selected_documents[0]: "scan_09"},
        )
        close_trial(library.budget, draft, documents=library.selected_documents)
        saved = await persist(
            app, draft, library, date(2026, 3, 6), opened=opened
        )
        print("E2E stage: persisted independent control", flush=True)
        owner = await login_user(UPLOADER_ID)
        async with httpx.AsyncClient(
            verify=gateway_tls_context(), timeout=60, trust_env=False
        ) as fresh:
            reopened = app.app.client(
                fresh, owner, app.installation, scope, workspace_kind="project"
            )
            projection = await prepare_pleading(reopened, saved.selection)
            assert "son maire" in projection.variables["opponents"]
            assert "sa présidente" in projection.variables["quality"]
            assert projection.variables["facts"].startswith(
                "1|Le 5 mars 2026, l’association"
            )
            assert projection.variables["body"] == draft.discussion
            assert draft.exhibits[0].title == "Refus du 4 mars 2026"
            assert draft.exhibits[0].title in projection.variables["exhibits"]
            assert (
                projection.variables["address_intro"]
                == "dont le siège est situé"
            )
            assert "scan_09" not in projection.variables["exhibits"]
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
