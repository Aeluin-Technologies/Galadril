"""Route-owned built-in implementations of the step execution port."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, cast

import orjson
from galadril_inference.common.types import PredictionRequest
from galadril_inference.core.engine import InferenceEngine
from galadril_inference.partition.execution import Memo
from galadril_pipeline.config import PipelineStep, StepType
from galadril_pipeline.events import PipelineCommand
from galadril_pipeline.model_contracts import ModelExecution
from jsonschema import Draft202012Validator
from pydantic import JsonValue, TypeAdapter

from galadril_vision.adapters.entity_embedding import EntityEmbeddingStep
from galadril_vision.adapters.eru import extract_eru
from galadril_vision.adapters.inference import (
    get_inference_engine,
    predict_with_admission,
)
from galadril_vision.adapters.logical_model import LogicalModelStep
from galadril_vision.adapters.memory import MemorySink
from galadril_vision.adapters.model_policy import (
    broker_configured,
    check_model_step,
    is_eru,
)
from galadril_vision.adapters.partition import (
    partition_event,
    requires_host_snapshot,
    run_partition,
)
from galadril_vision.adapters.routing import (
    ConditionRouter,
    ForwardingStepAdapter,
    RoutingStepAdapter,
)
from galadril_vision.application.errors import CommandProcessingError
from galadril_vision.application.execution import StepHandler
from galadril_vision.common.config import VisionConfig
from galadril_vision.compute.helpers import (
    RawInferenceInput,
    build_raw_data_record,
    decode_raw_content,
    extract_inline_text,
    infer_raw_modality,
    is_tenant_raw_key,
    resolve_raw_storage_location,
)
from galadril_vision.compute.tasks import (
    PostgresRuntimeState,
    get_pg_stores,
    indexed_source_id,
    resolve_entities_batch,
    sink_to_db_batch,
)
from galadril_vision.connectors.s3.client import AdmittedObject, S3Client
from galadril_vision.identity.licorne import LicorneActorRuntime

if TYPE_CHECKING:
    from galadril_vision.connectors.postgres.fence import ExecutionFence
    from galadril_vision.connectors.postgres.vector import IdentityWork

_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])


@dataclass(slots=True)
class IdentityRuntimeState:
    """Preserves one allocator owner across compatible routes of a tenant."""

    runtime: LicorneActorRuntime | None = None


class ParameterValidator(Protocol):
    """Validate the JSON parameters of a shipped capability."""

    def validate(self, instance: object, /) -> None: ...


def builtin_validator(schema: dict[str, JsonValue]) -> ParameterValidator:
    """Compile a deployed builtin schema at the adapter boundary."""
    return Draft202012Validator(schema)


class BuiltinAdapterFactory:
    """Separates connection ownership from tenant identity sequence ownership."""

    __slots__ = ("_identities",)

    def __init__(self) -> None:
        self._identities: dict[
            tuple[bool, str], tuple[VisionConfig, IdentityRuntimeState]
        ] = {}

    def __call__(self, config: VisionConfig) -> Mapping[str, StepHandler]:
        """Fails closed when one tenant is assigned incompatible resolvers."""
        steps = config.to_pipeline_config().pipeline
        for step in steps:
            check_model_step(step)
        state = IdentityRuntimeState()
        if config.identity_resolution.enabled:
            key = (
                config.runtime_tenant_id is not None,
                config.runtime_tenant_id or config.name,
            )
            existing = self._identities.get(key)
            if existing is None:
                self._identities[key] = (config, state)
            else:
                previous, state = existing
                if (
                    previous.identity_resolution != config.identity_resolution
                    or previous.postgres != config.postgres
                ):
                    raise ValueError(
                        "Tenant identity resolver bindings must agree"
                    )
        adapter = BuiltinStepAdapter(config, identity_state=state)
        return {
            step.step: MemorySink(config)
            if step.capability_id == "core.output.hipporag2"
            else LogicalModelStep()
            if step.model_requirement is not None
            else EntityEmbeddingStep(config)
            if step.model == EntityEmbeddingStep.MODEL
            else RoutingStepAdapter(step, config.connectors.scribe_endpoint)
            if step.type is StepType.ROUTE
            else ConditionRouter(step)
            if step.type is StepType.FILTER
            else ForwardingStepAdapter()
            if step.type is StepType.FORWARD
            else adapter
            for step in steps
        }


class BuiltinStepAdapter:
    """Keeps backend resources within one trusted published route."""

    __slots__ = (
        "_config",
        "_postgres_state",
        "_s3_client",
        "_identity_state",
        "_memo",
        "_bindings",
    )

    def __init__(
        self,
        config: VisionConfig,
        *,
        identity_state: IdentityRuntimeState | None = None,
        bindings: frozenset[str] = frozenset(),
    ) -> None:
        """Defers I/O until execution inside the owning Ray worker."""
        self._config = config
        self._bindings = frozenset[str]() if broker_configured() else bindings
        self._memo = Memo()
        self._postgres_state = PostgresRuntimeState()
        self._s3_client: S3Client | None = None
        self._identity_state = (
            identity_state
            if identity_state is not None
            else IdentityRuntimeState()
        )

    async def execute(
        self,
        command: PipelineCommand,
        step: PipelineStep,
        *,
        execution_fence: ExecutionFence | None = None,
    ) -> dict[str, JsonValue]:
        """Run an admitted step, with the Rust fence for durable native writes."""
        config = self._config
        match step.type:
            case StepType.INFERENCE:
                return await self._process_inference(command, step, config)
            case StepType.RESOLVE:
                return await self._process_resolve(
                    command, step, config, execution_fence
                )
            case StepType.SINK:
                return await self._process_sink(
                    command, step, config, execution_fence
                )
            case StepType.CAUSAL:
                return await self._process_causal(command, step, config)
            case StepType.DBT:
                raise CommandProcessingError(
                    "dbt steps require a dedicated event-driven dbt adapter"
                )
            case (
                StepType.ALGORITHM
                | StepType.ROUTE
                | StepType.PIPELINE
                | StepType.FORWARD
                | StepType.FILTER
            ):
                raise CommandProcessingError(
                    f"Unsupported step type: {step.type}"
                )

    async def close(self) -> None:
        """Close connections after the owning worker has joined its work."""
        async with AsyncExitStack() as stack:
            if self._s3_client is not None:
                stack.push_async_callback(self._s3_client.close)
            if (stores := self._postgres_state.stores) is not None:
                stack.push_async_callback(stores.client.close)

    async def prepare_inference_model(
        self, step: PipelineStep
    ) -> InferenceEngine:
        """Load the selected model from this route's trusted artifact store."""
        if (
            step.type is not StepType.INFERENCE
            or step.model is None
            or is_eru(step.model)
        ):
            raise CommandProcessingError(
                "Step does not bind an inference model"
            )

        check_model_step(step, self._bindings)
        models_store = self._config.models_store
        return await get_inference_engine(
            model_name=step.model,
            bindings=self._bindings,
            models_bucket=models_store.bucket,
            models_prefix=models_store.prefix,
            endpoint_url=models_store.endpoint_url,
            access_key=models_store.access_key,
            secret_key=models_store.secret_key,
            region_name=models_store.region_name,
        )

    async def _process_inference(
        self,
        command: PipelineCommand,
        step: PipelineStep,
        config: VisionConfig,
    ) -> dict[str, JsonValue]:
        """Downloads one payload and executes GPU model inference in the actor."""
        if step.model is None:
            raise CommandProcessingError(
                f"Inference step '{step.step}' has no model"
            )
        check_model_step(step, self._bindings)
        if (
            not command.admission
            or command.tenant_id != config.runtime_tenant_id
        ):
            raise CommandProcessingError("Missing native calculation admission")
        record = _required_object(command.payload, "record")
        params = step.params.model_extra or {}
        if requires_host_snapshot(step, config):
            engine = await self.prepare_inference_model(step)
            return await run_partition(
                command, step, config, engine, record, None, params, self._memo
            )
        raw_data = await self._load_raw_data(
            record,
            config,
            command.tenant_id,
            partitioned="partition" in params,
        )
        if is_eru(step.model):
            if raw_data["modality"] != "text":
                raise CommandProcessingError("Eru requires text")
            graph = await extract_eru(
                config.connectors.scribe_endpoint,
                command.tenant_id,
                params.get("gol_transfer_symbol_key"),
                raw_data["data"],
            )
            return {"record": record, "data": graph}
        action = str(params.get("action") or "embed")
        engine = await self.prepare_inference_model(step)
        modality = raw_data["modality"]
        data = raw_data["data"]
        if "partition" in params:
            return await run_partition(
                command, step, config, engine, record, data, params, self._memo
            )
        features: dict[str, object] = {
            "action": action,
            "data": data,
            "modality": modality,
            "mime_type": raw_data["mime_type"],
            "storage_path": raw_data["storage_path"],
            "metadata": raw_data["metadata"] or {},
            "raw_payload": raw_data["raw_payload"] or {},
        }
        if modality in {"image", "text", "audio", "video"}:
            features[modality] = data
        request = PredictionRequest(
            model_name=step.model,
            features=features,
            authenticated_tenant=command.tenant_id,
        )
        prediction = await predict_with_admission(engine, request)

        output = _json_object(
            {
                "record": record,
                "data": {
                    "prediction": prediction.prediction,
                    "confidence": prediction.confidence,
                    "raw_modality": modality,
                    "model_name": prediction.model_name,
                    "model_version": prediction.model_version,
                    "error": None,
                },
            }
        )
        if "gol_event_value" in prediction.prediction:
            output_record = _required_object(output, "record")
            result = _required_object(
                _required_object(output, "data"), "prediction"
            )
            output_record["gol_value"] = _required_object(
                result, "gol_event_value"
            )

        return output

    async def _load_raw_data(
        self,
        record: dict[str, JsonValue],
        config: VisionConfig,
        tenant_id: str,
        *,
        partitioned: bool = False,
    ) -> RawInferenceInput:
        """Loads inline text or S3 bytes once inside the long-lived actor."""
        raw_payload = record.get("raw_payload")
        metadata = record.get("metadata")
        storage_path = record.get("storage_path")
        record_id = record.get("record_id")
        modality = infer_raw_modality(storage_path, raw_payload, metadata)
        inline_text = extract_inline_text(raw_payload)
        mime_type = _mime_type(raw_payload, metadata)
        if inline_text is not None:
            return build_raw_data_record(
                record_id=record_id,
                storage_path=storage_path,
                raw_payload=raw_payload,
                metadata=metadata,
                content=inline_text,
                modality="text" if modality == "data" else modality,
                mime_type=mime_type or "text/plain",
            )
        if not isinstance(storage_path, str) or not storage_path:
            raise CommandProcessingError(
                f"Record '{record_id}' has neither inline content nor storage_path"
            )

        store = config.raw_store
        bucket, key = resolve_raw_storage_location(
            storage_path, store.bucket, store.prefix
        )
        if bucket != store.bucket:
            raise CommandProcessingError(
                "Raw object bucket is outside the configured tenant store"
            )
        _require_tenant_storage_key(key, tenant_id)
        admission = _admitted_object(record, storage_path, tenant_id)

        if self._s3_client is None:
            self._s3_client = S3Client(
                bucket=store.bucket,
                endpoint_url=store.endpoint_url,
                aws_access_key=store.access_key,
                aws_secret_key=store.secret_key,
                aws_region=store.region_name,
            )

        (
            content,
            stored_mime_type,
        ) = await self._s3_client.get_object_with_metadata(
            key,
            max_bytes=4_194_304 if partitioned else 32 * 1024 * 1024,
            admission=admission,
        )

        effective_mime_type = stored_mime_type or mime_type
        decoded = (
            content
            if partitioned
            else decode_raw_content(
                content, modality, effective_mime_type, record_id
            )
        )
        return build_raw_data_record(
            record_id=record_id,
            storage_path=storage_path,
            raw_payload=raw_payload,
            metadata=metadata,
            content=decoded,
            modality=modality,
            mime_type=effective_mime_type,
        )

    async def _process_resolve(
        self,
        command: PipelineCommand,
        step: PipelineStep,
        config: VisionConfig,
        execution_fence: ExecutionFence | None,
    ) -> dict[str, JsonValue]:
        """Resolves a single inference result using the actor-local vector pool."""
        record = _required_object(command.payload, "record")
        inference = _required_object(command.payload, "data")
        _require_embedding_path(config, step, [inference], command.tenant_id)
        params = step.params.model_extra or {}
        identity_config = config.identity_resolution
        threshold = cast("Mapping[str, object]", params).get("threshold")
        if threshold is not None and not isinstance(
            threshold, (str, int, float)
        ):
            raise CommandProcessingError("Resolution threshold must be numeric")

        infer_identity = (
            identity_config.enabled and "embedding_profile" not in inference
        )
        if infer_identity and self._identity_state.runtime is None:
            self._identity_state.runtime = LicorneActorRuntime(identity_config)

        async def resolve(
            identity_work: IdentityWork | None,
        ) -> dict[str, JsonValue]:
            resolved = await resolve_entities_batch(
                state=self._postgres_state,
                postgres_config=config.postgres,
                inference_results=[inference],
                tenant_ids=[command.tenant_id],
                modality=str(params.get("modality") or "data"),
                threshold=identity_config.vector_similarity_midpoint
                if threshold is None
                else float(threshold),
                resolver=self._identity_state.runtime
                if infer_identity
                else None,
                records=[record],
                identity_work=identity_work,
                candidate_top_k=int(
                    params.get("candidate_top_k")
                    or identity_config.candidate_top_k
                ),
            )
            if (
                "embedding_profile" in inference
                and "model_execution" in inference
            ):
                (observation,) = resolved[0]
                observation["model_execution"] = inference["model_execution"]
            return _json_object({"record": record, "data": resolved[0]})

        if execution_fence is None or not infer_identity:
            return await resolve(None)

        _, vector_store, _ = await get_pg_stores(
            config.postgres, self._postgres_state
        )
        return await vector_store.run_identity_work(execution_fence, resolve)

    async def _process_sink(
        self,
        command: PipelineCommand,
        step: PipelineStep,
        config: VisionConfig,
        execution_fence: ExecutionFence | None,
    ) -> dict[str, JsonValue]:
        """Persists one resolved record in a database transaction."""
        record = _required_object(command.payload, "record")
        resolved = command.payload.get("data")
        event_only = partition_event(config, step, record, resolved)
        if event_only:
            resolved = []
        if not isinstance(resolved, list) or any(
            not isinstance(item, dict) for item in resolved
        ):
            raise CommandProcessingError(
                "Sink command data must be a JSON array of objects"
            )
        items = [item for item in resolved if isinstance(item, dict)]
        _require_embedding_path(config, step, items, command.tenant_id)
        for item in items:
            if "embedding_profile" in item and (
                item.get("resolved_entity_id")
                != indexed_source_id(command.tenant_id, record.get("record_id"))
                or any(key.startswith("licorne_") for key in item)
            ):
                raise CommandProcessingError("Unbound indexing source")

        params = step.params.model_extra or {}
        success = await sink_to_db_batch(
            state=self._postgres_state,
            postgres_config=config.postgres,
            resolved_items=[cast(list[dict[str, object]], resolved)],
            record_ids=[str(record.get("record_id") or command.event_id)],
            sources=[str(record.get("source") or "unknown")],
            tenant_ids=[command.tenant_id],
            event_types=[str(record.get("event_type") or "Observation")],
            raw_payloads=[
                cast(dict[str, object], record.get("raw_payload") or {})
            ],
            event_times=[cast(str | None, record.get("timestamp"))],
            spatials=[cast(dict[str, object] | None, record.get("spatial"))],
            entity_type=str(params.get("entity_type") or "ENTITY"),
            modality=str(params.get("modality") or "data"),
            edge_type=str(params.get("edge_type") or "APPEARS_IN"),
            state_type=str(params.get("state_type") or "observation"),
            gol_symbol_key=_optional_string(params, "gol_symbol_key"),
            gol_event_symbol_key=_optional_string(
                params, "gol_event_symbol_key"
            ),
            gol_edge_symbol_key=_optional_string(params, "gol_edge_symbol_key"),
            gol_entity_state_symbol_key=_optional_string(
                params, "gol_entity_state_symbol_key"
            ),
            gol_embedding_symbol_key=_optional_string(
                params, "gol_embedding_symbol_key"
            ),
            event_values=[_required_object(record, "gol_value")],
            event_only=event_only,
            execution_fence=execution_fence,
        )
        return _json_object(
            {"record": record, "data": {"persisted": success[0]}}
        )

    async def _process_causal(
        self,
        command: PipelineCommand,
        step: PipelineStep,
        config: VisionConfig,
    ) -> dict[str, JsonValue]:
        """Runs a scheduled causal slice using actor-local database resources."""
        params = dict(step.params.model_extra or {})
        outcome = str(params.get("amarth_target_outcome") or "")
        if not outcome:
            raise CommandProcessingError(
                f"Causal step '{step.step}' requires amarth_target_outcome"
            )

        from galadril_vision.causal.runner import (
            AmarthCausalRunner,
            build_slice_spec_from_step_params,
        )

        target = command.payload.get("target")
        if isinstance(target, str):
            params["target"] = target
        spec = build_slice_spec_from_step_params(params)

        client, _, graph = await get_pg_stores(
            config.postgres, self._postgres_state
        )
        result = await AmarthCausalRunner(
            pg=client,
            graph=graph,
            tenant_id=command.tenant_id,
            spec=spec,
            target_outcome=outcome,
            window_size=str(params.get("amarth_window_size") or "14D"),
        ).run(at=command.occurred_at if spec.partition_input else None)
        return _json_object({"data": result})


def _require_embedding_path(
    config: VisionConfig,
    step: PipelineStep,
    items: list[dict[str, JsonValue]],
    tenant: str,
) -> None:
    """Only direct inference → resolve → sink edges can convey a profile."""
    profiled = any("embedding_profile" in item for item in items)
    inputs = step.input_from
    steps = {node.step: node for node in config.pipeline}
    if step.type is StepType.SINK:
        resolver = steps.get(inputs[0]) if len(inputs) == 1 else None
        if resolver is None or resolver.type != StepType.RESOLVE.value:
            if profiled:
                raise CommandProcessingError("Unbound embedding resolution")
            return
        inputs = resolver.input_from
    producer = steps.get(inputs[0]) if len(inputs) == 1 else None
    if producer is not None and producer.model_requirement is not None:
        requirement = producer.model_requirement
        if requirement.capability != "embedding" and not profiled:
            return
        if (
            producer.type != StepType.INFERENCE.value
            or not producer.ontology_required
            or requirement.capability != "embedding"
            or not profiled
            or len(items) != 1
            or producer.model is not None
            or producer.capability_id is not None
            or "embedding_space_id" in producer.params
        ):
            raise CommandProcessingError("Unbound logical embedding")
        (observation,) = items
        run = ModelExecution.model_validate(observation.get("model_execution"))
        if (
            run.tenant != tenant
            or run.slot != requirement.slot
            or run.capability != requirement.capability
            or run.model != observation.get("model_name")
            or run.revision != observation.get("model_version")
            or run.remote_weights_unverified
            != ("embedding_remote_identity_sha256" in observation)
        ):
            raise CommandProcessingError("Unbound logical execution")
        # Gateway re-resolves the published slot under the ESKG write permit.
        return
    if not profiled and (
        producer is None or producer.model != EntityEmbeddingStep.MODEL
    ):
        return
    if (
        producer is None
        or producer.type != StepType.INFERENCE.value
        or producer.model != EntityEmbeddingStep.MODEL
        or producer.capability_id not in {None, EntityEmbeddingStep.CAPABILITY}
        or not producer.ontology_required
        or len(items) != 1
        or items[0].get("embedding_profile")
        != producer.params.get("embedding_space_id")
        or not producer.params.get("embedding_space_id")
    ):
        raise CommandProcessingError("Unbound embedding producer")


def _optional_string(parameters: dict[str, object], name: str) -> str | None:
    """Rejects malformed classifications before reaching the storage boundary."""
    value = parameters.get(name)
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise CommandProcessingError(f"{name} must be a non-empty resource ID")
    return value


def _required_object(
    payload: dict[str, JsonValue], key: str
) -> dict[str, JsonValue]:
    """Returns a required JSON object field with a domain-specific error."""
    value = payload.get(key)
    if not isinstance(value, dict):
        raise CommandProcessingError(
            f"Command payload '{key}' must be an object"
        )
    return value


def _admitted_object(
    record: dict[str, JsonValue], uri: str, tenant: str
) -> AdmittedObject:
    """Bind the host-selected raw reference before any fetch or decoding."""
    ref = _required_object(record, "payload_ref")
    digest, size, media = (
        ref.get("content_hash"),
        ref.get("size_bytes"),
        ref.get("media_type"),
    )
    if (
        ref.get("uri") != uri
        or ref.get("hash_algorithm") != "SHA256"
        or not isinstance(digest, str)
        or len(digest) != 64
        or not all(c in "0123456789abcdef" for c in digest)
        or not isinstance(size, int)
        or isinstance(size, bool)
        or size <= 0
        or not isinstance(media, str)
        or not media
    ):
        raise CommandProcessingError(
            "Missing or invalid Intake content identity"
        )
    return AdmittedObject(tenant, digest, size, media)


def _require_tenant_storage_key(key: str, tenant_id: str) -> None:
    """Requires the canonical tenant-first raw object partition."""
    if not is_tenant_raw_key(key, tenant_id):
        raise CommandProcessingError(
            "Raw object key is outside the command tenant partition"
        )


def _mime_type(*values: JsonValue | None) -> str | None:
    """Extracts the first supported MIME field from JSON objects."""
    for value in values:
        if not isinstance(value, dict):
            continue
        candidate = value.get("mime_type") or value.get("content_type")
        if isinstance(candidate, str) and candidate:
            return candidate
    return None


def _json_object(value: object) -> dict[str, JsonValue]:
    """Converts NumPy/model objects once at the Kafka serialization boundary."""
    encoded = orjson.dumps(value, option=orjson.OPT_SERIALIZE_NUMPY)
    return _JSON_OBJECT.validate_json(encoded)
