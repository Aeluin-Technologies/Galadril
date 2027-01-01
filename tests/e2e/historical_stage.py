"""Persist reviewed factual derivatives in a fresh, isolated evaluation project.

Only the evaluator can supply the expected pin and source policy. Model access
is a separate permission. A failed stage is never reused as a drafting project.
"""

import hashlib
import json
from collections.abc import Callable
from uuid import UUID

from clients import UPLOADER_ID
from galadril_plugin_sdk.instances import (
    Assertion,
    Instance,
    InstanceBody,
    InstanceProposal,
    InstanceSearch,
)
from galadril_plugins.contentieux_administratif.pipelines.evidence import (
    propose_evidence,
)
from gateway_scenario import require_nonempty_string_field as string
from historical_replay import Material, Packet, Passage, Scope
from official_applications import ApplicationSession
from pengolo_library import upload_pengolo_file


def _statement(part: Passage) -> tuple[str, str]:
    """Keep provenance in the projected statement even if status is not selected."""
    if part.kind is Material.ATTRIBUTION:
        status, text = (
            "alleged",
            f"Allégation ({part.attribution}) — {part.text}",
        )
    elif part.kind is Material.DOCUMENT:
        status, text = "documented", f"Extrait documentaire — {part.text}"
    else:
        raise PermissionError
    if (
        any(not c.isprintable() and c not in "\u00a0\u202f" for c in text)
        or len(text.encode()) > 1024
    ):
        raise PermissionError
    return status, text


async def stage_facts(
    app: ApplicationSession,
    anchor: Instance,
    packet: Packet,
    expected: str,
    authorize: Callable[[Scope, str], bool],
    read: Callable[[str], bytes],
) -> tuple[Instance, ...]:
    """Validate a whole factual stage before the first private Library upload."""
    scope = packet.scope
    if not (
        app.project
        and scope.tenant == app.scenario.tenant_id == anchor.tenant_id
        and scope.principal == UPLOADER_ID
        and scope.cabinet == app.workspace == anchor.workspace_id
        and anchor.installation_id == app.installation
        and anchor.definition.symbol == "CaseProceedings"
        and anchor.body.roles.get("target") == (scope.proceeding,)
        and len(anchor.body.roles.get("source", ())) == 1
        and packet.digest() == expected
    ):
        raise PermissionError

    async def verify() -> None:
        if await app.store.get(anchor.instance_id) != anchor or not all(
            authorize(scope, entry.key) for entry in packet.entries
        ):
            raise PermissionError

    await verify()
    for symbol in ("FactAssessment", "EvidenceCandidate"):
        if await app.store.search(InstanceSearch(symbol=symbol)):
            raise PermissionError
    prepared = tuple(
        _statement(item) for item in packet.open(expected, authorize, read)
    )
    results: list[Instance] = []
    library_project = UUID(app.workspace).hex
    for number, (status, text) in enumerate(prepared, 1):
        await verify()
        body = text.encode()
        uploaded = await upload_pengolo_file(
            app.scenario.gateway,
            content=body,
            name=f"source-{number}.txt",
            mime="text/plain",
            project=library_project,
        )
        if uploaded.get("projectId") != library_project:
            raise PermissionError
        document = string(uploaded, "id")
        output = await propose_evidence(
            {
                "source": {
                    "document": document,
                    "page": 1,
                    "text": text,
                    "source_digest": hashlib.sha256(body).hexdigest(),
                },
                "candidate": {
                    "kind": "fact",
                    "passage": text,
                    "start_offset": 0,
                },
            },
            {},
        )
        proposal = InstanceProposal.model_validate_json(json.dumps(output))
        if (
            proposal.symbol != "EvidenceCandidate"
            or proposal.body.documents != (document,)
            or proposal.body.fields.get("passage") != text
        ):
            raise PermissionError
        await verify()
        candidate = await app.create(proposal.symbol, proposal.body)
        fact = await app.create(
            "FactAssessment",
            InstanceBody(
                documents=(document,),
                assertions=(Assertion(field="statement", document=document),),
                fields={
                    "statement": text,
                    "status": status,
                    "rationale": "Origine de l’extrait uniquement. Portée à contrôler.",
                },
            ),
        )
        await app.create(
            "CaseFacts",
            InstanceBody(
                roles={
                    "source": anchor.body.roles["source"],
                    "proceeding": (scope.proceeding,),
                    "target": (fact.instance_id,),
                    "evidence": (candidate.instance_id,),
                }
            ),
        )
        results.append(fact)
    await verify()
    return tuple(results)
