"""Bounded wire contracts; model arguments cannot carry authority."""

import re
from decimal import Decimal
from typing import Annotated, Literal
from urllib.parse import urlsplit

from galadril_mcp_core.client import McpToolContract
from galadril_pipeline.capabilities import CapabilityId
from galadril_pipeline.embedding_profiles import Digest
from galadril_plugin_sdk.instances import InstanceId, Name
from pydantic import (
    AfterValidator,
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from galadril_scribe.teams import TeamDefinition

ReasoningEffort = Literal[
    "none", "minimal", "low", "medium", "high", "xhigh", "max"
]
ModelAlias = Annotated[
    str,
    Field(
        min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$"
    ),
]


class Attachment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    file_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    kind: Literal["image", "audio", "document", "text"]
    url: str = Field(default="", max_length=8192)
    media_type: str | None = Field(default=None, max_length=128)
    trusted_storage: bool = False
    sha256: Digest | None = None
    text: str = Field(default="", max_length=65536)

    @model_validator(mode="after")
    def valid_content(self) -> "Attachment":
        if self.kind == "text":
            if not self.text or self.url:
                raise ValueError("Invalid text document")
        elif not self.url or self.text:
            raise ValueError("Invalid media reference")
        elif self.trusted_storage:
            if (
                self.sha256 is None
                or not self.media_type
                or not re.fullmatch(
                    r"[a-z0-9.+-]+/[a-z0-9.+-]+", self.media_type
                )
            ):
                raise ValueError("Missing or invalid storage identity")
            family = self.media_type.partition("/")[0]
            if (self.kind == "image") != (family == "image") or (
                self.kind == "audio"
            ) != (family == "audio"):
                raise ValueError("Storage type does not match attachment")
        return self


class HistoryMessage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    role: Literal["user", "assistant"]
    content: str = Field(max_length=65536)
    attachments: list[Attachment] = Field(default_factory=list, max_length=8)


class GraphContext(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["entity", "event", "relation"]
    id: str = Field(min_length=1, max_length=256)


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    prompt: str = Field(max_length=65536)
    capability: SecretStr = Field(min_length=64, max_length=64)
    model_alias: ModelAlias | None = None
    openai_owner_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    reasoning_effort: ReasoningEffort | None = None
    execution_mode: Literal["chat", "research"] = "chat"
    resume_state: str | None = Field(default=None, max_length=524288)
    resume_source: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    history: list[HistoryMessage] = Field(default_factory=list, max_length=64)
    attachments: list[Attachment] = Field(default_factory=list, max_length=8)
    graph_context: GraphContext | None = None
    web_query: str | None = Field(default=None, min_length=1, max_length=512)
    web_search: bool = False
    library_enabled: bool = False
    conversation_memory: bool = False
    tool_ids: tuple[CapabilityId, ...] = Field(default=(), max_length=32)
    team_id: CapabilityId | None = None
    team: TeamDefinition | None = None
    execution_context: CapabilityId | None = None
    shared_attachment_indices: tuple[int, ...] = Field(
        default=(),
        max_length=8,
        validation_alias=AliasChoices(
            "shared_attachment_indices", "defense_attachment_indices"
        ),
    )
    user_instructions: str = Field(default="", max_length=2000)
    project_instructions: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def bounded_context(self) -> "RunRequest":
        """Reject oversized context before provider tokenization allocates it."""
        for value in (self.user_instructions, self.project_instructions):
            if any(
                ord(c) < 32 and c not in "\r\n\t" or ord(c) == 127
                for c in value
            ):
                raise ValueError("Invalid Pengolo instructions")
        if len(set(self.tool_ids)) != len(self.tool_ids):
            raise ValueError("Extension IDs must be unique")
        if (
            self.execution_context is not None
            and self.graph_context is not None
        ):
            raise ValueError(
                "Graph context is unavailable for registered execution contexts"
            )
        if len(set(self.shared_attachment_indices)) != len(
            self.shared_attachment_indices
        ) or any(
            index < 0 or index >= len(self.attachments)
            for index in self.shared_attachment_indices
        ):
            raise ValueError("Invalid defense attachment selection")
        if self.team is not None and (
            self.team_id is not None
            or not self.team.id.startswith("user.team.")
            or any(
                agent.implementation_id is not None
                for agent in self.team.agents
            )
        ):
            raise ValueError(
                "Delegated teams cannot select trusted implementations"
            )
        if (
            len(self.prompt.encode())
            + sum(len(file.text.encode()) for file in self.attachments)
            + sum(
                len(message.content.encode())
                + sum(len(file.text.encode()) for file in message.attachments)
                for message in self.history
            )
            > 65536
        ):
            raise ValueError("Context exceeds 65536 bytes")
        if not self.prompt.strip() and not self.attachments:
            raise ValueError("A prompt or attachment is required")
        return self


class Chunk(BaseModel):
    model_config = ConfigDict(frozen=True)
    kind: Literal["content", "tool", "activity", "completed", "failed"]
    content: str = ""


def _secure_mcp_url(value: str) -> str:
    """Preserve the exact HTTPS identifier verified by Gateway and the workload."""
    try:
        parts = urlsplit(value)
        valid = (
            value.startswith("https://")
            and parts.hostname is not None
            and parts.username is None
            and parts.port != 0
            and bool(parts.path)
            and not any(
                not ch.isascii()
                or ch.isspace()
                or ord(ch) < 32
                or ord(ch) == 127
                or ch in "?#\\"
                for ch in value
            )
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("MCP routes require an unambiguous HTTPS URL")
    return value


McpUrl = Annotated[
    str, Field(min_length=1, max_length=2048), AfterValidator(_secure_mcp_url)
]
McpWorkloadAlias = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,63}$")]
McpArtifactDigest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
McpCapabilityVersion = Annotated[str, Field(pattern=r"^[A-Za-z0-9.+_-]{1,64}$")]


class RegisteredMcpRoute(BaseModel):
    """The workload endpoint is resolved exclusively by operator settings."""

    model_config = ConfigDict(
        extra="forbid", frozen=True, hide_input_in_errors=True
    )
    audience: McpUrl
    endpoint: McpUrl
    artifact_sha256: McpArtifactDigest


class RegisteredMcpDescriptor(BaseModel):
    """A generation references one immutable Registry MCP release."""

    model_config = ConfigDict(
        extra="forbid", frozen=True, hide_input_in_errors=True
    )
    capability_id: CapabilityId
    capability_version: McpCapabilityVersion
    artifact_sha256: McpArtifactDigest
    activation_revision: str = Field(
        pattern=r"^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$"
    )
    workload_alias: McpWorkloadAlias
    audience: McpUrl
    tools: tuple[McpToolContract, ...] = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def unique_tools(self) -> "RegisteredMcpDescriptor":
        """Do not resolve ambiguous tool names at the provider."""
        if len({tool.name for tool in self.tools}) != len(self.tools):
            raise ValueError("Registered MCP tool names must be distinct")
        return self


class FieldConsent(BaseModel):
    """Explicit, one-generation permission for a pinned set of root field names."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        hide_input_in_errors=True,
        serialize_by_alias=True,
    )
    selected_fields: tuple[Name, ...] = Field(
        alias="selectedFields", min_length=1, max_length=16
    )
    expected_revision: int = Field(
        alias="expectedRevision", strict=True, ge=1, le=2**53 - 1
    )
    expected_digest: Digest = Field(alias="expectedDigest")
    consent: bool = Field(strict=True)
    deduction: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def explicit(self) -> "FieldConsent":
        """Reject absent consent and ambiguous selections."""
        if self.deduction and len(self.selected_fields) != 1:
            raise ValueError("A conclusion requires exclusive consent")
        if not self.consent or len(set(self.selected_fields)) != len(
            self.selected_fields
        ):
            raise ValueError("Invalid field consent")
        return self


class GenerationRequest(RunRequest):
    plugin_consent: FieldConsent | None = Field(default=None, repr=False)
    plugin_root: InstanceId | None = Field(default=None, repr=False)
    id: str = Field(pattern=r"^[a-f0-9]{32}$")
    registered_mcp: tuple[RegisteredMcpDescriptor, ...] = Field(
        default=(), max_length=8
    )

    @model_validator(mode="after")
    def isolated_plugin_context(self) -> "GenerationRequest":
        """Keep a model-authorized generation separate from replay and exports."""
        if self.plugin_consent is not None and self.plugin_root is None:
            raise ValueError("A field selection requires an isolated root")
        if self.plugin_root is not None and (
            self.history
            or self.user_instructions
            or self.project_instructions
            or self.attachments
            or self.graph_context
            or self.library_enabled
            or self.web_query
            or self.web_search
            or self.conversation_memory
            or self.tool_ids
            or self.registered_mcp
            or self.team_id
            or self.team
            or self.execution_context
            or self.execution_mode != "chat"
            or self.resume_source
            or self.resume_state is not None
        ):
            raise ValueError("Invalid plugin context scope")
        return self

    @model_validator(mode="after")
    def bounded_mcp(self) -> "GenerationRequest":
        """Keep plug-in transfers outside isolated execution contexts."""
        if not self.registered_mcp:
            return self
        ids = {binding.capability_id for binding in self.registered_mcp}
        if len(ids) != len(self.registered_mcp) or ids.intersection(
            self.tool_ids
        ):
            raise ValueError("Registered MCP capability IDs must be distinct")
        if (
            sum(len(binding.tools) for binding in self.registered_mcp) > 64
            or sum(
                len(binding.model_dump_json().encode())
                for binding in self.registered_mcp
            )
            > 256 * 1024
        ):
            raise ValueError(
                "Registered MCP catalogue exceeds generation budget"
            )
        return self


class LibraryFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str
    name: str


class LibraryDocument(LibraryFile):
    attachment: Attachment


class LibraryPage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    files: list[LibraryFile] = Field(max_length=8)
    after: str | None


class DocumentGraphReference(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    entityId: str = Field(min_length=1, max_length=256)
    eventId: str = Field(min_length=1, max_length=256)
    stateType: str | None = Field(default=None, max_length=256)


class DocumentHit(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)
    sourceId: str
    sourceChecksum: str
    unitId: str
    filename: str
    text: str = Field(max_length=16384)
    page: int | None
    similarity: float | None
    relevance: float | None
    graphScore: float | None = Field(default=None, ge=0, le=1)
    eskgRefs: tuple[DocumentGraphReference, ...] = Field(
        default=(), max_length=16
    )


class DocumentPage(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)
    hits: tuple[DocumentHit, ...] = Field(max_length=20)
    warnings: tuple[str, ...] = Field(max_length=16)
    engine: str | None = Field(default=None, max_length=64)


class TokenWindow(BaseModel):
    """Provider limits for combined context and generated tokens per response."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    context: int = Field(ge=1024, le=2**31 - 1)
    output: int = Field(ge=512, le=2**31 - 1)

    @model_validator(mode="after")
    def consistent(self) -> "TokenWindow":
        if self.output >= self.context:
            raise ValueError("Output must leave space for input")
        return self


class ModelConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    provider: Literal["openai", "vllm", "registry"] = "vllm"
    model: str = Field(min_length=1, max_length=256)
    base_url: str | None = None
    api_key: SecretStr | None = Field(default=None, min_length=1)
    reasoning_efforts: tuple[ReasoningEffort, ...] = ()
    default_reasoning_effort: ReasoningEffort | None = None
    reserve_structured_output: bool = Field(default=False, strict=True)
    structured_window: TokenWindow | None = None

    @model_validator(mode="after")
    def provider_configuration(self) -> "ModelConfig":
        """Keep official credentials off compatible servers and fail closed on effort."""
        from urllib.parse import urlsplit

        if self.provider == "registry":
            if (
                self.model != "scribe.generation"
                or self.api_key is not None
                or self.base_url is not None
                or self.reasoning_efforts
                or self.structured_window
            ):
                raise ValueError(
                    "Registry generation requires only the logical slot"
                )
        elif self.provider == "openai":
            if self.base_url is not None:
                raise ValueError(
                    "Official OpenAI does not accept a custom endpoint"
                )
        elif self.base_url is None:
            raise ValueError("vLLM requires an explicit endpoint")
        else:
            url = urlsplit(self.base_url)
            if (
                url.scheme not in {"http", "https"}
                or not url.hostname
                or url.username is not None
                or url.password is not None
                or url.query
                or url.fragment
            ):
                raise ValueError("Invalid vLLM endpoint")
        if self.reserve_structured_output and (
            self.provider != "openai"
            or not {"medium", "low"}.issubset(self.reasoning_efforts)
        ):
            raise ValueError(
                "Structured output reservation requires medium and low reasoning"
            )
        if len(set(self.reasoning_efforts)) != len(self.reasoning_efforts):
            raise ValueError("Reasoning efforts must be unique")
        if (
            self.default_reasoning_effort is not None
            and self.default_reasoning_effort not in self.reasoning_efforts
        ):
            raise ValueError("Default reasoning effort is not supported")
        return self


class AvailableModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    alias: ModelAlias
    provider: Literal["openai", "vllm", "registry"]
    model: str
    reasoning_efforts: tuple[ReasoningEffort, ...]
    default_reasoning_effort: ReasoningEffort | None


class ModelCatalog(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    default_model: ModelAlias | None
    models: tuple[AvailableModel, ...]


class EncoderSettings(BaseModel):
    """Deployment-owned native configuration, never supplied by a caller."""

    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, hide_input_in_errors=True
    )
    adapter: Literal["qwen3_vl"]
    dimensions: int = Field(ge=64, le=2048)
    compute_type: Literal["bf16", "int8"]
    instruction: str = Field(min_length=1, max_length=4096)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SCRIBE_",
        extra="forbid",
        env_ignore_empty=True,
        hide_input_in_errors=True,
    )
    proxy_mode: Literal["sidecar", "ambient"] = "sidecar"
    host: str = "127.0.0.1"
    port: int = Field(default=8091, ge=1, le=65535)
    gateway_tools_url: str
    models: dict[ModelAlias, ModelConfig] = Field(
        default_factory=dict, max_length=64
    )
    default_model: ModelAlias | None = None
    openai_api_key: SecretStr | None = Field(default=None, min_length=1)
    chatgpt_enabled: bool = False
    chatgpt_credentials_path: str = ""
    chatgpt_encryption_key: SecretStr | None = None
    web_search_provider: Literal["gateway", "openai"] = "gateway"
    python_sandbox_socket: str = ""
    document_model_cache: str = ""
    embedding_encoders: dict[Digest, EncoderSettings] = Field(
        default_factory=dict, max_length=8
    )
    private_model_dir: str = ""
    document_embedding_compute_type: Literal["bf16", "int8"] = "bf16"
    document_eru_tier: Literal["0.6b", "4b"] = "0.6b"
    document_reranker: Literal["bge", "qwen"] = "bge"
    document_extraction_model: ModelAlias | None = None
    document_remote_relations: bool = True
    document_relation_model: str = Field(
        default="gpt-5.6-terra", min_length=1, max_length=128
    )
    mcp_urls: list[str] = Field(default_factory=list, max_length=8)
    legacy_chat_mcp: dict[CapabilityId, McpCapabilityVersion] = Field(
        default_factory=dict, max_length=32
    )
    registered_mcp_routes: dict[McpWorkloadAlias, RegisteredMcpRoute] = Field(
        default_factory=dict, max_length=64
    )
    workspace_mcp_url: str | None = None
    workspace_mcp_resource: str = "https://mcp.gravitalia.com/workspace/mcp"
    max_concurrent_runs: int = Field(default=1, ge=1, le=32)
    workflow_delegation: bool = True
    max_concurrent_tasks: int = Field(default=4, ge=1, le=32)
    max_workflow_nodes: int = Field(default=4096, ge=1, le=65536)
    max_output_tokens: int = Field(default=4096, ge=1, le=8192)
    max_tool_calls: int = Field(default=32, ge=1, le=32)
    chat_tool_limit: int = Field(default=96, ge=1, le=65536)
    research_tool_limit: int = Field(default=512, ge=1, le=65536)
    max_model_requests: int = Field(default=40, ge=1, le=64)
    run_timeout_seconds: int = Field(default=600, ge=1, le=86400)
    research_model_requests: int = Field(default=4096, ge=1, le=65536)
    research_timeout_seconds: int = Field(default=28800, ge=1, le=86400)
    chat_token_limit: int = Field(default=250000, ge=1)
    research_token_limit: int = Field(default=8000000, ge=1)
    chat_cost_limit_usd: Decimal | None = Field(default=None, ge=0)
    research_cost_limit_usd: Decimal | None = Field(default=None, ge=0)

    def for_registry(self) -> "Settings":
        """Remove every provider selector and credential before creating workloads."""
        return self.model_copy(
            update={
                "models": {
                    "registry": ModelConfig(
                        provider="registry", model="scribe.generation"
                    )
                },
                "default_model": "registry",
                "chatgpt_enabled": False,
                "chatgpt_encryption_key": None,
                "openai_api_key": None,
                "document_extraction_model": None,
                "document_model_cache": "",
                "web_search_provider": "gateway",
                "embedding_encoders": {},
            }
        )

    @model_validator(mode="after")
    def configured_model(self) -> "Settings":
        """Require an explicit model to avoid unintended provider selection."""
        import base64
        import binascii
        from ipaddress import ip_address
        from pathlib import Path

        if self.chatgpt_enabled:
            if (
                self.chatgpt_encryption_key is None
                or not Path(self.chatgpt_credentials_path).is_absolute()
            ):
                raise ValueError(
                    "ChatGPT requires protected credential storage"
                )
            try:
                key = base64.b64decode(
                    self.chatgpt_encryption_key.get_secret_value(),
                    validate=True,
                )
            except (ValueError, binascii.Error):
                raise ValueError("Invalid ChatGPT encryption key") from None
            if len(key) != 32:
                raise ValueError("ChatGPT encryption key must contain 32 bytes")

        if self.python_sandbox_socket and (
            not self.python_sandbox_socket.startswith("/")
            or "\x00" in self.python_sandbox_socket
        ):
            raise ValueError(
                "Python sandbox requires an absolute Unix socket path"
            )

        if (
            not ip_address(self.host).is_loopback
            and self.proxy_mode != "ambient"
        ):
            raise ValueError("Scribe must listen on loopback behind Envoy")
        if any(
            config.provider == "openai"
            and config.api_key is None
            and self.openai_api_key is None
            and not self.chatgpt_enabled
            for config in self.models.values()
        ):
            raise ValueError("OpenAI requires an API key")
        return self
