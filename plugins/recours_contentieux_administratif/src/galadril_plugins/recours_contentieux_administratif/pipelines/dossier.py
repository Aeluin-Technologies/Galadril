"""Adapt the published dossier handler to the legacy pipeline envelope."""

from dataclasses import dataclass

from galadril_pipeline.config import PipelineStep
from galadril_pipeline.events import PipelineCommand
from galadril_plugin_sdk import PluginScope
from galadril_plugins.recours_contentieux_administratif.litigation.dossier import (
    propose_dossier,
)
from pydantic import JsonValue


@dataclass(frozen=True, slots=True)
class DossierBlock:
    async def execute(
        self, command: PipelineCommand, step: PipelineStep
    ) -> dict[str, JsonValue]:
        proposal = await propose_dossier(command.payload.get("law_dossier"), {})
        return {**command.payload, **proposal}


def dossier_block(scope: PluginScope, step: PipelineStep) -> DossierBlock:
    return DossierBlock()
