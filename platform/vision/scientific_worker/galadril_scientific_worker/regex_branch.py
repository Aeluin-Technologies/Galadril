"""Read-only branch proposals using the published Python regex contract."""

from galadril_pipeline.config import PipelineStep
from galadril_pipeline.events import PipelineCommand
from galadril_vision.adapters.routing import RegexRouter
from galadril_vision.application.errors import CommandProcessingError
from pydantic import JsonValue


class RegexBranchClassifier:
    """Compile the pinned pattern and expose only a branch proposal."""

    def __init__(self, step: PipelineStep) -> None:
        self._router = RegexRouter(step)

    async def execute(
        self, command: PipelineCommand, step: PipelineStep
    ) -> dict[str, JsonValue]:
        """Run the bounded matcher and leave the input payload with Vision."""
        try:
            result = await self._router.execute(command, step)
        except ValueError:
            raise CommandProcessingError("Invalid regex route input") from None

        branch = result.get("branch")
        extractions = result.get("extractions")
        if (
            not isinstance(branch, str)
            or branch not in step.branches
            or not isinstance(extractions, dict)
            or any(
                value is not None and not isinstance(value, str)
                for value in extractions.values()
            )
        ):
            raise CommandProcessingError("Invalid regex route decision")
        return {"branch": branch, "extractions": extractions}
