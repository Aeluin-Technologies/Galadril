"""Pipeline configuration schema definition using Pydantic."""

from __future__ import annotations

from collections import defaultdict
from enum import StrEnum
from typing import Annotated, Literal, TypeGuard

from croniter import croniter
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    TypeAdapter,
    model_validator,
)

CleanStr = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1),
]


type ModelCapability = Literal[
    "generation",
    "embedding",
    "reranking",
    "vision",
    "ocr",
    "transcription",
    "forecast",
    "scientific",
]
ModelSlot = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")]


class ModelRequirement(BaseModel):
    """A logical operation whose implementation belongs to Registry."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    slot: ModelSlot
    capability: ModelCapability


class StepType(StrEnum):
    """Supported pipeline execution step types."""

    INFERENCE = "inference"
    RESOLVE = "resolve"
    SINK = "sink"
    DBT = "dbt"
    CAUSAL = "causal"
    ALGORITHM = "algorithm"
    ROUTE = "route"
    PIPELINE = "pipeline"
    FORWARD = "forward"
    FILTER = "filter"


class TriggerType(StrEnum):
    """Supported scheduling trigger types."""

    MANUAL = "manual"
    CRON = "cron"
    ON_DEMAND = "on_demand"


class RoutingStrategy(StrEnum):
    """Native branch decisions do not depend on installed plugin capabilities."""

    REGEX = "regex"
    SLM = "slm"
    METADATA = "metadata"
    CONDITIONS = "conditions"


class PipelineReference(BaseModel):
    """Pins a tenant-local transfer; execution never selects a tenant from data."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    pipeline_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    revision_id: str = Field(pattern=r"^[A-Za-z0-9_-]{20,128}$")
    input_source: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")


class PipelineOrigin(BaseModel):
    """Compiler-authored ontology provenance independent of command payloads."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    pipeline_id: str = Field(min_length=1, max_length=128)
    revision_id: str = Field(min_length=20, max_length=128)
    block_id: str = Field(min_length=1, max_length=128)


class ExecutableCapabilityBinding(BaseModel):
    """Retains a Registry artifact and bounded algorithm proposal projection."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    artifact_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    projection_version: int = Field(ge=1, le=1)
    input_path: str = Field(
        pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}(\.[A-Za-z][A-Za-z0-9_]{0,63}){0,7}$"
    )
    output_key: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")

    @model_validator(mode="after")
    def validate_path(self) -> ExecutableCapabilityBinding:
        """Permit only the admitted data projection or a raw payload leaf."""
        segments = self.input_path.split(".")
        if segments[0] != "data" and (
            len(segments) < 3 or segments[:2] != ["record", "raw_payload"]
        ):
            raise ValueError(
                "Executable proposal projection addresses a protected field"
            )
        return self


class RetryPolicy(BaseModel):
    """Defines the error recovery behavior for an execution node."""

    model_config = ConfigDict(
        strict=False,
        frozen=True,
        extra="ignore",
    )

    max_retries: int = Field(
        default=0, ge=0, description="Maximum number of execution retries."
    )
    delay_seconds: float = Field(
        default=5.0, ge=0.0, description="Delay between retry attempts."
    )


class StepParams(BaseModel):
    """Execution parameters passed to runtime contexts."""

    model_config = ConfigDict(
        strict=False,
        frozen=True,
        extra="allow",
    )

    trigger: TriggerType = Field(
        default=TriggerType.MANUAL,
        description="Execution trigger mode.",
    )
    cron: CleanStr | None = Field(
        default=None,
        description="Cron expression used when trigger='cron'.",
    )
    retry_policy: RetryPolicy = Field(
        default_factory=RetryPolicy,
        description="Error retry policy for this computational node.",
    )

    @model_validator(mode="after")
    def validate_trigger(self) -> StepParams:
        """Validates trigger-specific constraints and normlizes cron strings."""
        if self.trigger is TriggerType.CRON:
            if self.cron is None:
                raise ValueError(
                    "A cron expression is required when trigger='cron'."
                )
            if not croniter.is_valid(self.cron):
                raise ValueError(
                    f"Invalid cron expression format: '{self.cron}'."
                )
        elif self.cron is not None:
            raise ValueError(
                "'cron' may only be specified when trigger='cron'."
            )
        return self


_SOURCE_PARAMETERS = TypeAdapter(dict[str, JsonValue])


IngestionName = Annotated[
    str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")
]


class IngestionFormat(BaseModel):
    """Accepted content paired with a non-overlapping filename policy."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    media_type: Annotated[
        str, Field(max_length=128, pattern=r"^[a-z0-9.+_-]+/[a-z0-9.+_-]+$")
    ]
    extensions: tuple[
        Annotated[str, Field(pattern=r"^[a-z0-9]{1,16}$")], ...
    ] = Field(min_length=1, max_length=16)


class IngestionContract(BaseModel):
    """A logical request subject to Registry validation and live authorization."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    destination: IngestionName
    ontology_id: IngestionName
    symbol_key: Annotated[
        str,
        Field(
            pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}::[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$"
        ),
    ]
    max_bytes: int = Field(strict=True, ge=1, le=32 * 1024 * 1024)
    formats: tuple[IngestionFormat, ...] = Field(min_length=1, max_length=16)
    metadata: tuple[
        Annotated[
            str,
            Field(
                max_length=128,
                pattern=r"^(filename|size|media_type|sha256|title|description|language|author|date|category|tags|custom\.[a-zA-Z0-9][a-zA-Z0-9._-]*)$",
            ),
        ],
        ...,
    ] = Field(default=(), max_length=32)
    effects: tuple[IngestionName, ...] = Field(default=(), max_length=32)
    model_requirements: tuple[ModelRequirement, ...] = Field(
        default=(), max_length=32
    )

    @model_validator(mode="after")
    def coherent(self) -> IngestionContract:
        """Reject ambiguous declarations before submitting a draft."""
        extensions = [
            suffix for entry in self.formats for suffix in entry.extensions
        ]
        if (
            self.symbol_key.partition("::")[0] != self.ontology_id
            or len(set(extensions)) != len(extensions)
            or len({entry.media_type for entry in self.formats})
            != len(self.formats)
            or len(set(self.metadata)) != len(self.metadata)
            or len(set(self.effects)) != len(self.effects)
            or len({item.slot for item in self.model_requirements})
            != len(self.model_requirements)
            or ("attach" in self.effects and self.effects != ("attach",))
        ):
            raise ValueError("Inconsistent ingestion declaration")
        return self


class SecondaryIngestion(BaseModel):
    """Non-dispatching attachments retain a separate content contract."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    match_pattern: CleanStr = Field(max_length=1024)
    contract: IngestionContract


def _absent(value: object) -> bool:
    return value is None


class Source(BaseModel):
    """Schema validation for data ingestion sources."""

    model_config = ConfigDict(
        strict=False,
        frozen=True,
        extra="allow",
    )

    id: CleanStr = Field(description="Unique identifier for the data source.")
    topic: CleanStr = Field(
        description="Target Kafka topic to listen for incoming events.",
        default="raw",
    )
    match_pattern: CleanStr = Field(
        description="Regex pattern to filter S3 object paths or metadata."
    )
    schema_path: CleanStr = Field(
        description="Local or remote path to the Avro schema definition."
    )
    capability_id: CleanStr | None = None
    capability_version: (
        Annotated[str, Field(min_length=1, max_length=64)] | None
    ) = None
    parser: CleanStr = "metadata"
    source_kind: CleanStr = "object_store"
    group_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")] | None = (
        None
    )
    content_types: tuple[
        Annotated[str, Field(min_length=3, max_length=128)], ...
    ] = Field(default=(), max_length=16)

    ingestion: IngestionContract | None = Field(
        default=None, exclude_if=_absent
    )
    ingestion_block: IngestionName | None = Field(
        default=None, exclude_if=_absent
    )
    secondary_ingestion: SecondaryIngestion | None = Field(
        default=None, exclude_if=_absent
    )

    @model_validator(mode="after")
    def validate_source_parameters(self) -> Source:
        """Limit capability-specific source parameters to JSON values."""
        contract = self.ingestion
        if contract is None:
            if (
                self.ingestion_block is not None
                or self.secondary_ingestion is not None
            ):
                raise ValueError("Missing primary ingestion contract")
        elif (
            not self.ingestion_block
            or not self.group_id
            or set(contract.effects) != {"store", "read"}
            or len(self.content_types) != len(contract.formats)
            or set(self.content_types)
            != {entry.media_type for entry in contract.formats}
        ):
            raise ValueError("Inconsistent primary ingestion contract")
        elif self.secondary_ingestion is not None and (
            self.secondary_ingestion.contract.effects != ("attach",)
            or self.secondary_ingestion.contract.ontology_id
            != contract.ontology_id
            or self.secondary_ingestion.contract.destination
            == contract.destination
            or self.secondary_ingestion.match_pattern == self.match_pattern
            or self.secondary_ingestion.contract.model_requirements
        ):
            raise ValueError("Invalid secondary ingestion contract")
        if self.model_extra:
            _SOURCE_PARAMETERS.validate_python(self.model_extra, strict=True)
        return self


def _record(value: object) -> TypeGuard[dict[object, object]]:
    return isinstance(value, dict)


class PipelineStep(BaseModel):
    """Schema validation for execution graph steps."""

    model_config = ConfigDict(
        strict=False,
        frozen=True,
        extra="ignore",
    )

    step: CleanStr = Field(
        description="Unique name of the pipeline execution step."
    )
    type: StepType = Field(
        description="Execution type: inference, resolve, sink, dbt, causal, algorithm, or route."
    )
    input_from: list[CleanStr] = Field(
        default_factory=list,
        description="List of upstream step or source identifiers this step depends on.",
    )
    model_requirement: ModelRequirement | None = None
    model: CleanStr | None = Field(
        default=None,
        description="Inference model class or Scribe model alias for native SLM routing.",
    )
    artifact_path: CleanStr | None = Field(
        default=None, description="Storage location path of model artifacts."
    )
    capability_id: CleanStr | None = None
    capability_version: (
        Annotated[str, Field(min_length=1, max_length=64)] | None
    ) = None
    capability_binding: ExecutableCapabilityBinding | None = None
    branches: dict[CleanStr, list[CleanStr]] = Field(
        default_factory=dict, max_length=32
    )
    routing: RoutingStrategy | None = None
    pipeline_ref: PipelineReference | None = None
    origin: PipelineOrigin | None = None
    ontology_required: bool = False
    params: StepParams = Field(
        default_factory=StepParams,
        description="Execution parameters passed to the step runtime context.",
    )

    @model_validator(mode="before")
    @classmethod
    def validate_logical_source(cls, value: object) -> object:
        """Reject undeclared routing and retry fields before legacy parsing drops them."""
        if not _record(value) or value.get("model_requirement") is None:
            return value
        if set(value).difference(cls.model_fields):
            raise ValueError("Unexpected field on a logical model step")
        params = value.get("params")
        if _record(params):
            retry = params.get("retry_policy")
            if _record(retry) and set(retry).difference(
                RetryPolicy.model_fields
            ):
                raise ValueError("Unexpected logical retry parameter")
        return value

    @model_validator(mode="after")
    def validate_semantics(self) -> PipelineStep:
        """Validates step-specific business constraints."""
        if self.model_requirement is not None:
            extra = _SOURCE_PARAMETERS.validate_python(
                self.params.model_extra or {}, strict=True
            )
            symbol = extra.get("gol_transfer_symbol_key")
            if (
                self.type is not StepType.INFERENCE
                or self.model is not None
                or self.artifact_path is not None
                or self.capability_id is not None
                or self.capability_version is not None
                or not self.ontology_required
                or set(extra) != {"gol_transfer_symbol_key"}
                or not isinstance(symbol, str)
                or not symbol.strip()
                or len(symbol) > 1024
                or self.params.trigger is TriggerType.CRON
                or self.params.retry_policy.max_retries != 0
            ):
                raise ValueError("Invalid logical model step")
        if self.capability_binding is not None and (
            self.type is not StepType.ALGORITHM
            or self.capability_id is None
            or self.capability_version is None
            or self.model is not None
            or self.artifact_path is not None
        ):
            raise ValueError(
                "Executable proposals require a pinned algorithm capability"
            )
        if (
            self.type is StepType.INFERENCE
            and self.model is None
            and self.model_requirement is None
            and self.capability_id is None
        ):
            raise ValueError(
                "Inference steps require a non-null 'model' field."
            )
        if self.type is StepType.ALGORITHM and self.capability_id is None:
            raise ValueError("Algorithm steps require a capability_id")
        if (self.type is StepType.ROUTE) != bool(self.branches):
            raise ValueError("Only route steps require non-empty branches")
        if self.type is StepType.ROUTE:
            if self.routing is None or self.capability_id is not None:
                raise ValueError(
                    "Route steps require a native routing strategy without a plugin capability"
                )
        elif self.routing is not None:
            raise ValueError("Only route steps accept a routing strategy")
        if (
            self.type is StepType.FILTER
            or self.routing is RoutingStrategy.CONDITIONS
        ):
            from galadril_pipeline.config.conditions import ConditionParams

            ConditionParams.model_validate(self.params.model_extra or {})
        if (self.type is StepType.PIPELINE) != (self.pipeline_ref is not None):
            raise ValueError("Only pipeline transfers require a pipeline_ref")
        return self


class PipelineConfig(BaseModel):
    """Root configuration model representing a complete multi-tenant pipeline."""

    model_config = ConfigDict(
        strict=False,  # Backward compatibility.
        frozen=True,
        extra="ignore",
    )

    version: int = Field(
        default=1,
        ge=1,
        description="Schema evolutionary version control tracking id.",
    )
    name: CleanStr = Field(
        description="Human-readable name of the pipeline framework."
    )
    sources: list[Source] = Field(
        description="List of durable event sources consumed by the pipeline."
    )
    pipeline: list[PipelineStep] = Field(
        description="Topological collection of execution operations."
    )

    @model_validator(mode="after")
    def validate_pipeline_graph(self) -> PipelineConfig:
        """Performs cross-object validation on the pipeline graph."""
        if len(self.sources) + len(self.pipeline) > 256:
            raise ValueError("Pipeline exceeds 256 blocks")
        source_ids = [source.id for source in self.sources]
        step_ids = [step.step for step in self.pipeline]

        duplicate_sources = {s for s in source_ids if source_ids.count(s) > 1}
        if duplicate_sources:
            raise ValueError(
                f"Duplicate source identifiers: {sorted(duplicate_sources)}"
            )

        duplicate_steps = {s for s in step_ids if step_ids.count(s) > 1}
        if duplicate_steps:
            raise ValueError(
                f"Duplicate step identifiers: {sorted(duplicate_steps)}"
            )

        known_nodes = set(source_ids) | set(step_ids)
        if set(source_ids) & set(step_ids):
            raise ValueError("Source and step identifiers must be disjoint")
        consumers = {step.step: step for step in self.pipeline}
        for source in self.sources:
            if source.ingestion is None:
                continue
            consumer = consumers.get(source.ingestion_block or "")
            if consumer is None or source.id not in consumer.input_from:
                raise ValueError("Ingestion requires a direct consumer")
            if consumer.params.trigger is not TriggerType.MANUAL:
                raise ValueError("Ingestion requires a streaming consumer")
            extras = _SOURCE_PARAMETERS.validate_python(
                consumer.params.model_extra or {}, strict=True
            )
            if (
                extras.get("gol_transfer_symbol_key")
                != source.ingestion.symbol_key
            ):
                raise ValueError("Ingestion transfer symbol mismatch")
        for step in self.pipeline:
            missing_dependencies = set(step.input_from) - known_nodes
            if missing_dependencies:
                raise ValueError(
                    f"Step '{step.step}' references unknown dependencies: {sorted(missing_dependencies)}"
                )

        self.get_topological_order()
        return self

    def get_topological_order(self) -> list[str]:
        """Computes and verifies the topological execution order of the graph nodes.

        Returns:
            A list of node identifiers sorted by dependency order.
        """
        graph: dict[str, list[str]] = defaultdict(list)
        in_degree: dict[str, int] = {}

        for source in self.sources:
            in_degree[source.id] = 0

        for step in self.pipeline:
            in_degree[step.step] = 0

        for step in self.pipeline:
            for dependency in step.input_from:
                graph[dependency].append(step.step)
                in_degree[step.step] += 1

        from collections import deque

        queue = deque(node for node, degree in in_degree.items() if degree == 0)
        order: list[str] = []

        while queue:
            node = queue.popleft()
            order.append(node)
            for neighbor in graph[node]:
                in_degree[neighbor] -= 1
                if in_degree[neighbor] == 0:
                    queue.append(neighbor)

        if len(order) != len(in_degree):
            raise ValueError(
                "Cyclic dependency detected within the execution graph."
            )

        return order
