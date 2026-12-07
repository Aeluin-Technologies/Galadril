"""Scribe proposals within the live Gateway transfer window."""

from galadril_pipeline.config import PipelineStep
from galadril_pipeline.events import PipelineCommand
from galadril_vision.adapters.routing import SlmRouter
from pydantic import JsonValue

# Gateway expires effect permits after 30 seconds. Leave time to finish.
_EFFECT_WINDOW_SECONDS = 20.0


class SlmBranchClassifier:
    """Expose a bounded suggestion while Vision owns the downstream branch."""

    def __init__(self, step: PipelineStep, endpoint: str) -> None:
        if not (step.params.model_extra or {}).get("gol_transfer_symbol_key"):
            raise ValueError("Scribe routing requires a GOL transfer target")
        self._router = SlmRouter(step, endpoint)

    async def execute(
        self, command: PipelineCommand, step: PipelineStep
    ) -> dict[str, JsonValue]:
        """Classify in the bound GOL context using the operator's Scribe URL."""
        return await self._router.propose(
            command, step, effect_window_seconds=_EFFECT_WINDOW_SECONDS
        )

    async def close(self) -> None:
        """Return the owned Scribe connections before retiring the worker."""
        await self._router.close()
