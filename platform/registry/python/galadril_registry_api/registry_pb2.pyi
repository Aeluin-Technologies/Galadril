from google.protobuf.internal import containers as _containers
from google.protobuf.internal import enum_type_wrapper as _enum_type_wrapper
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable, Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class ExecutableCapabilityState(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    EXECUTABLE_CAPABILITY_STATE_UNSPECIFIED: _ClassVar[ExecutableCapabilityState]
    EXECUTABLE_CAPABILITY_STATE_UNMANAGED: _ClassVar[ExecutableCapabilityState]
    EXECUTABLE_CAPABILITY_STATE_INACTIVE: _ClassVar[ExecutableCapabilityState]
    EXECUTABLE_CAPABILITY_STATE_ACTIVE: _ClassVar[ExecutableCapabilityState]
    EXECUTABLE_CAPABILITY_STATE_REVOKED: _ClassVar[ExecutableCapabilityState]
    EXECUTABLE_CAPABILITY_STATE_UNAPPROVED: _ClassVar[ExecutableCapabilityState]
    EXECUTABLE_CAPABILITY_STATE_RESUME: _ClassVar[ExecutableCapabilityState]

class ExecutableCapabilityKind(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    EXECUTABLE_CAPABILITY_KIND_UNSPECIFIED: _ClassVar[ExecutableCapabilityKind]
    EXECUTABLE_CAPABILITY_KIND_ALGORITHM_PROPOSAL: _ClassVar[ExecutableCapabilityKind]
    EXECUTABLE_CAPABILITY_KIND_SOURCE: _ClassVar[ExecutableCapabilityKind]
    EXECUTABLE_CAPABILITY_KIND_MCP_TOOL: _ClassVar[ExecutableCapabilityKind]
    EXECUTABLE_CAPABILITY_KIND_RESOURCE_RESOLVER: _ClassVar[ExecutableCapabilityKind]
EXECUTABLE_CAPABILITY_STATE_UNSPECIFIED: ExecutableCapabilityState
EXECUTABLE_CAPABILITY_STATE_UNMANAGED: ExecutableCapabilityState
EXECUTABLE_CAPABILITY_STATE_INACTIVE: ExecutableCapabilityState
EXECUTABLE_CAPABILITY_STATE_ACTIVE: ExecutableCapabilityState
EXECUTABLE_CAPABILITY_STATE_REVOKED: ExecutableCapabilityState
EXECUTABLE_CAPABILITY_STATE_UNAPPROVED: ExecutableCapabilityState
EXECUTABLE_CAPABILITY_STATE_RESUME: ExecutableCapabilityState
EXECUTABLE_CAPABILITY_KIND_UNSPECIFIED: ExecutableCapabilityKind
EXECUTABLE_CAPABILITY_KIND_ALGORITHM_PROPOSAL: ExecutableCapabilityKind
EXECUTABLE_CAPABILITY_KIND_SOURCE: ExecutableCapabilityKind
EXECUTABLE_CAPABILITY_KIND_MCP_TOOL: ExecutableCapabilityKind
EXECUTABLE_CAPABILITY_KIND_RESOURCE_RESOLVER: ExecutableCapabilityKind

class Tenant(_message.Message):
    __slots__ = ("tenant_id", "head_revision_id")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    HEAD_REVISION_ID_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    head_revision_id: str
    def __init__(self, tenant_id: _Optional[str] = ..., head_revision_id: _Optional[str] = ...) -> None: ...

class ListTenantsRequest(_message.Message):
    __slots__ = ("limit", "page_token")
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    PAGE_TOKEN_FIELD_NUMBER: _ClassVar[int]
    limit: int
    page_token: str
    def __init__(self, limit: _Optional[int] = ..., page_token: _Optional[str] = ...) -> None: ...

class ListTenantsResponse(_message.Message):
    __slots__ = ("tenant_ids", "next_page_token")
    TENANT_IDS_FIELD_NUMBER: _ClassVar[int]
    NEXT_PAGE_TOKEN_FIELD_NUMBER: _ClassVar[int]
    tenant_ids: _containers.RepeatedScalarFieldContainer[str]
    next_page_token: str
    def __init__(self, tenant_ids: _Optional[_Iterable[str]] = ..., next_page_token: _Optional[str] = ...) -> None: ...

class TenantValidation(_message.Message):
    __slots__ = ("tenant_id", "exists")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    EXISTS_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    exists: bool
    def __init__(self, tenant_id: _Optional[str] = ..., exists: bool = ...) -> None: ...

class ValidateTenantsRequest(_message.Message):
    __slots__ = ("tenant_ids",)
    TENANT_IDS_FIELD_NUMBER: _ClassVar[int]
    tenant_ids: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, tenant_ids: _Optional[_Iterable[str]] = ...) -> None: ...

class ValidateTenantsResponse(_message.Message):
    __slots__ = ("tenants",)
    TENANTS_FIELD_NUMBER: _ClassVar[int]
    tenants: _containers.RepeatedCompositeFieldContainer[TenantValidation]
    def __init__(self, tenants: _Optional[_Iterable[_Union[TenantValidation, _Mapping]]] = ...) -> None: ...

class GetTenantRequest(_message.Message):
    __slots__ = ("tenant_id",)
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    def __init__(self, tenant_id: _Optional[str] = ...) -> None: ...

class PutTenantRequest(_message.Message):
    __slots__ = ("tenant_id",)
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    def __init__(self, tenant_id: _Optional[str] = ...) -> None: ...

class DeleteTenantRequest(_message.Message):
    __slots__ = ("tenant_id", "confirmation_tenant_id")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    CONFIRMATION_TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    confirmation_tenant_id: str
    def __init__(self, tenant_id: _Optional[str] = ..., confirmation_tenant_id: _Optional[str] = ...) -> None: ...

class DeleteTenantResponse(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class AnalyticArtifact(_message.Message):
    __slots__ = ("artifact_id", "owner_id", "shared", "definition_json", "head_revision_id", "previous_revision_id", "updated_at_ms")
    ARTIFACT_ID_FIELD_NUMBER: _ClassVar[int]
    OWNER_ID_FIELD_NUMBER: _ClassVar[int]
    SHARED_FIELD_NUMBER: _ClassVar[int]
    DEFINITION_JSON_FIELD_NUMBER: _ClassVar[int]
    HEAD_REVISION_ID_FIELD_NUMBER: _ClassVar[int]
    PREVIOUS_REVISION_ID_FIELD_NUMBER: _ClassVar[int]
    UPDATED_AT_MS_FIELD_NUMBER: _ClassVar[int]
    artifact_id: str
    owner_id: str
    shared: bool
    definition_json: bytes
    head_revision_id: str
    previous_revision_id: str
    updated_at_ms: int
    def __init__(self, artifact_id: _Optional[str] = ..., owner_id: _Optional[str] = ..., shared: bool = ..., definition_json: _Optional[bytes] = ..., head_revision_id: _Optional[str] = ..., previous_revision_id: _Optional[str] = ..., updated_at_ms: _Optional[int] = ...) -> None: ...

class PutAnalyticArtifactRequest(_message.Message):
    __slots__ = ("tenant_id", "actor_id", "artifact_id", "definition_json", "shared", "expected_revision_id")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    ACTOR_ID_FIELD_NUMBER: _ClassVar[int]
    ARTIFACT_ID_FIELD_NUMBER: _ClassVar[int]
    DEFINITION_JSON_FIELD_NUMBER: _ClassVar[int]
    SHARED_FIELD_NUMBER: _ClassVar[int]
    EXPECTED_REVISION_ID_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    actor_id: str
    artifact_id: str
    definition_json: bytes
    shared: bool
    expected_revision_id: str
    def __init__(self, tenant_id: _Optional[str] = ..., actor_id: _Optional[str] = ..., artifact_id: _Optional[str] = ..., definition_json: _Optional[bytes] = ..., shared: bool = ..., expected_revision_id: _Optional[str] = ...) -> None: ...

class GetAnalyticArtifactRequest(_message.Message):
    __slots__ = ("tenant_id", "actor_id", "artifact_id", "revision_id")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    ACTOR_ID_FIELD_NUMBER: _ClassVar[int]
    ARTIFACT_ID_FIELD_NUMBER: _ClassVar[int]
    REVISION_ID_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    actor_id: str
    artifact_id: str
    revision_id: str
    def __init__(self, tenant_id: _Optional[str] = ..., actor_id: _Optional[str] = ..., artifact_id: _Optional[str] = ..., revision_id: _Optional[str] = ...) -> None: ...

class ListAnalyticArtifactsRequest(_message.Message):
    __slots__ = ("tenant_id", "actor_id", "limit", "after_id")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    ACTOR_ID_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    AFTER_ID_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    actor_id: str
    limit: int
    after_id: str
    def __init__(self, tenant_id: _Optional[str] = ..., actor_id: _Optional[str] = ..., limit: _Optional[int] = ..., after_id: _Optional[str] = ...) -> None: ...

class ListAnalyticArtifactsResponse(_message.Message):
    __slots__ = ("artifacts", "next_after_id")
    ARTIFACTS_FIELD_NUMBER: _ClassVar[int]
    NEXT_AFTER_ID_FIELD_NUMBER: _ClassVar[int]
    artifacts: _containers.RepeatedCompositeFieldContainer[AnalyticArtifact]
    next_after_id: str
    def __init__(self, artifacts: _Optional[_Iterable[_Union[AnalyticArtifact, _Mapping]]] = ..., next_after_id: _Optional[str] = ...) -> None: ...

class Pipeline(_message.Message):
    __slots__ = ("pipeline_id", "name", "owner_id", "head_revision_id", "published_revision_id", "definition_json", "author_id", "message", "created_at_ms", "updated_at_ms", "deleted_at_ms", "previous_revision_id", "authoring_json")
    PIPELINE_ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    OWNER_ID_FIELD_NUMBER: _ClassVar[int]
    HEAD_REVISION_ID_FIELD_NUMBER: _ClassVar[int]
    PUBLISHED_REVISION_ID_FIELD_NUMBER: _ClassVar[int]
    DEFINITION_JSON_FIELD_NUMBER: _ClassVar[int]
    AUTHOR_ID_FIELD_NUMBER: _ClassVar[int]
    MESSAGE_FIELD_NUMBER: _ClassVar[int]
    CREATED_AT_MS_FIELD_NUMBER: _ClassVar[int]
    UPDATED_AT_MS_FIELD_NUMBER: _ClassVar[int]
    DELETED_AT_MS_FIELD_NUMBER: _ClassVar[int]
    PREVIOUS_REVISION_ID_FIELD_NUMBER: _ClassVar[int]
    AUTHORING_JSON_FIELD_NUMBER: _ClassVar[int]
    pipeline_id: str
    name: str
    owner_id: str
    head_revision_id: str
    published_revision_id: str
    definition_json: bytes
    author_id: str
    message: str
    created_at_ms: int
    updated_at_ms: int
    deleted_at_ms: int
    previous_revision_id: str
    authoring_json: bytes
    def __init__(self, pipeline_id: _Optional[str] = ..., name: _Optional[str] = ..., owner_id: _Optional[str] = ..., head_revision_id: _Optional[str] = ..., published_revision_id: _Optional[str] = ..., definition_json: _Optional[bytes] = ..., author_id: _Optional[str] = ..., message: _Optional[str] = ..., created_at_ms: _Optional[int] = ..., updated_at_ms: _Optional[int] = ..., deleted_at_ms: _Optional[int] = ..., previous_revision_id: _Optional[str] = ..., authoring_json: _Optional[bytes] = ...) -> None: ...

class PutPipelineRequest(_message.Message):
    __slots__ = ("tenant_id", "pipeline_id", "name", "owner_id", "definition_json", "author_id", "message", "expected_revision_id", "create_only", "authoring_command_json")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    PIPELINE_ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    OWNER_ID_FIELD_NUMBER: _ClassVar[int]
    DEFINITION_JSON_FIELD_NUMBER: _ClassVar[int]
    AUTHOR_ID_FIELD_NUMBER: _ClassVar[int]
    MESSAGE_FIELD_NUMBER: _ClassVar[int]
    EXPECTED_REVISION_ID_FIELD_NUMBER: _ClassVar[int]
    CREATE_ONLY_FIELD_NUMBER: _ClassVar[int]
    AUTHORING_COMMAND_JSON_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    pipeline_id: str
    name: str
    owner_id: str
    definition_json: bytes
    author_id: str
    message: str
    expected_revision_id: str
    create_only: bool
    authoring_command_json: bytes
    def __init__(self, tenant_id: _Optional[str] = ..., pipeline_id: _Optional[str] = ..., name: _Optional[str] = ..., owner_id: _Optional[str] = ..., definition_json: _Optional[bytes] = ..., author_id: _Optional[str] = ..., message: _Optional[str] = ..., expected_revision_id: _Optional[str] = ..., create_only: bool = ..., authoring_command_json: _Optional[bytes] = ...) -> None: ...

class GetPipelineRequest(_message.Message):
    __slots__ = ("tenant_id", "pipeline_id", "revision_id")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    PIPELINE_ID_FIELD_NUMBER: _ClassVar[int]
    REVISION_ID_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    pipeline_id: str
    revision_id: str
    def __init__(self, tenant_id: _Optional[str] = ..., pipeline_id: _Optional[str] = ..., revision_id: _Optional[str] = ...) -> None: ...

class ListPipelinesRequest(_message.Message):
    __slots__ = ("tenant_id", "limit")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    limit: int
    def __init__(self, tenant_id: _Optional[str] = ..., limit: _Optional[int] = ...) -> None: ...

class ListPublishedPipelinesRequest(_message.Message):
    __slots__ = ("tenant_id", "limit")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    limit: int
    def __init__(self, tenant_id: _Optional[str] = ..., limit: _Optional[int] = ...) -> None: ...

class ListPipelinesResponse(_message.Message):
    __slots__ = ("pipelines",)
    PIPELINES_FIELD_NUMBER: _ClassVar[int]
    pipelines: _containers.RepeatedCompositeFieldContainer[Pipeline]
    def __init__(self, pipelines: _Optional[_Iterable[_Union[Pipeline, _Mapping]]] = ...) -> None: ...

class PublishPipelineRequest(_message.Message):
    __slots__ = ("tenant_id", "pipeline_id", "revision_id")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    PIPELINE_ID_FIELD_NUMBER: _ClassVar[int]
    REVISION_ID_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    pipeline_id: str
    revision_id: str
    def __init__(self, tenant_id: _Optional[str] = ..., pipeline_id: _Optional[str] = ..., revision_id: _Optional[str] = ...) -> None: ...

class DeletePipelineRequest(_message.Message):
    __slots__ = ("tenant_id", "pipeline_id", "expected_revision_id")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    PIPELINE_ID_FIELD_NUMBER: _ClassVar[int]
    EXPECTED_REVISION_ID_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    pipeline_id: str
    expected_revision_id: str
    def __init__(self, tenant_id: _Optional[str] = ..., pipeline_id: _Optional[str] = ..., expected_revision_id: _Optional[str] = ...) -> None: ...

class DeletePipelineResponse(_message.Message):
    __slots__ = ("revision_id",)
    REVISION_ID_FIELD_NUMBER: _ClassVar[int]
    revision_id: str
    def __init__(self, revision_id: _Optional[str] = ...) -> None: ...

class GetRuntimePipelineRequest(_message.Message):
    __slots__ = ("tenant_id", "pipeline_id", "revision_id")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    PIPELINE_ID_FIELD_NUMBER: _ClassVar[int]
    REVISION_ID_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    pipeline_id: str
    revision_id: str
    def __init__(self, tenant_id: _Optional[str] = ..., pipeline_id: _Optional[str] = ..., revision_id: _Optional[str] = ...) -> None: ...

class GolFile(_message.Message):
    __slots__ = ("path", "text")
    PATH_FIELD_NUMBER: _ClassVar[int]
    TEXT_FIELD_NUMBER: _ClassVar[int]
    path: str
    text: str
    def __init__(self, path: _Optional[str] = ..., text: _Optional[str] = ...) -> None: ...

class GolDiagnostic(_message.Message):
    __slots__ = ("code", "message", "path", "start", "end", "severity")
    CODE_FIELD_NUMBER: _ClassVar[int]
    MESSAGE_FIELD_NUMBER: _ClassVar[int]
    PATH_FIELD_NUMBER: _ClassVar[int]
    START_FIELD_NUMBER: _ClassVar[int]
    END_FIELD_NUMBER: _ClassVar[int]
    SEVERITY_FIELD_NUMBER: _ClassVar[int]
    code: str
    message: str
    path: str
    start: int
    end: int
    severity: str
    def __init__(self, code: _Optional[str] = ..., message: _Optional[str] = ..., path: _Optional[str] = ..., start: _Optional[int] = ..., end: _Optional[int] = ..., severity: _Optional[str] = ...) -> None: ...

class GolDependency(_message.Message):
    __slots__ = ("ontology_id", "generation", "source_revision")
    ONTOLOGY_ID_FIELD_NUMBER: _ClassVar[int]
    GENERATION_FIELD_NUMBER: _ClassVar[int]
    SOURCE_REVISION_FIELD_NUMBER: _ClassVar[int]
    ontology_id: str
    generation: str
    source_revision: str
    def __init__(self, ontology_id: _Optional[str] = ..., generation: _Optional[str] = ..., source_revision: _Optional[str] = ...) -> None: ...

class GolPackageOrigin(_message.Message):
    __slots__ = ("plugin_id", "plugin_version", "package_version")
    PLUGIN_ID_FIELD_NUMBER: _ClassVar[int]
    PLUGIN_VERSION_FIELD_NUMBER: _ClassVar[int]
    PACKAGE_VERSION_FIELD_NUMBER: _ClassVar[int]
    plugin_id: str
    plugin_version: str
    package_version: str
    def __init__(self, plugin_id: _Optional[str] = ..., plugin_version: _Optional[str] = ..., package_version: _Optional[str] = ...) -> None: ...

class GolSummary(_message.Message):
    __slots__ = ("ontology_id", "display_name", "source_revision", "active_generation", "active_source_revision", "status", "origin")
    ONTOLOGY_ID_FIELD_NUMBER: _ClassVar[int]
    DISPLAY_NAME_FIELD_NUMBER: _ClassVar[int]
    SOURCE_REVISION_FIELD_NUMBER: _ClassVar[int]
    ACTIVE_GENERATION_FIELD_NUMBER: _ClassVar[int]
    ACTIVE_SOURCE_REVISION_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    ORIGIN_FIELD_NUMBER: _ClassVar[int]
    ontology_id: str
    display_name: str
    source_revision: str
    active_generation: str
    active_source_revision: str
    status: str
    origin: GolPackageOrigin
    def __init__(self, ontology_id: _Optional[str] = ..., display_name: _Optional[str] = ..., source_revision: _Optional[str] = ..., active_generation: _Optional[str] = ..., active_source_revision: _Optional[str] = ..., status: _Optional[str] = ..., origin: _Optional[_Union[GolPackageOrigin, _Mapping]] = ...) -> None: ...

class GolWorkspace(_message.Message):
    __slots__ = ("summary", "files", "diagnostics", "dependencies")
    SUMMARY_FIELD_NUMBER: _ClassVar[int]
    FILES_FIELD_NUMBER: _ClassVar[int]
    DIAGNOSTICS_FIELD_NUMBER: _ClassVar[int]
    DEPENDENCIES_FIELD_NUMBER: _ClassVar[int]
    summary: GolSummary
    files: _containers.RepeatedCompositeFieldContainer[GolFile]
    diagnostics: _containers.RepeatedCompositeFieldContainer[GolDiagnostic]
    dependencies: _containers.RepeatedCompositeFieldContainer[GolDependency]
    def __init__(self, summary: _Optional[_Union[GolSummary, _Mapping]] = ..., files: _Optional[_Iterable[_Union[GolFile, _Mapping]]] = ..., diagnostics: _Optional[_Iterable[_Union[GolDiagnostic, _Mapping]]] = ..., dependencies: _Optional[_Iterable[_Union[GolDependency, _Mapping]]] = ...) -> None: ...

class GolValidation(_message.Message):
    __slots__ = ("ontology_id", "source_revision", "status", "diagnostics", "dependencies")
    ONTOLOGY_ID_FIELD_NUMBER: _ClassVar[int]
    SOURCE_REVISION_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    DIAGNOSTICS_FIELD_NUMBER: _ClassVar[int]
    DEPENDENCIES_FIELD_NUMBER: _ClassVar[int]
    ontology_id: str
    source_revision: str
    status: str
    diagnostics: _containers.RepeatedCompositeFieldContainer[GolDiagnostic]
    dependencies: _containers.RepeatedCompositeFieldContainer[GolDependency]
    def __init__(self, ontology_id: _Optional[str] = ..., source_revision: _Optional[str] = ..., status: _Optional[str] = ..., diagnostics: _Optional[_Iterable[_Union[GolDiagnostic, _Mapping]]] = ..., dependencies: _Optional[_Iterable[_Union[GolDependency, _Mapping]]] = ...) -> None: ...

class GolPublication(_message.Message):
    __slots__ = ("ontology_id", "source_revision", "generation")
    ONTOLOGY_ID_FIELD_NUMBER: _ClassVar[int]
    SOURCE_REVISION_FIELD_NUMBER: _ClassVar[int]
    GENERATION_FIELD_NUMBER: _ClassVar[int]
    ontology_id: str
    source_revision: str
    generation: str
    def __init__(self, ontology_id: _Optional[str] = ..., source_revision: _Optional[str] = ..., generation: _Optional[str] = ...) -> None: ...

class SaveGolOntologyRequest(_message.Message):
    __slots__ = ("tenant_id", "ontology_id", "display_name", "files", "author", "expected_revision", "origin")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    ONTOLOGY_ID_FIELD_NUMBER: _ClassVar[int]
    DISPLAY_NAME_FIELD_NUMBER: _ClassVar[int]
    FILES_FIELD_NUMBER: _ClassVar[int]
    AUTHOR_FIELD_NUMBER: _ClassVar[int]
    EXPECTED_REVISION_FIELD_NUMBER: _ClassVar[int]
    ORIGIN_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    ontology_id: str
    display_name: str
    files: _containers.RepeatedCompositeFieldContainer[GolFile]
    author: str
    expected_revision: str
    origin: GolPackageOrigin
    def __init__(self, tenant_id: _Optional[str] = ..., ontology_id: _Optional[str] = ..., display_name: _Optional[str] = ..., files: _Optional[_Iterable[_Union[GolFile, _Mapping]]] = ..., author: _Optional[str] = ..., expected_revision: _Optional[str] = ..., origin: _Optional[_Union[GolPackageOrigin, _Mapping]] = ...) -> None: ...

class GetGolWorkspaceRequest(_message.Message):
    __slots__ = ("tenant_id", "ontology_id", "source_revision")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    ONTOLOGY_ID_FIELD_NUMBER: _ClassVar[int]
    SOURCE_REVISION_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    ontology_id: str
    source_revision: str
    def __init__(self, tenant_id: _Optional[str] = ..., ontology_id: _Optional[str] = ..., source_revision: _Optional[str] = ...) -> None: ...

class ValidateGolOntologyRequest(_message.Message):
    __slots__ = ("tenant_id", "ontology_id", "source_revision", "plan_pin", "approved_owners")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    ONTOLOGY_ID_FIELD_NUMBER: _ClassVar[int]
    SOURCE_REVISION_FIELD_NUMBER: _ClassVar[int]
    PLAN_PIN_FIELD_NUMBER: _ClassVar[int]
    APPROVED_OWNERS_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    ontology_id: str
    source_revision: str
    plan_pin: str
    approved_owners: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, tenant_id: _Optional[str] = ..., ontology_id: _Optional[str] = ..., source_revision: _Optional[str] = ..., plan_pin: _Optional[str] = ..., approved_owners: _Optional[_Iterable[str]] = ...) -> None: ...

class PublishGolOntologyRequest(_message.Message):
    __slots__ = ("tenant_id", "ontology_id", "source_revision", "expected_generation", "author_id", "plan_pin", "approved_owners")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    ONTOLOGY_ID_FIELD_NUMBER: _ClassVar[int]
    SOURCE_REVISION_FIELD_NUMBER: _ClassVar[int]
    EXPECTED_GENERATION_FIELD_NUMBER: _ClassVar[int]
    AUTHOR_ID_FIELD_NUMBER: _ClassVar[int]
    PLAN_PIN_FIELD_NUMBER: _ClassVar[int]
    APPROVED_OWNERS_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    ontology_id: str
    source_revision: str
    expected_generation: str
    author_id: str
    plan_pin: str
    approved_owners: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, tenant_id: _Optional[str] = ..., ontology_id: _Optional[str] = ..., source_revision: _Optional[str] = ..., expected_generation: _Optional[str] = ..., author_id: _Optional[str] = ..., plan_pin: _Optional[str] = ..., approved_owners: _Optional[_Iterable[str]] = ...) -> None: ...

class PreviewGolDependenciesRequest(_message.Message):
    __slots__ = ("tenant_id", "ontology_id", "source_revision", "approved_owners")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    ONTOLOGY_ID_FIELD_NUMBER: _ClassVar[int]
    SOURCE_REVISION_FIELD_NUMBER: _ClassVar[int]
    APPROVED_OWNERS_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    ontology_id: str
    source_revision: str
    approved_owners: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, tenant_id: _Optional[str] = ..., ontology_id: _Optional[str] = ..., source_revision: _Optional[str] = ..., approved_owners: _Optional[_Iterable[str]] = ...) -> None: ...

class GolDependencyPreview(_message.Message):
    __slots__ = ("required_owners", "plan_pin", "dependencies")
    REQUIRED_OWNERS_FIELD_NUMBER: _ClassVar[int]
    PLAN_PIN_FIELD_NUMBER: _ClassVar[int]
    DEPENDENCIES_FIELD_NUMBER: _ClassVar[int]
    required_owners: _containers.RepeatedScalarFieldContainer[str]
    plan_pin: str
    dependencies: _containers.RepeatedCompositeFieldContainer[GolDependency]
    def __init__(self, required_owners: _Optional[_Iterable[str]] = ..., plan_pin: _Optional[str] = ..., dependencies: _Optional[_Iterable[_Union[GolDependency, _Mapping]]] = ...) -> None: ...

class DeleteGolOntologyRequest(_message.Message):
    __slots__ = ("tenant_id", "ontology_id", "expected_revision", "author")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    ONTOLOGY_ID_FIELD_NUMBER: _ClassVar[int]
    EXPECTED_REVISION_FIELD_NUMBER: _ClassVar[int]
    AUTHOR_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    ontology_id: str
    expected_revision: str
    author: str
    def __init__(self, tenant_id: _Optional[str] = ..., ontology_id: _Optional[str] = ..., expected_revision: _Optional[str] = ..., author: _Optional[str] = ...) -> None: ...

class DeleteGolOntologyResponse(_message.Message):
    __slots__ = ("revision",)
    REVISION_FIELD_NUMBER: _ClassVar[int]
    revision: str
    def __init__(self, revision: _Optional[str] = ...) -> None: ...

class ListGolOntologiesRequest(_message.Message):
    __slots__ = ("tenant_id", "limit")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    limit: int
    def __init__(self, tenant_id: _Optional[str] = ..., limit: _Optional[int] = ...) -> None: ...

class ListGolOntologiesResponse(_message.Message):
    __slots__ = ("ontologies",)
    ONTOLOGIES_FIELD_NUMBER: _ClassVar[int]
    ontologies: _containers.RepeatedCompositeFieldContainer[GolSummary]
    def __init__(self, ontologies: _Optional[_Iterable[_Union[GolSummary, _Mapping]]] = ...) -> None: ...

class GolBinding(_message.Message):
    __slots__ = ("pipeline_id", "block_id", "ontology_id", "generation", "source_revision", "symbols", "updated_at_ms", "head_revision_id", "resource_resolver", "projection_version", "projection_publication_sha256")
    PIPELINE_ID_FIELD_NUMBER: _ClassVar[int]
    BLOCK_ID_FIELD_NUMBER: _ClassVar[int]
    ONTOLOGY_ID_FIELD_NUMBER: _ClassVar[int]
    GENERATION_FIELD_NUMBER: _ClassVar[int]
    SOURCE_REVISION_FIELD_NUMBER: _ClassVar[int]
    SYMBOLS_FIELD_NUMBER: _ClassVar[int]
    UPDATED_AT_MS_FIELD_NUMBER: _ClassVar[int]
    HEAD_REVISION_ID_FIELD_NUMBER: _ClassVar[int]
    RESOURCE_RESOLVER_FIELD_NUMBER: _ClassVar[int]
    PROJECTION_VERSION_FIELD_NUMBER: _ClassVar[int]
    PROJECTION_PUBLICATION_SHA256_FIELD_NUMBER: _ClassVar[int]
    pipeline_id: str
    block_id: str
    ontology_id: str
    generation: str
    source_revision: str
    symbols: _containers.RepeatedScalarFieldContainer[str]
    updated_at_ms: int
    head_revision_id: str
    resource_resolver: PublishedResourceResolver
    projection_version: int
    projection_publication_sha256: str
    def __init__(self, pipeline_id: _Optional[str] = ..., block_id: _Optional[str] = ..., ontology_id: _Optional[str] = ..., generation: _Optional[str] = ..., source_revision: _Optional[str] = ..., symbols: _Optional[_Iterable[str]] = ..., updated_at_ms: _Optional[int] = ..., head_revision_id: _Optional[str] = ..., resource_resolver: _Optional[_Union[PublishedResourceResolver, _Mapping]] = ..., projection_version: _Optional[int] = ..., projection_publication_sha256: _Optional[str] = ...) -> None: ...

class PublishedResourceResolver(_message.Message):
    __slots__ = ("tenant_id", "pipeline_id", "pipeline_revision_id", "block_id", "capability_id", "capability_version", "activation_revision", "publication_sha256", "release")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    PIPELINE_ID_FIELD_NUMBER: _ClassVar[int]
    PIPELINE_REVISION_ID_FIELD_NUMBER: _ClassVar[int]
    BLOCK_ID_FIELD_NUMBER: _ClassVar[int]
    CAPABILITY_ID_FIELD_NUMBER: _ClassVar[int]
    CAPABILITY_VERSION_FIELD_NUMBER: _ClassVar[int]
    ACTIVATION_REVISION_FIELD_NUMBER: _ClassVar[int]
    PUBLICATION_SHA256_FIELD_NUMBER: _ClassVar[int]
    RELEASE_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    pipeline_id: str
    pipeline_revision_id: str
    block_id: str
    capability_id: str
    capability_version: str
    activation_revision: str
    publication_sha256: str
    release: ResourceResolverBinding
    def __init__(self, tenant_id: _Optional[str] = ..., pipeline_id: _Optional[str] = ..., pipeline_revision_id: _Optional[str] = ..., block_id: _Optional[str] = ..., capability_id: _Optional[str] = ..., capability_version: _Optional[str] = ..., activation_revision: _Optional[str] = ..., publication_sha256: _Optional[str] = ..., release: _Optional[_Union[ResourceResolverBinding, _Mapping]] = ...) -> None: ...

class PutBindingRequest(_message.Message):
    __slots__ = ("tenant_id", "binding", "expected_revision_id")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    BINDING_FIELD_NUMBER: _ClassVar[int]
    EXPECTED_REVISION_ID_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    binding: GolBinding
    expected_revision_id: str
    def __init__(self, tenant_id: _Optional[str] = ..., binding: _Optional[_Union[GolBinding, _Mapping]] = ..., expected_revision_id: _Optional[str] = ...) -> None: ...

class ListBindingsRequest(_message.Message):
    __slots__ = ("tenant_id", "pipeline_id", "limit", "revision_id")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    PIPELINE_ID_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    REVISION_ID_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    pipeline_id: str
    limit: int
    revision_id: str
    def __init__(self, tenant_id: _Optional[str] = ..., pipeline_id: _Optional[str] = ..., limit: _Optional[int] = ..., revision_id: _Optional[str] = ...) -> None: ...

class ListBindingsResponse(_message.Message):
    __slots__ = ("bindings",)
    BINDINGS_FIELD_NUMBER: _ClassVar[int]
    bindings: _containers.RepeatedCompositeFieldContainer[GolBinding]
    def __init__(self, bindings: _Optional[_Iterable[_Union[GolBinding, _Mapping]]] = ...) -> None: ...

class GetGolBindingRequest(_message.Message):
    __slots__ = ("tenant_id", "pipeline_id", "pipeline_revision_id", "block_id")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    PIPELINE_ID_FIELD_NUMBER: _ClassVar[int]
    PIPELINE_REVISION_ID_FIELD_NUMBER: _ClassVar[int]
    BLOCK_ID_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    pipeline_id: str
    pipeline_revision_id: str
    block_id: str
    def __init__(self, tenant_id: _Optional[str] = ..., pipeline_id: _Optional[str] = ..., pipeline_revision_id: _Optional[str] = ..., block_id: _Optional[str] = ...) -> None: ...

class AlgorithmProposalBinding(_message.Message):
    __slots__ = ("artifact_sha256", "projection_version", "input_path", "output_key")
    ARTIFACT_SHA256_FIELD_NUMBER: _ClassVar[int]
    PROJECTION_VERSION_FIELD_NUMBER: _ClassVar[int]
    INPUT_PATH_FIELD_NUMBER: _ClassVar[int]
    OUTPUT_KEY_FIELD_NUMBER: _ClassVar[int]
    artifact_sha256: str
    projection_version: int
    input_path: str
    output_key: str
    def __init__(self, artifact_sha256: _Optional[str] = ..., projection_version: _Optional[int] = ..., input_path: _Optional[str] = ..., output_key: _Optional[str] = ...) -> None: ...

class SourceReleaseBinding(_message.Message):
    __slots__ = ("artifact_sha256", "schema_path", "parser", "source_kind", "schema_fullname", "schema_sha256")
    ARTIFACT_SHA256_FIELD_NUMBER: _ClassVar[int]
    SCHEMA_PATH_FIELD_NUMBER: _ClassVar[int]
    PARSER_FIELD_NUMBER: _ClassVar[int]
    SOURCE_KIND_FIELD_NUMBER: _ClassVar[int]
    SCHEMA_FULLNAME_FIELD_NUMBER: _ClassVar[int]
    SCHEMA_SHA256_FIELD_NUMBER: _ClassVar[int]
    artifact_sha256: str
    schema_path: str
    parser: str
    source_kind: str
    schema_fullname: str
    schema_sha256: str
    def __init__(self, artifact_sha256: _Optional[str] = ..., schema_path: _Optional[str] = ..., parser: _Optional[str] = ..., source_kind: _Optional[str] = ..., schema_fullname: _Optional[str] = ..., schema_sha256: _Optional[str] = ...) -> None: ...

class McpToolBinding(_message.Message):
    __slots__ = ("artifact_sha256", "workload_alias", "audience", "required_scopes", "tools")
    ARTIFACT_SHA256_FIELD_NUMBER: _ClassVar[int]
    WORKLOAD_ALIAS_FIELD_NUMBER: _ClassVar[int]
    AUDIENCE_FIELD_NUMBER: _ClassVar[int]
    REQUIRED_SCOPES_FIELD_NUMBER: _ClassVar[int]
    TOOLS_FIELD_NUMBER: _ClassVar[int]
    artifact_sha256: str
    workload_alias: str
    audience: str
    required_scopes: _containers.RepeatedScalarFieldContainer[str]
    tools: _containers.RepeatedCompositeFieldContainer[McpToolContract]
    def __init__(self, artifact_sha256: _Optional[str] = ..., workload_alias: _Optional[str] = ..., audience: _Optional[str] = ..., required_scopes: _Optional[_Iterable[str]] = ..., tools: _Optional[_Iterable[_Union[McpToolContract, _Mapping]]] = ...) -> None: ...

class McpToolContract(_message.Message):
    __slots__ = ("name", "description", "input_schema_json", "output_schema_json")
    NAME_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    INPUT_SCHEMA_JSON_FIELD_NUMBER: _ClassVar[int]
    OUTPUT_SCHEMA_JSON_FIELD_NUMBER: _ClassVar[int]
    name: str
    description: str
    input_schema_json: bytes
    output_schema_json: bytes
    def __init__(self, name: _Optional[str] = ..., description: _Optional[str] = ..., input_schema_json: _Optional[bytes] = ..., output_schema_json: _Optional[bytes] = ...) -> None: ...

class ResourceResolverBinding(_message.Message):
    __slots__ = ("artifact_sha256", "workload_alias", "transfer_symbol", "projection_version")
    ARTIFACT_SHA256_FIELD_NUMBER: _ClassVar[int]
    WORKLOAD_ALIAS_FIELD_NUMBER: _ClassVar[int]
    TRANSFER_SYMBOL_FIELD_NUMBER: _ClassVar[int]
    PROJECTION_VERSION_FIELD_NUMBER: _ClassVar[int]
    artifact_sha256: str
    workload_alias: str
    transfer_symbol: str
    projection_version: int
    def __init__(self, artifact_sha256: _Optional[str] = ..., workload_alias: _Optional[str] = ..., transfer_symbol: _Optional[str] = ..., projection_version: _Optional[int] = ...) -> None: ...

class ExecutableCapabilityRelease(_message.Message):
    __slots__ = ("capability_id", "capability_version", "algorithm_proposal", "source", "mcp_tool", "resource_resolver", "frontend_json")
    CAPABILITY_ID_FIELD_NUMBER: _ClassVar[int]
    CAPABILITY_VERSION_FIELD_NUMBER: _ClassVar[int]
    ALGORITHM_PROPOSAL_FIELD_NUMBER: _ClassVar[int]
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    MCP_TOOL_FIELD_NUMBER: _ClassVar[int]
    RESOURCE_RESOLVER_FIELD_NUMBER: _ClassVar[int]
    FRONTEND_JSON_FIELD_NUMBER: _ClassVar[int]
    capability_id: str
    capability_version: str
    algorithm_proposal: AlgorithmProposalBinding
    source: SourceReleaseBinding
    mcp_tool: McpToolBinding
    resource_resolver: ResourceResolverBinding
    frontend_json: str
    def __init__(self, capability_id: _Optional[str] = ..., capability_version: _Optional[str] = ..., algorithm_proposal: _Optional[_Union[AlgorithmProposalBinding, _Mapping]] = ..., source: _Optional[_Union[SourceReleaseBinding, _Mapping]] = ..., mcp_tool: _Optional[_Union[McpToolBinding, _Mapping]] = ..., resource_resolver: _Optional[_Union[ResourceResolverBinding, _Mapping]] = ..., frontend_json: _Optional[str] = ...) -> None: ...

class ExecutableCapabilityResolution(_message.Message):
    __slots__ = ("capability_id", "capability_version", "state", "release", "activation_revision", "kind", "marketplace_json", "installation_json", "release_sha256", "installation_id", "installation_version", "ontology_generation")
    CAPABILITY_ID_FIELD_NUMBER: _ClassVar[int]
    CAPABILITY_VERSION_FIELD_NUMBER: _ClassVar[int]
    STATE_FIELD_NUMBER: _ClassVar[int]
    RELEASE_FIELD_NUMBER: _ClassVar[int]
    ACTIVATION_REVISION_FIELD_NUMBER: _ClassVar[int]
    KIND_FIELD_NUMBER: _ClassVar[int]
    MARKETPLACE_JSON_FIELD_NUMBER: _ClassVar[int]
    INSTALLATION_JSON_FIELD_NUMBER: _ClassVar[int]
    RELEASE_SHA256_FIELD_NUMBER: _ClassVar[int]
    INSTALLATION_ID_FIELD_NUMBER: _ClassVar[int]
    INSTALLATION_VERSION_FIELD_NUMBER: _ClassVar[int]
    ONTOLOGY_GENERATION_FIELD_NUMBER: _ClassVar[int]
    capability_id: str
    capability_version: str
    state: ExecutableCapabilityState
    release: ExecutableCapabilityRelease
    activation_revision: str
    kind: ExecutableCapabilityKind
    marketplace_json: str
    installation_json: str
    release_sha256: str
    installation_id: str
    installation_version: str
    ontology_generation: str
    def __init__(self, capability_id: _Optional[str] = ..., capability_version: _Optional[str] = ..., state: _Optional[_Union[ExecutableCapabilityState, str]] = ..., release: _Optional[_Union[ExecutableCapabilityRelease, _Mapping]] = ..., activation_revision: _Optional[str] = ..., kind: _Optional[_Union[ExecutableCapabilityKind, str]] = ..., marketplace_json: _Optional[str] = ..., installation_json: _Optional[str] = ..., release_sha256: _Optional[str] = ..., installation_id: _Optional[str] = ..., installation_version: _Optional[str] = ..., ontology_generation: _Optional[str] = ...) -> None: ...

class ListEmbeddingProfilesRequest(_message.Message):
    __slots__ = ("tenant_id",)
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    def __init__(self, tenant_id: _Optional[str] = ...) -> None: ...

class ListEmbeddingProfilesResponse(_message.Message):
    __slots__ = ("tenant_id", "profiles_json", "operator_catalog")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    PROFILES_JSON_FIELD_NUMBER: _ClassVar[int]
    OPERATOR_CATALOG_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    profiles_json: _containers.RepeatedScalarFieldContainer[bytes]
    operator_catalog: bool
    def __init__(self, tenant_id: _Optional[str] = ..., profiles_json: _Optional[_Iterable[bytes]] = ..., operator_catalog: bool = ...) -> None: ...

class ListExecutableCapabilitiesRequest(_message.Message):
    __slots__ = ("tenant_id", "limit", "page_token")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    PAGE_TOKEN_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    limit: int
    page_token: str
    def __init__(self, tenant_id: _Optional[str] = ..., limit: _Optional[int] = ..., page_token: _Optional[str] = ...) -> None: ...

class ListExecutableCapabilitiesResponse(_message.Message):
    __slots__ = ("capabilities", "next_page_token", "pending_archives")
    CAPABILITIES_FIELD_NUMBER: _ClassVar[int]
    NEXT_PAGE_TOKEN_FIELD_NUMBER: _ClassVar[int]
    PENDING_ARCHIVES_FIELD_NUMBER: _ClassVar[int]
    capabilities: _containers.RepeatedCompositeFieldContainer[ExecutableCapabilityResolution]
    next_page_token: str
    pending_archives: _containers.RepeatedCompositeFieldContainer[PluginArchiveReceipt]
    def __init__(self, capabilities: _Optional[_Iterable[_Union[ExecutableCapabilityResolution, _Mapping]]] = ..., next_page_token: _Optional[str] = ..., pending_archives: _Optional[_Iterable[_Union[PluginArchiveReceipt, _Mapping]]] = ...) -> None: ...

class ResolveExecutableCapabilityRequest(_message.Message):
    __slots__ = ("tenant_id", "capability_id", "capability_version")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    CAPABILITY_ID_FIELD_NUMBER: _ClassVar[int]
    CAPABILITY_VERSION_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    capability_id: str
    capability_version: str
    def __init__(self, tenant_id: _Optional[str] = ..., capability_id: _Optional[str] = ..., capability_version: _Optional[str] = ...) -> None: ...

class SetExecutableCapabilityActivationRequest(_message.Message):
    __slots__ = ("tenant_id", "capability_id", "capability_version", "desired_state", "expected_activation_revision", "actor_id", "installation_json", "replaces_version", "replaces_revision", "expected_release_sha256")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    CAPABILITY_ID_FIELD_NUMBER: _ClassVar[int]
    CAPABILITY_VERSION_FIELD_NUMBER: _ClassVar[int]
    DESIRED_STATE_FIELD_NUMBER: _ClassVar[int]
    EXPECTED_ACTIVATION_REVISION_FIELD_NUMBER: _ClassVar[int]
    ACTOR_ID_FIELD_NUMBER: _ClassVar[int]
    INSTALLATION_JSON_FIELD_NUMBER: _ClassVar[int]
    REPLACES_VERSION_FIELD_NUMBER: _ClassVar[int]
    REPLACES_REVISION_FIELD_NUMBER: _ClassVar[int]
    EXPECTED_RELEASE_SHA256_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    capability_id: str
    capability_version: str
    desired_state: ExecutableCapabilityState
    expected_activation_revision: str
    actor_id: str
    installation_json: str
    replaces_version: str
    replaces_revision: str
    expected_release_sha256: str
    def __init__(self, tenant_id: _Optional[str] = ..., capability_id: _Optional[str] = ..., capability_version: _Optional[str] = ..., desired_state: _Optional[_Union[ExecutableCapabilityState, str]] = ..., expected_activation_revision: _Optional[str] = ..., actor_id: _Optional[str] = ..., installation_json: _Optional[str] = ..., replaces_version: _Optional[str] = ..., replaces_revision: _Optional[str] = ..., expected_release_sha256: _Optional[str] = ...) -> None: ...

class ImportPluginArchiveRequest(_message.Message):
    __slots__ = ("tenant_id", "actor_id", "archive")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    ACTOR_ID_FIELD_NUMBER: _ClassVar[int]
    ARCHIVE_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    actor_id: str
    archive: bytes
    def __init__(self, tenant_id: _Optional[str] = ..., actor_id: _Optional[str] = ..., archive: _Optional[bytes] = ...) -> None: ...

class PluginArchiveReceipt(_message.Message):
    __slots__ = ("plugin_id", "version", "sha256", "files")
    PLUGIN_ID_FIELD_NUMBER: _ClassVar[int]
    VERSION_FIELD_NUMBER: _ClassVar[int]
    SHA256_FIELD_NUMBER: _ClassVar[int]
    FILES_FIELD_NUMBER: _ClassVar[int]
    plugin_id: str
    version: str
    sha256: str
    files: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, plugin_id: _Optional[str] = ..., version: _Optional[str] = ..., sha256: _Optional[str] = ..., files: _Optional[_Iterable[str]] = ...) -> None: ...

class GetSourcesRequest(_message.Message):
    __slots__ = ("tenant_id",)
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    def __init__(self, tenant_id: _Optional[str] = ...) -> None: ...

class ChangeSourceRequest(_message.Message):
    __slots__ = ("tenant_id", "author", "expected_revision", "change_json")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    AUTHOR_FIELD_NUMBER: _ClassVar[int]
    EXPECTED_REVISION_FIELD_NUMBER: _ClassVar[int]
    CHANGE_JSON_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    author: str
    expected_revision: str
    change_json: bytes
    def __init__(self, tenant_id: _Optional[str] = ..., author: _Optional[str] = ..., expected_revision: _Optional[str] = ..., change_json: _Optional[bytes] = ...) -> None: ...

class SourcesResponse(_message.Message):
    __slots__ = ("sources_json",)
    SOURCES_JSON_FIELD_NUMBER: _ClassVar[int]
    sources_json: bytes
    def __init__(self, sources_json: _Optional[bytes] = ...) -> None: ...

class GetModelProfileRequest(_message.Message):
    __slots__ = ("tenant_id", "platform")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    PLATFORM_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    platform: bool
    def __init__(self, tenant_id: _Optional[str] = ..., platform: bool = ...) -> None: ...

class PutModelProfileRequest(_message.Message):
    __slots__ = ("tenant_id", "platform", "author", "expected_revision", "profile_json")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    PLATFORM_FIELD_NUMBER: _ClassVar[int]
    AUTHOR_FIELD_NUMBER: _ClassVar[int]
    EXPECTED_REVISION_FIELD_NUMBER: _ClassVar[int]
    PROFILE_JSON_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    platform: bool
    author: str
    expected_revision: str
    profile_json: bytes
    def __init__(self, tenant_id: _Optional[str] = ..., platform: bool = ..., author: _Optional[str] = ..., expected_revision: _Optional[str] = ..., profile_json: _Optional[bytes] = ...) -> None: ...

class ModelProfileView(_message.Message):
    __slots__ = ("tenant_id", "platform", "revision", "profile_json")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    PLATFORM_FIELD_NUMBER: _ClassVar[int]
    REVISION_FIELD_NUMBER: _ClassVar[int]
    PROFILE_JSON_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    platform: bool
    revision: str
    profile_json: bytes
    def __init__(self, tenant_id: _Optional[str] = ..., platform: bool = ..., revision: _Optional[str] = ..., profile_json: _Optional[bytes] = ...) -> None: ...

class ResolveModelRequest(_message.Message):
    __slots__ = ("tenant_id", "capability", "slot")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    CAPABILITY_FIELD_NUMBER: _ClassVar[int]
    SLOT_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    capability: str
    slot: str
    def __init__(self, tenant_id: _Optional[str] = ..., capability: _Optional[str] = ..., slot: _Optional[str] = ...) -> None: ...

class ModelResolution(_message.Message):
    __slots__ = ("execution_json",)
    EXECUTION_JSON_FIELD_NUMBER: _ClassVar[int]
    execution_json: bytes
    def __init__(self, execution_json: _Optional[bytes] = ...) -> None: ...
