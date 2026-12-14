"""Resolve an owner-reviewed letter and require safe refusal of a stale template."""

import hashlib
import json
import secrets
from datetime import date

import httpx
from clients import GATEWAY_URL, TENANT_ID
from galadril_plugin_sdk.instances import Instance, InstanceBody, VaultReference
from galadril_plugins.recours_contentieux_administratif.litigation.correspondence import (
    prepare_letter,
)
from galadril_plugins.recours_contentieux_administratif.litigation.letter_request import (
    LetterBindings,
    reviewed_request,
)
from official_applications import ApplicationSession


async def _private_slot(
    law: ApplicationSession,
    http: httpx.AsyncClient,
    case: Instance,
    slot: str,
    value: str,
) -> VaultReference:
    url = GATEWAY_URL.removesuffix("/graphql") + "/plugin-vault/v1"
    headers = {"Authorization": f"Bearer {law.scenario.uploader_token}"}
    scope = {
        "capability_id": law.app.capability,
        "version": law.app.version,
        "installation_id": law.installation,
        "workspace_id": law.workspace,
        "resource_id": case.instance_id,
        "slot": slot,
    }
    receipt = await http.post(
        url,
        headers=headers,
        json={
            **scope,
            "command": {"operation": "create", "value": value},
        },
    )
    receipt.raise_for_status()
    if value.encode() in receipt.content:
        raise AssertionError("Enrollment receipt disclosed private text")
    handle = VaultReference.model_validate_json(receipt.content)
    for operation, status in (("human_read", 403), ("document_inject", 400)):
        refusal = await http.post(
            url,
            headers=headers,
            json={
                **scope,
                "command": {
                    "operation": operation,
                    "reference": handle.reference,
                    "revision": handle.revision,
                },
            },
        )
        if refusal.status_code != status or value.encode() in refusal.content:
            raise AssertionError("Expected private field refusal")
    return handle


async def exercise_letter(
    law: ApplicationSession,
    http: httpx.AsyncClient,
    case: Instance,
    proceeding: Instance,
) -> None:
    """Use only the authorized proceeding's draft and keep private fields in the vault."""
    court = await law.create(
        "Court",
        InstanceBody(fields={"name": "Fixture", "postal_address": "Office 1"}),
    )
    await law.create(
        "ProceedingCourt",
        InstanceBody(
            roles={
                "source": (proceeding.instance_id,),
                "target": (court.instance_id,),
            }
        ),
    )
    filing = await law.create(
        "Filing",
        InstanceBody(
            fields={
                "title": "Communication",
                "kind": "courrier",
                "revision_number": "1",
                "body": "Fixture letter",
            }
        ),
    )
    await law.create(
        "CaseFilings",
        InstanceBody(
            roles={
                "source": (case.instance_id,),
                "target": (filing.instance_id,),
                "proceeding": (proceeding.instance_id,),
            }
        ),
    )
    name, address = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    catalog_key = f"{TENANT_ID}/recours_contentieux_administratif/dossier.json"
    bindings = LetterBindings(
        activation_revision=law.installation,
        template_id="f" + hashlib.sha256(catalog_key.encode()).hexdigest()[:31],
        template_version=secrets.token_hex(32),
        party_name=await _private_slot(law, http, case, "party_name", name),
        party_address=await _private_slot(
            law, http, case, "party_address", address
        ),
    )
    draft = await prepare_letter(
        law.store,
        case_id=case.instance_id,
        proceeding_id=proceeding.instance_id,
        filing_id=filing.instance_id,
        signed_on=date(2026, 12, 13),
    )
    assert draft.variables["number"] == proceeding.body.fields["number"]
    assert draft.variables["body"] == filing.body.fields["body"]
    envelope = await reviewed_request(law.store, draft, bindings)
    encoded = json.dumps(envelope)
    if name in encoded or address in encoded:
        raise AssertionError("Private fields escaped into the reviewed request")
    for token in (law.scenario.outsider_token, law.scenario.uploader_token):
        denial = await http.post(
            GATEWAY_URL.removesuffix("/graphql") + "/plugin-vault/v1",
            headers={"Authorization": f"Bearer {token}"},
            json=envelope,
        )
        if denial.status_code != 403 or denial.content:
            raise AssertionError("Expected an empty private document refusal")
