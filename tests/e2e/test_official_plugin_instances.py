"""Exercise the official GOL packages against the isolated service stack."""

import asyncio
import hashlib
import json
import secrets
from dataclasses import dataclass, replace
from time import perf_counter
from uuid import UUID, uuid4

import httpx
import pytest
from assertions import eventually
from authentication import login_user
from clients import (
    GATEWAY_URL,
    TENANT_ID,
    UPLOADER_ID,
    GraphQLOperationError,
    gateway_tls_context,
)
from galadril_plugin_runtime import PluginRegistry
from galadril_plugin_runtime.instances import GatewayInstances, InstanceRejected
from galadril_plugin_sdk.instances import (
    Assertion,
    DocumentImport,
    Instance,
    InstanceBody,
    InstanceCommit,
    InstanceContext,
    InstanceSearch,
    VaultReference,
)
from galadril_plugins.utils.accounts.mailbox import Mailbox
from galadril_plugins.utils.connectors.mime import parse_message
from galadril_plugins.utils.models import ConnectionInput, Credentials
from galadril_plugins.utils.sync.envelope import attachment_bytes
from galadril_plugins.utils.sync.library import associate_attachment
from galadril_plugins.utils.sync.records import Occurrence, records
from gateway_scenario import (
    GatewayScenario,
    gateway_scenario,
    require_graphql_object_field,
    require_nonempty_string_field,
)
from official_applications import (
    ApplicationSession,
    application,
    install,
    official_catalog,
)
from official_letter import exercise_letter
from pengolo_library import upload_pengolo_file
from pydantic import JsonValue, SecretStr

from plugins.proposal_worker import ProposalBinding, ProposalWorker

pytestmark = pytest.mark.anyio
_CONTENT = b"Notification"
_DIGEST = hashlib.sha256(_CONTENT).hexdigest()
_SLOT = "mailbox_credential"


@pytest.fixture
def anyio_backend() -> str:
    """Run on the asyncio backend used by the real clients."""
    return "asyncio"


def _elapsed(stage: str, start: float) -> None:
    print(
        f"official_plugins stage={stage} elapsed_ms={(perf_counter() - start) * 1000:.1f}",
        flush=True,
    )


async def _account(
    utils: ApplicationSession, http: httpx.AsyncClient
) -> Instance:
    identifier = UUID(
        await utils.app.reserve(
            utils.scenario,
            utils.installation,
            utils.workspace,
            "MailboxAccount",
        )
    )
    password = SecretStr(secrets.token_urlsafe(32))
    credential = SecretStr(
        json.dumps(
            {
                "username": "fixture@example.invalid",
                "password": password.get_secret_value(),
                "auth": "password",
            }
        )
    )
    parsed = Credentials.model_validate_json(
        credential.get_secret_value(), strict=True
    )
    assert parsed.password == password
    handle = await utils.store.enroll_credential(
        str(identifier), _SLOT, credential
    )
    assert (
        await utils.store.recover_credential(str(identifier), _SLOT) == handle
    )

    async def request(operation: str) -> httpx.Response:
        return await http.post(
            GATEWAY_URL.removesuffix("/graphql") + "/plugin-vault/v1",
            headers={
                "Authorization": f"Bearer {utils.scenario.uploader_token}"
            },
            json={
                "capability_id": utils.app.capability,
                "version": utils.app.version,
                "installation_id": utils.installation,
                "workspace_id": utils.workspace,
                "resource_id": str(identifier),
                "slot": _SLOT,
                "command": {
                    "operation": operation,
                    "reference": handle.reference,
                    "revision": handle.revision,
                },
            },
        )

    assert (await request("human_read")).status_code == 403
    rotated = await request("rotate")
    rotated.raise_for_status()
    current = VaultReference.model_validate_json(rotated.content)
    assert (
        current.revision == handle.revision + 1
        and current.reference == handle.reference
    )
    assert (await request("rotate")).status_code == 403
    account_model = Mailbox(
        identifier,
        ConnectionInput(
            name="Fixture",
            sender_name="A",
            address="fixture@example.invalid",
            imap_host="imap.example.invalid",
            smtp_host="smtp.example.invalid",
            enabled=False,
            initial_sync="new",
        ),
        current,
    )
    command = await utils.command(
        "MailboxAccount",
        account_model.body(),
        instance_id=str(identifier),
        mailbox=True,
    )
    account = await utils.store.commit(command)
    assert Mailbox.parse(identifier, account.body) == account_model
    assert password.get_secret_value() not in account.model_dump_json()
    grant = utils.grant(account, "mailbox_owner_subject")
    await utils.scenario.spicedb.delete(grant)
    with pytest.raises(InstanceRejected):
        await utils.store.get(account.instance_id)
    assert (
        await utils.store.search(InstanceSearch(symbol="MailboxAccount")) == ()
    )
    await utils.scenario.spicedb.touch(grant)
    assert await utils.store.get(account.instance_id) == account
    return account


async def _mail(
    utils: ApplicationSession, law: ApplicationSession, account: Instance
) -> tuple[Instance, Instance]:
    source = parse_message(
        b"From: sender@example.invalid\r\nTo: fixture@example.invalid\r\n"
        b"Subject: Receipt\r\nMessage-ID: <01@example.invalid>\r\n"
        b"MIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary=part\r\n\r\n"
        b"--part\r\nContent-Type: text/plain\r\n\r\nSee attached\r\n"
        b"--part\r\nContent-Type: text/plain\r\n"
        b'Content-Disposition: attachment; filename="receipt.txt"\r\n\r\n'
        + _CONTENT
        + b"\r\n--part--\r\n"
    )
    identifier = await utils.app.reserve(
        utils.scenario, utils.installation, utils.workspace, "Message"
    )
    origin = Occurrence(
        UUID(account.instance_id), UUID(identifier), "INBOX", 1, 2
    )
    projections = {
        record.proposal.symbol: record.proposal.body
        for record in records(origin, source)
        if record.proposal.symbol
        in {"Message", "MessageOccurrence", "Attachment"}
    }
    message = await utils.store.commit(
        await utils.command(
            "Message",
            projections["Message"],
            instance_id=identifier,
            mailbox=True,
        )
    )
    occurrence = await utils.command(
        "MessageOccurrence", projections["MessageOccurrence"], mailbox=True
    )
    row = await utils.store.commit(occurrence)
    assert await utils.store.commit(occurrence) == row
    assert await utils.store.search(
        InstanceSearch(symbol="MessageOccurrence", limit=4)
    ) == (row,)
    (part,) = source.attachments
    content, descriptor = attachment_bytes(part)
    assert content == _CONTENT and descriptor.sha256 == _DIGEST
    file = await upload_pengolo_file(
        utils.scenario.gateway, name=descriptor.name, content=content
    )
    document = require_nonempty_string_field(file, "id")
    command = await utils.command(
        "Attachment", projections["Attachment"], mailbox=True
    )
    pending = await utils.store.commit(command)
    wrong = await upload_pengolo_file(
        utils.scenario.gateway,
        name="other.txt",
        content=b"Notification unrelated",
    )
    with pytest.raises(InstanceRejected):
        await associate_attachment(
            utils.store,
            source=pending,
            document_id=require_nonempty_string_field(wrong, "id"),
            request_id=str(uuid4()),
        )
    pending = await _reject_substitution(
        utils, law, message, pending, require_nonempty_string_field(wrong, "id")
    )
    request = str(uuid4())
    linked = await associate_attachment(
        utils.store, source=pending, document_id=document, request_id=request
    )
    assert linked.revision == pending.revision + 1
    assert linked.body.assertions == (
        Assertion(field="sha256", document=document),
    )
    assert (
        await associate_attachment(
            utils.store,
            source=pending,
            document_id=document,
            request_id=request,
        )
        == linked
    )
    with pytest.raises(InstanceRejected):
        await associate_attachment(
            utils.store,
            source=pending,
            document_id=document,
            request_id=str(uuid4()),
        )
    return message, linked


async def _case(law: ApplicationSession) -> tuple[Instance, Instance, Instance]:
    case = await law.create(
        "Case",
        InstanceBody(fields={"title": "Fixture", "reference": "2026-01"}),
    )
    first = await law.create(
        "Proceeding", InstanceBody(fields={"number": "A-1"})
    )
    appeal = await law.create(
        "Proceeding", InstanceBody(fields={"number": "B-2"})
    )
    await law.create(
        "CaseProceedings",
        InstanceBody(
            roles={
                "source": (case.instance_id,),
                "target": (first.instance_id, appeal.instance_id),
            }
        ),
    )
    party = await law.create("Party", InstanceBody(fields={"name": "P-001"}))
    for proceeding, quality in ((first, "défendeur"), (appeal, "appelant")):
        capacity = await law.create(
            "Participation", InstanceBody(fields={"quality": quality})
        )
        await law.create(
            "Appearance",
            InstanceBody(
                roles={
                    "proceeding": (proceeding.instance_id,),
                    "participant": (party.instance_id,),
                    "capacity": (capacity.instance_id,),
                }
            ),
        )
        assert (
            capacity
            in (await law.store.context(proceeding.instance_id)).instances
        )
    return case, first, appeal


async def _denied(
    law: ApplicationSession, command: InstanceCommit, *, omitted: bool = False
) -> None:
    with pytest.raises(GraphQLOperationError) as rejected:
        await law.scenario.gateway.execute(
            law.scenario.uploader_token,
            """
            mutation Write($capability:String!, $version:String!, $revision:String!, $workspace:String!, $request:JSON!) {
              commitPluginInstance(capabilityId:$capability,version:$version,revision:$revision,workspaceId:$workspace,request:$request)
            }
            """,
            {
                "capability": law.app.capability,
                "version": law.app.version,
                "revision": law.installation,
                "workspace": law.workspace,
                "request": command.model_dump_json(
                    exclude_none=True,
                    exclude={"document_import"} if omitted else None,
                ),
            },
        )
    if omitted:
        assert rejected.value.status_code == 200
        (entry,) = rejected.value.errors
        assert entry["path"] == ["commitPluginInstance"]
        assert (
            require_graphql_object_field(entry, "extensions")["code"]
            == "INSTANCE_CONFLICT"
        )
    else:
        rejected.value.require_forbidden(("commitPluginInstance",))


async def _qualification(
    utils: ApplicationSession,
    law: ApplicationSession,
    attachment: Instance,
    number: str,
) -> InstanceCommit:
    source = DocumentImport(
        capability_id=utils.app.capability,
        version=utils.app.version,
        revision=utils.installation,
        instance_id=attachment.instance_id,
        expected_revision=attachment.revision,
        definition=attachment.definition,
    )
    return await law.command(
        "Exhibit",
        InstanceBody(
            fields={
                "number": number,
                "title": "Receipt",
                "page": "1",
                "fingerprint": _DIGEST,
            },
            documents=attachment.body.documents,
        ),
        document_import=source,
    )


async def _reject_substitution(
    utils: ApplicationSession,
    law: ApplicationSession,
    message: Instance,
    pending: Instance,
    unrelated: str,
) -> Instance:
    """A generic edit cannot certify a different file for import."""

    async def edit(current: Instance, body: InstanceBody) -> Instance:
        return await utils.store.commit(
            InstanceCommit(
                instance_id=current.instance_id,
                request_id=str(uuid4()),
                expected_revision=current.revision,
                definition=current.definition,
                body=body,
            )
        )

    forged = await edit(
        pending,
        InstanceBody(
            fields=pending.body.fields,
            documents=(unrelated,),
            assertions=(Assertion(field="sha256", document=unrelated),),
        ),
    )
    grant = utils.grant(forged, "readers")
    related = utils.grant(message, "readers")
    await law.scenario.spicedb.touch(grant, related)
    try:
        await _denied(law, await _qualification(utils, law, forged, "1"))
    finally:
        await law.scenario.spicedb.delete(related)
        await law.scenario.spicedb.delete(grant)
    return await edit(forged, pending.body)


async def _transfer(
    utils: ApplicationSession,
    law: ApplicationSession,
    message: Instance,
    attachment: Instance,
    case: Instance,
    first: Instance,
    appeal: Instance,
) -> None:
    grant = utils.grant(attachment, "readers")
    related = utils.grant(message, "readers")
    for number, proceeding in (("1", first), ("7", appeal)):
        command = await _qualification(utils, law, attachment, number)
        await _denied(law, command)
        await law.scenario.spicedb.touch(grant)
        await _denied(law, command)
        await law.scenario.spicedb.touch(related)
        exhibit = await law.store.commit(command)
        await law.scenario.spicedb.delete(related)
        await law.scenario.spicedb.delete(grant)
        await _denied(law, command)
        await _denied(law, command, omitted=True)
        await law.create(
            "CaseExhibits",
            InstanceBody(
                roles={
                    "source": (case.instance_id,),
                    "target": (exhibit.instance_id,),
                    "proceeding": (proceeding.instance_id,),
                }
            ),
        )
    exhibits = await law.store.search(
        InstanceSearch(
            symbol="Exhibit",
            document_id=attachment.body.documents[0],
            limit=8,
        )
    )
    assert {
        require_nonempty_string_field(row.body.fields, "number")
        for row in exhibits
    } == {"1", "7"}
    assert len(exhibits) == 2


def _proposal(
    binding: ProposalBinding, output_key: str, data: dict[str, JsonValue]
) -> dict[str, JsonValue]:
    worker = ProposalWorker(PluginRegistry.discover(), binding, output_key)
    result = worker.execute(
        output_key,
        {
            "plugin_binding": binding.model_dump(mode="json"),
            "parameters": {},
            "data": data,
        },
    )
    output = result.get("output")
    assert result.get("type") == "completed" and isinstance(output, dict)
    return {"algorithm_results": {output_key: output["proposal"]}}


async def _opening(foundation: ApplicationSession) -> Instance:
    binding = ProposalBinding(
        capability_id=foundation.app.capability,
        capability_version=foundation.app.version,
        publication_sha256=foundation.release,
        artifact_sha256="a" * 64,
    )
    result = await asyncio.to_thread(
        _proposal, binding, "case_proposal", {"title": " Foundation only "}
    )
    approved = await foundation.command(
        "Case", InstanceBody(fields={"title": "Foundation only"})
    )
    return await foundation.store.commit_proposal(
        result, output_key="case_proposal", approved=approved
    )


async def _evidence(
    law: ApplicationSession, case: Instance, document: str
) -> Instance:
    binding = ProposalBinding(
        capability_id=law.app.capability,
        capability_version=law.app.version,
        publication_sha256=law.release,
        artifact_sha256="c" * 64,
    )
    result = await asyncio.to_thread(
        _proposal,
        binding,
        "evidence",
        {
            "source": {
                "document": document,
                "page": 1,
                "text": "Notification",
                "source_digest": _DIGEST,
            },
            "candidate": {
                "kind": "notification",
                "passage": "Notification",
                "start_offset": 0,
            },
        },
    )
    fields: dict[str, JsonValue] = {
        "kind": "notification",
        "passage": "Notification",
        "source_digest": _DIGEST,
        "page": "1",
        "start_offset": "0",
        "end_offset": str(len(_CONTENT)),
    }
    identity = json.dumps(
        ["law.evidence.v1", document, fields],
        sort_keys=True,
        separators=(",", ":"),
    )
    fields["fingerprint"] = hashlib.sha256(identity.encode()).hexdigest()
    approved = await law.command(
        "EvidenceCandidate",
        InstanceBody(
            fields=fields,
            documents=(document,),
            assertions=(Assertion(field="passage", document=document),),
        ),
    )
    candidate = await law.store.commit_proposal(
        result, output_key="evidence", approved=approved
    )
    await law.create(
        "CaseEvidence",
        InstanceBody(
            roles={
                "source": (case.instance_id,),
                "target": (candidate.instance_id,),
            }
        ),
    )
    return candidate


@dataclass(frozen=True, slots=True)
class _Matter:
    foundation: ApplicationSession
    specialist: ApplicationSession
    case: Instance
    first: Instance
    appeal: Instance


async def _install_legal_apps(
    scenario: GatewayScenario, http: httpx.AsyncClient, workspace: str
) -> _Matter:
    specialist = application(
        "recours_contentieux_administratif",
        "recours_contentieux_administratif.algorithm.propose_evidence",
    )
    with pytest.raises(GraphQLOperationError) as rejected:
        await specialist.activate(scenario, "ACTIVE", installation_json="{}")
    (error,) = rejected.value.errors
    assert rejected.value.status_code == 200
    assert error["path"] == [
        "administration",
        "setExecutableCapabilityActivation",
    ]
    assert (
        require_graphql_object_field(error, "extensions")["code"]
        == "BAD_USER_INPUT"
    )
    foundation = await install(
        "law",
        "law.algorithm.open_case",
        scenario,
        http,
        workspace,
    )
    independent = await _opening(foundation)
    law = await install(
        "recours_contentieux_administratif",
        specialist.capability,
        scenario,
        http,
        workspace,
        foundation=foundation,
    )
    case, first, appeal = await _case(law)
    assert await foundation.store.search(
        InstanceSearch(symbol="Case", limit=2)
    ) == (independent,)
    assert await law.store.search(InstanceSearch(symbol="Case", limit=2)) == (
        case,
    )
    return _Matter(foundation, law, case, first, appeal)


async def _repair_dependency(
    matter: _Matter,
    context: InstanceContext,
    reopened: GatewayInstances,
    fresh: httpx.AsyncClient,
    owner: str,
) -> None:
    base, specialist = matter.foundation, matter.specialist
    scenario = replace(base.scenario, uploader_token=owner)
    revoked, _ = await base.app.activate(scenario, "REVOKED", base.installation)
    with pytest.raises(InstanceRejected):
        await reopened.get(matter.case.instance_id)
    resumed, _ = await base.app.activate(
        scenario, "ACTIVE", revoked, resume=True
    )
    assert resumed != base.installation
    with pytest.raises(InstanceRejected):
        await reopened.get(matter.case.instance_id)
    repaired, _ = await specialist.app.activate(
        scenario, "ACTIVE", specialist.installation, resume=True
    )
    assert repaired != specialist.installation
    restored = specialist.app.client(
        fresh,
        owner,
        specialist.installation,
        specialist.workspace,
        revision=repaired,
    )
    assert await restored.context(matter.case.instance_id) == context


async def _case_search(
    law: ApplicationSession, case: Instance, document: str
) -> None:
    async def ready() -> bool:
        hits = await law.app.evidence(
            law.scenario,
            law.installation,
            law.workspace,
            case.instance_id,
            "Notification",
        )
        if hits - {document}:
            raise AssertionError("Search returned evidence from another case")
        return document in hits

    await eventually(
        ready,
        timeout_seconds=90,
        description="Library evidence limited to the procedural case",
        abort_on=(GraphQLOperationError, AssertionError, httpx.HTTPError),
    )


async def _reopen(
    matter: _Matter,
    utils: ApplicationSession,
    context: InstanceContext,
    account: Instance,
    attachment: Instance,
) -> None:
    scenario, workspace = utils.scenario, utils.workspace
    law, case = matter.specialist, matter.case
    start = perf_counter()
    scope = {
        "workspace_id": workspace,
        "resource_id": account.instance_id,
        "slot": _SLOT,
        "operation": "synchronize",
        "destination": "imap.example.invalid:993",
    }
    actor = {"tenant": TENANT_ID, "user": UPLOADER_ID}
    await scenario.environment.restart_control_plane(
        {
            "actor": actor,
            "protocol": 1,
            "capability": utils.app.capability,
            "version": utils.app.version,
            "resource": "mailbox",
            "group": "default",
            "issuer": "service:fixture",
            "allowed_actions": [],
            "read_actions": [],
            "installation_protocol": 1,
            "workload_region": "Europe",
            "credential_grants": [
                {"installation_id": utils.installation, **scope}
            ],
        }
    )
    await eventually(
        scenario.environment.authentication_ready,
        timeout_seconds=90,
        description="identity endpoints after service restart",
    )
    owner = await login_user(UPLOADER_ID)
    async with httpx.AsyncClient(
        verify=gateway_tls_context(), timeout=60, trust_env=False
    ) as fresh:
        reopened = law.app.client(fresh, owner, law.installation, workspace)
        mail = utils.app.client(fresh, owner, utils.installation, workspace)
        loaded = await eventually(
            lambda: reopened.context(case.instance_id),
            timeout_seconds=120,
            description="persisted case after Gateway and Registry restart",
        )
        assert loaded == context
        assert await mail.get(attachment.instance_id) == attachment
        assert await mail.get(account.instance_id) == account
        handle = await mail.recover_credential(account.instance_id, _SLOT)
        assert handle.reference == account.body.fields["credential_reference"]
        assert (
            str(handle.revision) == account.body.fields["credential_revision"]
        )
        _elapsed("restart_and_reopen", start)
        start = perf_counter()
        await scenario.environment.verify_credential_channel(
            {
                **actor,
                **scope,
                "activation_revision": utils.installation,
                "resource_revision": account.revision,
                "reference": handle.reference,
                "revision": handle.revision,
            }
        )
        _elapsed("private_credential_and_replay_denial", start)
        start = perf_counter()
        await _repair_dependency(matter, context, reopened, fresh, owner)
        assert await mail.get(attachment.instance_id) == attachment
        _elapsed("dependency_reactivation_and_repair", start)


async def test_official_application_lifecycle() -> None:
    """Import one authorized attachment twice, restart services, then reopen the case."""
    async with gateway_scenario(
        models=True, approved_catalog=official_catalog()
    ) as scenario:
        workspace = str(uuid4())
        async with httpx.AsyncClient(
            verify=gateway_tls_context(), timeout=60, trust_env=False
        ) as http:
            start = perf_counter()
            matter = await _install_legal_apps(scenario, http, workspace)
            law, case = matter.specialist, matter.case
            first, appeal = matter.first, matter.appeal
            _elapsed("law_install_and_create", start)
            start = perf_counter()
            await exercise_letter(law, http, case, first)
            _elapsed("letter_review_and_template_denial", start)
            start = perf_counter()
            utils = await install(
                "utils",
                "utils.input.email",
                scenario,
                http,
                workspace,
            )
            account = await _account(utils, http)
            message, attachment = await _mail(utils, law, account)
            (document,) = attachment.body.documents
            _elapsed("utils_install_and_record", start)
            start = perf_counter()
            await _transfer(
                utils, law, message, attachment, case, first, appeal
            )
            evidence = await _evidence(law, case, document)
            _elapsed("transfer_and_propose", start)
            start = perf_counter()
            context = await law.store.context(case.instance_id)
            assert all(
                row in context.instances
                for row in (case, first, appeal, evidence)
            )
            assert attachment not in context.instances
            assert "fixture@example.invalid" not in context.model_dump_json()
            with pytest.raises(InstanceRejected):
                await law.store.model_context(case.instance_id)
            _elapsed("case_context_and_model_denial", start)
            start = perf_counter()
            await _case_search(law, case, document)
            _elapsed("case_library_search", start)

        await _reopen(matter, utils, context, account, attachment)


if __name__ == "__main__":
    raise SystemExit(
        pytest.main([__file__, "--import-mode=importlib", "--capture=no"])
    )
