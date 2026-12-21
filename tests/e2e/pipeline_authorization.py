"""Gateway GraphQL authentication, inventory and live authorization contracts."""

from __future__ import annotations

import base64
import hashlib
import io
import json
from collections.abc import Mapping, Sequence
from zipfile import ZipFile, ZipInfo

import pytest
from assertions import (
    require_json_object,
    require_mapping,
    require_sequence,
)
from authentication import expired_token
from clients import (
    PIPELINE_ID,
    RESERVE_UPLOAD,
    TENANT_ID,
    UPLOADER_ID,
    GatewayClient,
    GraphQLOperationError,
    RelationshipSpec,
    SpiceDBProbe,
    authenticated_token,
    upload_declaration,
)
from gateway_scenario import (
    GatewayScenario,
    revoke_fixture_admin,
)


def _object_field(data: Mapping[str, object], name: str) -> dict[str, object]:
    return require_mapping(data.get(name), f"GraphQL {name}")


def _text_field(data: Mapping[str, object], name: str) -> str:
    value = data.get(name)
    if not isinstance(value, str) or not value:
        raise AssertionError(f"GraphQL {name} must be a non-empty string")
    return value


_QUERY_FIELDS = frozenset(
    {
        "acquisitionSources",
        "administration",
        "conversation",
        "conversations",
        "entityRelations",
        "globalSearch",
        "globalSearchPage",
        "generationEvents",
        "analyticalSnapshot",
        "analyticalScope",
        "analyticalDashboard",
        "analyticalDashboards",
        "golOntologies",
        "golOntologyCanManage",
        "golOntologyPackages",
        "golOntologyWorkspace",
        "golOntologySymbols",
        "golOntologySchema",
        "ontologyBindings",
        "discoveryHistory",
        "discoverProviderModels",
        "modelProfile",
        "modelUsage",
        "resolveModel",
        "partitionReports",
        "pipelineCapabilities",
        "pipelineDefinition",
        "pipelineLinkTargets",
        "pipelineComposition",
        "pipelineDiagnostics",
        "pipelineDefinitions",
        "pipelineExecutions",
        "pluginContext",
        "searchEmbeddings",
        "searchEntities",
        "searchEvents",
        "scribeCapabilities",
        "scribeModels",
        "structuredSearch",
        "structuredSearchPage",
        "uploadDestinations",
        "uploadStatus",
    }
)
_MUTATION_FIELDS = frozenset(
    {
        "administration",
        "changeAcquisitionSource",
        "completeUpload",
        "cancelUpload",
        "commitPluginInstance",
        "reservePluginInstance",
        "migratePluginInstances",
        "createConversation",
        "createMessage",
        "createPipeline",
        "authorPipeline",
        "deleteConversation",
        "deleteMessage",
        "deletePipeline",
        "installGolOntologyPackage",
        "saveAnalyticalDashboard",
        "saveModelProfile",
        "testModelConnection",
        "saveGolOntology",
        "validateGolOntology",
        "publishGolOntology",
        "deleteGolOntology",
        "bindGolOntology",
        "publishPipeline",
        "requestStagingUpload",
        "stageScenarioReplay",
        "updateConversation",
        "updateMessage",
        "updatePipeline",
    }
)


async def _assert_gateway_tenant_admin(
    gateway: GatewayClient, spicedb: SpiceDBProbe, token: str
) -> None:
    """Requires fixture writes to be visible at the Gateway boundary."""
    assert await spicedb.allowed(
        resource_type="tenant",
        resource_id=TENANT_ID,
        permission="manage",
        user_id=UPLOADER_ID,
    )
    data = await gateway.execute(
        token,
        "query TenantAdmin { administration { users(limit: 1) { items { userId } } }}",
    )
    require_sequence(
        _object_field(_object_field(data, "administration"), "users").get(
            "items"
        ),
        "users items",
    )


def _require_graphql_error(
    body: bytes, *, path: tuple[str, ...], message: str
) -> None:
    payload = require_json_object(body, "GraphQL rejection")
    assert payload.get("data") is None, "Rejected operation returned data"
    _require_graphql_field_error(payload, path=path, message=message)


def _require_graphql_field_error(
    payload: Mapping[str, object], *, path: tuple[str, ...], message: str
) -> None:
    errors = require_sequence(payload.get("errors"), "GraphQL rejection errors")
    assert len(errors) == 1, "Expected one GraphQL rejection"
    error = require_mapping(errors[0], "GraphQL rejection")
    expected_path = list(path) if path else None
    assert error.get("path") == expected_path, "GraphQL error path differs"
    assert error.get("message") == message, "GraphQL rejection reason differs"


def require_staging_denial(status: int, body: bytes) -> None:
    """Confirm an authenticated denial without staging credentials or unrelated failures."""
    assert status == 200, "Expected a staging field authorization error"
    _require_graphql_error(
        body, path=("requestStagingUpload",), message="Authorization denied"
    )


async def _assert_graphql_security_boundaries(
    gateway: GatewayClient, token: str
) -> None:
    """Proves authentication and resource exhaustion controls fail closed."""
    missing = await gateway.request(None, "query { __typename }")
    assert missing.status_code == 401

    malformed = await gateway.request("not-a-jwt", "query { __typename }")
    assert malformed.status_code == 401

    header, claims, signature = token.split(".")
    replacement = "A" if not signature.startswith("A") else "B"
    tampered = f"{header}.{claims}.{replacement}{signature[1:]}"
    invalid_signature = await gateway.request(tampered, "query { __typename }")
    assert invalid_signature.status_code == 401

    expired = await gateway.request(
        await expired_token(UPLOADER_ID),
        "query { __typename }",
    )
    assert expired.status_code == 401

    oversized = await gateway.request(
        token,
        "query { __typename }" + (" " * (64 * 1024 + 1)),
    )
    assert oversized.status_code == 413

    nested = await gateway.request(
        token,
        'query ExcessiveDepth { __type(name:"PengoloChat") { '
        + "ofType { " * 8
        + "kind"
        + " }" * 10,
    )
    assert nested.status_code == 400
    _require_graphql_error(
        nested.content,
        path=(),
        message="GraphQL selection depth exceeds the configured limit of 8",
    )


async def _assert_public_api_inventory(
    gateway: GatewayClient, token: str
) -> None:
    """Fails when a public root field lacks an explicit E2E disposition."""
    data = await gateway.execute(
        token,
        """
        query ApiInventory {
          __schema {
            queryType { fields { name } }
            mutationType { fields { name } }
            subscriptionType { fields { name } }
          }
          administrationQuery: __type(name: "AdministrationQuery") { fields { name } }
          administrationMutation: __type(name: "AdministrationMutation") { fields { name } }
        }
        """,
    )
    schema = _object_field(data, "__schema")

    def assert_fields(
        owner: Mapping[str, object],
        name: str,
        expected: frozenset[str] | set[str],
    ) -> None:
        root = _object_field(owner, name)
        actual: set[str] = set()
        for field in require_sequence(root.get("fields"), name):
            field_name = _text_field(require_mapping(field, name), "name")
            assert field_name not in actual, (
                "GraphQL inventory has a duplicate field"
            )
            actual.add(field_name)
        assert actual == expected, (
            f"{name} inventory differs: missing={sorted(expected - actual)}, "
            f"unexpected={sorted(actual - expected)}"
        )

    expected_queries = _QUERY_FIELDS | {
        "canImportPlugin",
        "extensionUi",
        "pendingPluginArchives",
        "pluginMarketplace",
        "pengoloIdentity",
        "pengoloModels",
        "pengoloOpenai",
        "pengoloPreferences",
        "pengoloDocumentProfile",
        "pengoloSigningVault",
        "pengoloHandwrittenSignatures",
        "pengoloHandwrittenSignatureTrace",
        "pengoloProjects",
        "pengoloAgents",
        "pengoloChats",
        "pengoloChat",
        "pengoloLibrary",
        "documentSearch",
        "evidencePage",
        "pengoloEvents",
    }
    assert_fields(schema, "queryType", expected_queries)
    expected_mutations = _MUTATION_FIELDS | {
        "extensionOperation",
        "importPluginArchive",
        "updatePengoloOpenai",
        "updatePengoloPreferences",
        "savePengoloDocumentProfile",
        "createPengoloSigningVault",
        "createPengoloHandwrittenSignature",
        "deletePengoloHandwrittenSignature",
        "updatePengoloHandwrittenSignatureCaption",
        "answerPengoloQuestion",
        "sendPengolo",
        "cancelPengolo",
        "savePengoloProject",
        "deletePengoloProject",
        "savePengoloAgent",
        "indexDocument",
        "deletePengoloAgent",
        "updatePengoloChat",
        "deletePengoloChat",
        "closePengoloTemporary",
        "beginPengoloUpload",
        "finishPengoloUpload",
        "deletePengoloFile",
        "pengoloDownload",
    }
    assert_fields(schema, "mutationType", expected_mutations)
    expected_subscriptions = {
        "ask",
        "pengoloStream",
        "pengoloIdentityChanges",
        "pengoloLibraryChanges",
    }
    assert_fields(schema, "subscriptionType", expected_subscriptions)
    expected_admin_queries = {
        "auditEvents",
        "ssoSettings",
        "users",
        "roles",
        "roleAssignments",
        "accessGraph",
        "cedarPolicies",
        "roleSyncConfigurations",
    }
    expected_admin_mutations = {
        "configureRoleSync",
        "detectSsoProvider",
        "requestSsoDomain",
        "configureSsoConnection",
        "disableSsoConnection",
        "linkExternalIdentity",
        "setPermissionImport",
        "updateOrganization",
        "setPasskeyMfa",
        "resetUserPasskeys",
        "importPermissions",
        "createUser",
        "setDataDomainGrant",
        "setDirectoryDisplayName",
        "updateUser",
        "deleteUser",
        "createRole",
        "deleteRole",
        "assignRoleToUser",
        "unassignRoleFromUser",
        "setCedarPolicy",
        "setRoleParent",
        "setResourceAccess",
        "configureGeneralAccess",
        "setExecutableCapabilityActivation",
    }
    for alias, expected in (
        ("administrationQuery", expected_admin_queries),
        ("administrationMutation", expected_admin_mutations),
    ):
        assert_fields(data, alias, expected)


_READ_CONVERSATION = """
    query Conversation($conversationId: String!) {
      conversation(conversationId: $conversationId) {
        conversationId revision title
      }
      conversations { conversationId }
    }
"""

_UPDATE_CONVERSATION = """
    mutation UpdateConversation(
      $conversationId: String!,
      $revision: String!,
      $title: String!
    ) {
      updateConversation(
        conversationId: $conversationId,
        expectedRevision: $revision,
        title: $title
      ) { revision title }
    }
"""


async def _assert_conversation_tenant_isolation(
    gateway: GatewayClient, conversation_id: str, revision: str
) -> None:
    """Checks the same active user cannot access a conversation in another tenant."""
    foreign_token = authenticated_token(
        UPLOADER_ID, tenant_id="isolated_e2e_tenant"
    )
    identity = {"conversationId": conversation_id}

    read = await gateway.request(foreign_token, _READ_CONVERSATION, identity)
    assert read.status_code == 200, "Expected a conversation field denial"
    payload = require_json_object(
        read.content, "Cross-tenant conversation query"
    )
    _require_graphql_field_error(
        payload, path=("conversation",), message="Authorization denied"
    )
    data = _object_field(payload, "data")
    assert data.get("conversation") is None
    listed = require_sequence(
        data.get("conversations"), "GraphQL conversations"
    )
    assert all(
        _text_field(
            require_mapping(row, "GraphQL conversation"), "conversationId"
        )
        != conversation_id
        for row in listed
    )

    update = await gateway.request(
        foreign_token,
        _UPDATE_CONVERSATION,
        identity | {"revision": revision, "title": "Cross-tenant rename"},
    )
    assert update.status_code == 200, (
        "Expected a conversation update field denial"
    )
    _require_graphql_error(
        update.content,
        path=("updateConversation",),
        message="Authorization denied",
    )


async def _exercise_iam_and_conversation_api(
    gateway: GatewayClient, token: str
) -> None:
    """Exercises available GraphQL CRUD fields without invoking chat."""
    managed_user = "e2e_managed_user"
    managed_role = "e2e_managed_role"
    created = await gateway.execute(
        token,
        """
        mutation CreateUser($userId: String!) { administration {
          createUser(userId: $userId, isActive: false)
         }}
        """,
        {"userId": managed_user},
    )
    assert _object_field(created, "administration").get("createUser") is True
    updated = await gateway.execute(
        token,
        """
        mutation UpdateUser($userId: String!) { administration {
          updateUser(userId: $userId, isActive: true)
         }}
        """,
        {"userId": managed_user},
    )
    assert _object_field(updated, "administration").get("updateUser") is True
    role = await gateway.execute(
        token,
        """
        mutation CreateRole($roleName: String!) { administration {
          createRole(roleName: $roleName)
         }}
        """,
        {"roleName": managed_role},
    )
    assert _object_field(role, "administration").get("createRole") is True
    for subject_type, subject_id, display_name in (
        ("user", managed_user, "Managed person"),
        ("role", managed_role, "Managed role"),
    ):
        labeled = await gateway.execute(
            token,
            """
            mutation Label($kind: String!, $id: String!, $name: String!) {
              administration {
                setDirectoryDisplayName(
                  subjectType: $kind, subjectId: $id, displayName: $name
                )
              }
            }
            """,
            {"kind": subject_type, "id": subject_id, "name": display_name},
        )
        assert (
            _object_field(labeled, "administration").get(
                "setDirectoryDisplayName"
            )
            is True
        )

    assigned = await gateway.execute(
        token,
        """
        mutation Assign($userId: String!, $roleName: String!) { administration {
          assignRoleToUser(userId: $userId, roleName: $roleName)
         }}
        """,
        {"userId": managed_user, "roleName": managed_role},
    )
    assert (
        _object_field(assigned, "administration").get("assignRoleToUser")
        is True
    )

    directory = await gateway.execute(
        token,
        """
        query Directory { administration {
          users(limit: 100) { items { userId displayName isActive } after }
          roles(limit: 100) { items { roleName displayName } after }
          roleAssignments { userId roleName }
         }}
        """,
    )
    directory_users = _object_field(
        _object_field(directory, "administration"), "users"
    )
    directory_roles = _object_field(
        _object_field(directory, "administration"), "roles"
    )
    assert directory_users.get("after") is None, (
        "Fixture users exceed the directory page"
    )
    assert directory_roles.get("after") is None, (
        "Fixture roles exceed the directory page"
    )
    assert any(
        require_mapping(user, "user").get("userId") == managed_user
        and require_mapping(user, "user").get("displayName") == "Managed person"
        for user in require_sequence(
            directory_users.get("items"), "users items"
        )
    )
    assert any(
        require_mapping(item, "role").get("roleName") == managed_role
        and require_mapping(item, "role").get("displayName") == "Managed role"
        for item in require_sequence(
            directory_roles.get("items"), "roles items"
        )
    )
    assert any(
        require_mapping(item, "assignment").get("userId") == managed_user
        and require_mapping(item, "assignment").get("roleName") == managed_role
        for item in require_sequence(
            _object_field(directory, "administration").get("roleAssignments"),
            "roleAssignments",
        )
    )

    policy = await gateway.execute(
        token,
        """
        mutation Policy($policyId: String!, $content: String!) { administration {
          setCedarPolicy(
            policyId: $policyId,
            content: $content,
            isActive: false
          )
         }}
        """,
        {
            "policyId": "e2e_inactive_policy",
            "content": "permit(principal, action, resource);",
        },
    )
    assert _object_field(policy, "administration").get("setCedarPolicy") is True

    conversation_data = await gateway.execute(
        token,
        """
        mutation CreateConversation($title: String!) {
          createConversation(title: $title) {
            conversationId revision title
          }
        }
        """,
        {"title": "E2E conversation"},
    )
    conversation = _object_field(conversation_data, "createConversation")
    conversation_id = _text_field(conversation, "conversationId")
    conversation_revision = _text_field(conversation, "revision")

    identity = {"conversationId": conversation_id}
    visible = await gateway.execute(token, _READ_CONVERSATION, identity)
    assert _object_field(visible, "conversation") == conversation

    await _assert_conversation_tenant_isolation(
        gateway, conversation_id, conversation_revision
    )

    preserved = await gateway.execute(token, _READ_CONVERSATION, identity)
    assert _object_field(preserved, "conversation") == conversation

    renamed_data = await gateway.execute(
        token,
        _UPDATE_CONVERSATION,
        identity
        | {
            "revision": conversation_revision,
            "title": "Renamed E2E conversation",
        },
    )
    renamed = _object_field(renamed_data, "updateConversation")
    assert _text_field(renamed, "revision") != conversation_revision

    message_data = await gateway.execute(
        token,
        """
        mutation CreateMessage($conversationId: String!) {
          createMessage(
            conversationId: $conversationId,
            content: "E2E message"
          ) { messageId revision content }
        }
        """,
        {"conversationId": conversation_id},
    )
    message = _object_field(message_data, "createMessage")
    message_id = _text_field(message, "messageId")
    message_revision = _text_field(message, "revision")
    changed_message = await gateway.execute(
        token,
        """
        mutation UpdateMessage(
          $conversationId: String!,
          $messageId: String!,
          $revision: String!
        ) {
          updateMessage(
            conversationId: $conversationId,
            messageId: $messageId,
            expectedRevision: $revision,
            content: "Updated E2E message"
          ) { revision content }
        }
        """,
        {
            "conversationId": conversation_id,
            "messageId": message_id,
            "revision": message_revision,
        },
    )
    message_revision = _text_field(
        _object_field(changed_message, "updateMessage"), "revision"
    )

    deleted_message = await gateway.execute(
        token,
        """
        mutation DeleteMessage(
          $conversationId: String!,
          $messageId: String!,
          $revision: String!
        ) {
          deleteMessage(
            conversationId: $conversationId,
            messageId: $messageId,
            expectedRevision: $revision
          )
        }
        """,
        {
            "conversationId": conversation_id,
            "messageId": message_id,
            "revision": message_revision,
        },
    )
    assert deleted_message.get("deleteMessage") is True
    latest_conversation = await gateway.execute(
        token,
        """
        query ConversationRevision($conversationId: String!) {
          conversation(
            conversationId: $conversationId,
            includeDeletedMessages: true
          ) { revision }
        }
        """,
        {"conversationId": conversation_id},
    )
    conversation_revision = _text_field(
        _object_field(latest_conversation, "conversation"), "revision"
    )
    deleted_conversation = await gateway.execute(
        token,
        """
        mutation DeleteConversation(
          $conversationId: String!, $revision: String!
        ) {
          deleteConversation(
            conversationId: $conversationId,
            expectedRevision: $revision
          )
        }
        """,
        {
            "conversationId": conversation_id,
            "revision": conversation_revision,
        },
    )
    assert deleted_conversation.get("deleteConversation") is True

    unassigned = await gateway.execute(
        token,
        """
        mutation Unassign($userId: String!, $roleName: String!) { administration {
          unassignRoleFromUser(userId: $userId, roleName: $roleName)
         }}
        """,
        {"userId": managed_user, "roleName": managed_role},
    )
    assert (
        _object_field(unassigned, "administration").get("unassignRoleFromUser")
        is True
    )
    removed_role = await gateway.execute(
        token,
        """
        mutation DeleteRole($roleName: String!) { administration {
          deleteRole(roleName: $roleName)
         }}
        """,
        {"roleName": managed_role},
    )
    assert (
        _object_field(removed_role, "administration").get("deleteRole") is True
    )
    removed_user = await gateway.execute(
        token,
        """
        mutation DeleteUser($userId: String!) { administration {
          deleteUser(userId: $userId)
         }}
        """,
        {"userId": managed_user},
    )
    assert (
        _object_field(removed_user, "administration").get("deleteUser") is True
    )


async def exercise_gateway_authorization(scenario: GatewayScenario) -> None:
    """Runs the public GraphQL authentication, inventory and administration contracts."""
    gateway = scenario.gateway
    uploader_token = scenario.uploader_token
    await _assert_graphql_security_boundaries(gateway, uploader_token)
    await _assert_public_api_inventory(gateway, uploader_token)
    reports = await gateway.execute(
        scenario.outsider_token,
        """
        query UnavailableRuns($pipeline: String!, $run: String!) {
          history: discoveryHistory(pipelineId: $pipeline, stepId: "infer")
          recent: partitionReports(pipelineId: $pipeline, stepId: "infer")
          exact: partitionReports(pipelineId: $pipeline, stepId: "infer", runId: $run)
        }
        """,
        {"pipeline": PIPELINE_ID, "run": "a" * 64},
    )
    assert reports == {"recent": [], "exact": [], "history": []}
    await _assert_gateway_tenant_admin(
        gateway, scenario.spicedb, uploader_token
    )
    await _exercise_iam_and_conversation_api(gateway, uploader_token)
    refused = await gateway.request(
        scenario.outsider_token,
        RESERVE_UPLOAD,
        {
            "group": "default",
            "file": upload_declaration(b"probe", "e2e-record.txt"),
        },
    )
    require_staging_denial(refused.status_code, refused.content)

    # A well-formed pinned replay must still require live ingest permission.
    control = {
        "galadril_partition": {
            "pipeline": PIPELINE_ID,
            "revision": "a" * 64,
            "step": "infer",
            "request_id": "4f9a2c01-c30b-4be2-a9ef-89c27eae368c",
            "inputs": [
                {"kind": "replay", "run_id": "b" * 64, "data_digest": "c" * 64}
            ],
            "scenario": {
                "variants": [
                    {
                        "name": "alternative",
                        "changes": [{"variable": "x", "value": 2}],
                    }
                ]
            },
        }
    }
    replay = await gateway.request(
        scenario.outsider_token,
        """
        mutation StageReplay($control: String!) {
          stageScenarioReplay(groupId: "default", control: $control, targetName: "e2e-record.txt")
        }
        """,
        {"control": json.dumps(control)},
    )
    assert replay.status_code == 200
    _require_graphql_error(
        replay.content,
        path=("stageScenarioReplay",),
        message="Authorization denied",
    )


async def exercise_extension_ui_activation(
    scenario: GatewayScenario, isolated_tenant: str
) -> None:
    """Checks marketplace visibility, configuration, consent and revocation."""
    gateway = scenario.gateway
    admin = scenario.uploader_token
    capability = "signalprobe.algorithm.count"
    await scenario.spicedb.touch(
        RelationshipSpec(
            "tenant", isolated_tenant, "member", "user", UPLOADER_ID
        ),
        RelationshipSpec(
            "tenant", isolated_tenant, "administrator", "user", UPLOADER_ID
        ),
    )
    isolated_admin = authenticated_token(UPLOADER_ID, tenant_id=isolated_tenant)
    assert await scenario.spicedb.allowed(
        resource_type="tenant",
        resource_id=isolated_tenant,
        permission="manage",
        user_id=UPLOADER_ID,
    )

    def entries(data: Mapping[str, object], field: str) -> Sequence[object]:
        payload = data.get(field)
        if isinstance(payload, str):
            payload = require_json_object(
                '{"entries":' + payload + "}", field
            ).get("entries")
        return require_sequence(payload, field)

    async def catalogs(
        token: str,
    ) -> tuple[Sequence[object], dict[str, object]]:
        data = await gateway.execute(
            token, "query { extensionUi pluginMarketplace }"
        )
        (listing,) = entries(data, "pluginMarketplace")
        card = require_mapping(listing, "plugin marketplace listing")
        assert card.get("capabilityId") == capability
        assert card.get("version") == "7.2.1"
        metadata = _object_field(card, "marketplace")
        assert metadata.get("name") == "Signalprobe"
        assert metadata.get("origin") == "official"
        assert metadata.get("configurationRequired") is True
        return entries(data, "extensionUi"), card

    async def activate(
        token: str,
        state: str,
        expected: str | None = None,
        *,
        digest: str | None = None,
        parameters: Mapping[str, str | int | bool] | None = None,
    ) -> str:
        activation: dict[str, str | None] = {
            "capabilityId": capability,
            "capabilityVersion": "7.2.1",
            "state": state,
            "expectedActivationRevision": expected,
            "expectedReleaseSha256": digest,
        }
        if parameters is not None:
            activation["installationJson"] = json.dumps(parameters)
        data = await gateway.execute(
            token,
            """
            mutation Activate($input:ExecutableCapabilityActivationInput!) {
              administration {
                setExecutableCapabilityActivation(input:$input) {
                  activationRevision state
                }
              }
            }
            """,
            {"input": activation},
        )
        receipt = _object_field(
            _object_field(data, "administration"),
            "setExecutableCapabilityActivation",
        )
        assert receipt.get("state") == state
        return _text_field(receipt, "activationRevision")

    def require_activation_error(
        error: GraphQLOperationError, code: str
    ) -> None:
        assert error.status_code == 200
        (entry,) = error.errors
        assert _object_field(entry, "extensions").get("code") == code
        assert require_sequence(entry.get("path"), "GraphQL error path") == [
            "administration",
            "setExecutableCapabilityActivation",
        ]

    ui, available = await catalogs(admin)
    assert not ui
    assert available.get("state") == "available"
    assert available.get("canManage") is True
    assert available.get("revision") is None
    release_digest = _text_field(available, "releaseSha256")
    assert len(release_digest) == 64
    assert all(char in "0123456789abcdef" for char in release_digest)
    declared = _object_field(
        _object_field(available, "marketplace"), "installation"
    )
    assert declared.get("version") == 1
    assert declared.get("outputs") == ["Word count report"]

    configuration = {"batch": 2, "mode": "Daily"}

    ui, restricted = await catalogs(scenario.outsider_token)
    assert not ui
    assert restricted.get("state") == "available"
    assert restricted.get("canManage") is False
    with pytest.raises(GraphQLOperationError) as denied:
        await activate(
            scenario.outsider_token,
            "ACTIVE",
            digest=release_digest,
            parameters=configuration,
        )
    denied.value.require_forbidden(
        ("administration", "setExecutableCapabilityActivation")
    )

    with pytest.raises(GraphQLOperationError) as missing_digest:
        await activate(admin, "ACTIVE", parameters=configuration)
    require_activation_error(missing_digest.value, "BAD_USER_INPUT")
    with pytest.raises(GraphQLOperationError) as stale_release:
        await activate(
            admin,
            "ACTIVE",
            digest=hashlib.sha256(b"outdated installation fixture").hexdigest(),
            parameters=configuration,
        )
    require_activation_error(stale_release.value, "CONFLICT")
    with pytest.raises(GraphQLOperationError) as missing_configuration:
        await activate(admin, "ACTIVE", digest=release_digest)
    require_activation_error(missing_configuration.value, "BAD_USER_INPUT")
    with pytest.raises(GraphQLOperationError) as invalid_configuration:
        await activate(
            admin,
            "ACTIVE",
            digest=release_digest,
            parameters={"batch": 51, "mode": "Weekly"},
        )
    require_activation_error(invalid_configuration.value, "BAD_USER_INPUT")
    assert await catalogs(admin) == ([], available)

    revision = await activate(
        admin, "ACTIVE", digest=release_digest, parameters=configuration
    )
    ui, active = await catalogs(admin)
    assert active.get("state") == "active"
    assert active.get("revision") == revision
    assert active.get("releaseSha256") == release_digest
    assert active.get("parameters") == configuration
    (item,) = ui
    release = require_mapping(item, "active extension release")
    assert release.get("capabilityId") == capability
    assert release.get("version") == "7.2.1"
    assert release.get("revision") == revision
    frontend = _object_field(release, "frontend")
    assert frontend.get("permission") == "manage"
    (entry,) = require_sequence(frontend.get("entries"), "frontend entries")
    assert require_mapping(entry, "settings entry").get("route") == (
        "/extensions/signalprobe"
    )

    ui, restricted = await catalogs(scenario.outsider_token)
    assert not ui
    assert restricted.get("state") == "active"
    assert restricted.get("canManage") is False
    assert "parameters" not in restricted
    ui, isolated = await catalogs(isolated_admin)
    assert not ui
    assert isolated.get("state") == "available"
    assert isolated.get("revision") is None
    assert "parameters" not in isolated

    updated = {"batch": 15, "mode": "Hourly"}
    updated_revision = await activate(
        admin,
        "ACTIVE",
        revision,
        digest=release_digest,
        parameters=updated,
    )
    assert updated_revision != revision
    ui, edited = await catalogs(admin)
    assert edited.get("state") == "active"
    assert edited.get("revision") == updated_revision
    assert edited.get("parameters") == updated
    (updated_entry,) = ui
    assert (
        require_mapping(updated_entry, "updated extension release").get(
            "revision"
        )
        == updated_revision
    )

    with pytest.raises(GraphQLOperationError) as stale:
        await activate(
            admin,
            "ACTIVE",
            revision,
            digest=release_digest,
            parameters=configuration,
        )
    require_activation_error(stale.value, "CONFLICT")

    async def require_operation_denial(token: str) -> None:
        with pytest.raises(GraphQLOperationError) as rejected:
            await gateway.execute(
                token,
                """
                mutation Run($id:String!,$revision:String!,$request:JSON!) {
                  extensionOperation(
                    capabilityId:$id, version:"7.2.1", revision:$revision,
                    request:$request
                  )
                }
                """,
                {
                    "id": capability,
                    "revision": updated_revision,
                    "request": '{"operation":"inspect"}',
                },
            )
        rejected.value.require_forbidden(("extensionOperation",))

    await require_operation_denial(scenario.outsider_token)
    revoked_revision = await activate(
        admin, "REVOKED", updated_revision, digest=release_digest
    )
    assert revoked_revision != updated_revision
    ui, disabled = await catalogs(admin)
    assert not ui
    assert disabled.get("state") == "disabled"
    assert disabled.get("revision") == revoked_revision
    assert disabled.get("parameters") == updated
    await require_operation_denial(admin)


def _reviewed_archive(*, indent: int | None = None) -> bytes:
    """Reproduce the exact bytes pinned by the operator's private test approval."""
    manifest = {
        "schema_version": 1,
        "id": "private_probe",
        "version": "1.0.0",
        "capabilities": [
            {
                "id": "private_probe.algorithm.count",
                "plugin_id": "private_probe",
                "plugin_version": "1.0.0",
                "kind": "algorithm",
                "targets": ["pipeline"],
                "name": "Count",
                "description": "Count records.",
                "step_type": "algorithm",
                "parameters_schema": {"type": "object"},
            }
        ],
        "bindings": {
            "private_probe.algorithm.count": {
                "pipeline": "galadril_plugins.private_probe.factories.Count"
            }
        },
    }
    payload = io.BytesIO()
    with ZipFile(payload, mode="w") as archive:
        entry = ZipInfo("plugin.json")
        entry.create_system = 3
        archive.writestr(
            entry, json.dumps(manifest, sort_keys=True, indent=indent)
        )
    return payload.getvalue()


async def exercise_plugin_archive_import(scenario: GatewayScenario) -> None:
    """Checks that importing declarative data leaves active capabilities alone."""
    gateway = scenario.gateway
    admin = scenario.uploader_token
    outsider = scenario.outsider_token
    isolated = authenticated_token(UPLOADER_ID, tenant_id="isolated_e2e_tenant")
    catalog_query = "query { canImportPlugin extensionUi pluginMarketplace }"
    prior = await gateway.execute(admin, catalog_query)
    assert prior.get("canImportPlugin") is True
    membership = await gateway.execute(outsider, "query { canImportPlugin }")
    assert membership.get("canImportPlugin") is False

    async def upload(token: str, archive: bytes) -> dict[str, object]:
        data = await gateway.execute(
            token,
            "mutation Import($archive:String!) { importPluginArchive(archive:$archive) }",
            {"archive": base64.b64encode(archive).decode("ascii")},
        )
        receipt = data.get("importPluginArchive")
        if isinstance(receipt, str):
            return require_json_object(receipt, "plugin import receipt")
        return require_mapping(receipt, "plugin import receipt")

    async def pending(token: str) -> Sequence[object]:
        data = await gateway.execute(token, "query { pendingPluginArchives }")
        listings = data.get("pendingPluginArchives")
        if isinstance(listings, str):
            listings = require_json_object(
                '{"items":' + listings + "}", "pending plugin archives"
            ).get("items")
        return require_sequence(listings, "pending plugin archives")

    assert not await pending(admin)
    assert not await pending(isolated)
    assert not await pending(outsider)

    plugin_id = "archive-probe"
    version = "1.0.0"
    payload = io.BytesIO()
    with ZipFile(payload, mode="w") as archive:
        archive.writestr(
            "plugin.json",
            json.dumps(
                {
                    "schema_version": 1,
                    "id": plugin_id,
                    "version": version,
                    "capabilities": [],
                    "bindings": {},
                }
            ),
        )
    valid = payload.getvalue()
    with pytest.raises(GraphQLOperationError) as forbidden:
        await upload(outsider, valid)
    forbidden.value.require_forbidden(("importPluginArchive",))

    with pytest.raises(GraphQLOperationError) as invalid:
        await upload(admin, b"not-a-plugin-zip")
    assert invalid.value.status_code == 200
    (error,) = invalid.value.errors
    assert _object_field(error, "extensions").get("code") == "BAD_USER_INPUT"
    assert require_sequence(error.get("path"), "GraphQL error path") == [
        "importPluginArchive"
    ]
    pending_receipt = await upload(admin, valid)
    assert pending_receipt == {
        "pluginId": plugin_id,
        "version": version,
        "sha256": hashlib.sha256(valid).hexdigest(),
    }
    assert await gateway.execute(admin, catalog_query) == prior
    assert tuple(await pending(admin)) == (pending_receipt,)
    assert not await pending(isolated)
    assert not await pending(outsider)
    with pytest.raises(GraphQLOperationError) as spoofed:
        await gateway.execute(
            isolated,
            'query { pendingPluginArchives(tenantId:"another") }',
        )
    assert spoofed.value.status_code == 400

    # An approval applies only to the exact archive bytes and tenant.
    private = _reviewed_archive()
    verified = await upload(admin, private)
    assert verified.get("sha256") == hashlib.sha256(private).hexdigest()
    assert tuple(await pending(admin)) == (pending_receipt,)
    assert not await pending(isolated)
    assert await upload(isolated, private) == verified
    assert tuple(await pending(isolated)) == (verified,)

    different_bytes = _reviewed_archive(indent=2)
    assert hashlib.sha256(different_bytes).hexdigest() != verified.get("sha256")
    for actor in (admin, isolated):
        with pytest.raises(GraphQLOperationError) as collision:
            await upload(actor, different_bytes)
        assert collision.value.status_code == 200
        (error,) = collision.value.errors
        assert (
            _object_field(error, "extensions").get("code") == "BAD_USER_INPUT"
        )
        assert require_sequence(error.get("path"), "GraphQL error path") == [
            "importPluginArchive"
        ]
    assert tuple(await pending(admin)) == (pending_receipt,)
    assert tuple(await pending(isolated)) == (verified,)
    assert not await pending(outsider)

    for actor, owner in ((admin, True), (isolated, False)):
        data = await gateway.execute(actor, catalog_query)
        assert data.get("extensionUi") == prior.get("extensionUi")
        listings = data.get("pluginMarketplace")
        if isinstance(listings, str):
            listings = require_json_object(
                '{"items":' + listings + "}", "catalog"
            ).get("items")
        cards = {
            _text_field(card, "capabilityId"): card
            for value in require_sequence(listings, "catalog")
            if (card := require_mapping(value, "catalog listing"))
        }
        assert "signalprobe.algorithm.count" in cards
        assert ("private_probe.algorithm.count" in cards) is owner
        if owner:
            assert (
                cards["private_probe.algorithm.count"].get("state")
                == "available"
            )


async def exercise_revoked_administrator(
    scenario: GatewayScenario, administrator: str
) -> None:
    """Checks denial and the remaining member directory after live role revocation."""
    gateway = scenario.gateway
    uploader_token = authenticated_token(UPLOADER_ID)
    await revoke_fixture_admin(scenario)
    with pytest.raises(GraphQLOperationError) as denied:
        await gateway.execute(
            uploader_token,
            "query RevokedAdmin { administration { cedarPolicies { id } }}",
        )
    denied.value.require_forbidden(("administration", "cedarPolicies"))
    directory = await gateway.execute(
        uploader_token,
        "query MemberDirectory { administration { users(limit: 100) { items { userId } after } }}",
    )
    member_page = _object_field(
        _object_field(directory, "administration"), "users"
    )
    assert member_page.get("after") is None, (
        "Fixture members exceed the directory page"
    )
    members = require_sequence(member_page.get("items"), "users items")
    assert any(
        require_mapping(member, "directory member").get("userId") == UPLOADER_ID
        for member in members
    )
    assert all(
        require_mapping(member, "directory member").get("userId")
        != administrator
        for member in members
    )
