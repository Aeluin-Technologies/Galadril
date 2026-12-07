"""Execute one Rust-admitted Amarth calculation with actor-local resources."""

from __future__ import annotations

from galadril_pipeline.config import PipelineStep
from galadril_pipeline.events import PipelineCommand
from galadril_vision.common.config import VisionConfig
from galadril_vision.connectors.postgres.client import PostgresClient
from galadril_vision.connectors.postgres.fence import ExecutionFence
from galadril_vision.connectors.postgres.graph import GraphStore
from pydantic import AwareDatetime, JsonValue, TypeAdapter

_OCCURRENCE = TypeAdapter(AwareDatetime)


class CausalStep:
    """Bind the existing causal kernel to one scientific worker's pool."""

    def __init__(self, config: VisionConfig) -> None:
        self._client = PostgresClient(config.postgres)
        self._graph = GraphStore(self._client, config.postgres)
        self._connected = False

    async def execute(
        self,
        command: PipelineCommand,
        step: PipelineStep,
        *,
        execution_fence: ExecutionFence,
    ) -> dict[str, JsonValue]:
        """Run the immutable occurrence and preserve its admitted source."""
        from galadril_vision.causal.runner import (
            AmarthCausalRunner,
            CausalJobError,
            build_slice_spec_from_step_params,
        )

        record = command.payload.get("record")
        if not isinstance(record, dict):
            raise CausalJobError(
                "Causal calculation requires an admitted record"
            )

        occurred_at = command.occurred_at
        scheduled_for = command.payload.get("scheduled_for")
        if scheduled_for is not None and (
            not isinstance(scheduled_for, str)
            or _OCCURRENCE.validate_python(scheduled_for) != occurred_at
        ):
            raise CausalJobError("Causal schedule occurrence does not match")

        params = dict(step.params.model_extra or {})
        outcome = params.get("amarth_target_outcome")
        if not isinstance(outcome, str) or not outcome:
            raise CausalJobError("Causal outcome must be configured")
        target = command.payload.get("target")
        if isinstance(target, str):
            params["target"] = target
        window_size = params.get("amarth_window_size") or "14D"
        if not isinstance(window_size, str):
            raise CausalJobError("Causal analysis window must be a duration")
        spec = build_slice_spec_from_step_params(params)

        if not self._connected:
            await self._client.connect(initialize_database_infrastructure=False)
            self._connected = True

        result = await AmarthCausalRunner(
            pg=self._client,
            graph=self._graph,
            tenant_id=command.tenant_id,
            spec=spec,
            target_outcome=outcome,
            window_size=window_size,
        ).run(at=occurred_at, execution_fence=execution_fence)
        return {"data": result, "record": record}

    async def close(self) -> None:
        """Release the worker-owned connection pool."""
        await self._client.close()
        self._connected = False
