"""Owner-side adapter for the fixed, confidential document operation."""

import asyncio
import json
from importlib.resources import files

from galadril_plugin_sdk import PluginManifest
from galadril_plugin_sdk.instances import InstanceId, VaultReference
from galadril_plugins.recours_contentieux_administratif.litigation.correspondence import (
    CaseRecords,
    RegistryLetter,
    Source,
    prepare_letter,
)
from pydantic import BaseModel, ConfigDict, Field, JsonValue


class LetterBindings(BaseModel):
    """Pin one installed template and the two case-scoped signatory handles."""

    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, hide_input_in_errors=True
    )
    activation_revision: InstanceId
    template_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    template_version: str = Field(pattern=r"^[a-f0-9]{64}$")
    party_name: VaultReference = Field(repr=False)
    party_address: VaultReference = Field(repr=False)


async def reviewed_request(
    store: CaseRecords, reviewed: RegistryLetter, bindings: LetterBindings
) -> dict[str, JsonValue]:
    """Refresh all source pins after review and bind only their ordinary variables.

    Submit directly to the owner's Gateway /plugin-vault/v1 session. This
    payload must never be supplied to a model or logged. Gateway owns the
    final installation, instance, template and vault authorization checks.
    """
    fresh = await prepare_letter(
        store,
        case_id=reviewed.case_id,
        proceeding_id=reviewed.proceeding_id,
        filing_id=reviewed.filing_id,
        signed_on=reviewed.signed_on,
    )
    if fresh != reviewed:
        raise ValueError("Review updated letter sources before compilation")
    return await document_request(
        fresh.case_id,
        fresh.sources,
        fresh.workspace_id,
        fresh.variables,
        bindings,
    )


async def document_request(
    case_id: str,
    sources: tuple[Source, ...],
    workspace_id: str,
    variables: dict[str, str],
    bindings: LetterBindings,
) -> dict[str, JsonValue]:
    """Serialize a reviewed case document without secret values or TeX overrides."""
    pins = {row.instance_id: row.revision for row in sources}
    if len(pins) != len(sources) or len(pins) > 64 or case_id not in pins:
        raise ValueError("Invalid reviewed source set")
    resource = files(
        "galadril_plugins.recours_contentieux_administratif"
    ).joinpath("plugin.json")
    manifest = PluginManifest.model_validate_json(
        await asyncio.to_thread(resource.read_bytes)
    )
    envelope: dict[str, JsonValue] = {
        "document": {
            "installation": {
                "capability_id": "recours_contentieux_administratif.algorithm.propose_evidence",
                "version": manifest.version,
                "revision": bindings.activation_revision,
                "workspace_id": workspace_id,
            },
            "instance_id": case_id,
            "instance_revision": pins[case_id],
            "sources": [
                {"instance_id": identifier, "instance_revision": revision}
                for identifier, revision in sorted(pins.items())
            ],
            "template_id": bindings.template_id,
            "template_version": bindings.template_version,
            "bindings": [
                {
                    "slot": slot,
                    "reference": handle.reference,
                    "revision": handle.revision,
                }
                for slot, handle in (
                    ("party_name", bindings.party_name),
                    ("party_address", bindings.party_address),
                )
            ],
            "variables": {key: value for key, value in variables.items()},
        }
    }
    wire = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))
    if len(wire.encode()) > 32 * 1024:
        raise ValueError("Document exceeds vault request limit")
    return envelope
