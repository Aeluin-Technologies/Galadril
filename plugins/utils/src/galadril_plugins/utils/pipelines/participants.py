"""Deterministic email observations keep participant identity separate from inference."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from galadril_pipeline.config import PipelineStep
from galadril_pipeline.events import PipelineCommand
from galadril_plugin_sdk import PluginScope
from galadril_plugins.utils.pipelines.observations import (
    EmailMetadata,
    message_observation,
    participant_observations,
)
from pydantic import JsonValue, TypeAdapter

_OBJECT = TypeAdapter(dict[str, JsonValue])


@dataclass(frozen=True, slots=True)
class EmailParticipants:
    scope: PluginScope

    async def execute(
        self, command: PipelineCommand, step: PipelineStep
    ) -> dict[str, JsonValue]:
        """Use tenant-qualified mailbox identities so unrelated tenants cannot merge people."""
        del step
        if command.tenant_id != self.scope.tenant_id:
            raise ValueError("Email tenant mismatch")
        record = _OBJECT.validate_python(command.payload.get("record"))
        raw = _OBJECT.validate_python(record.get("raw_payload"))
        metadata = EmailMetadata.model_validate(raw.get("metadata"))
        participants: list[JsonValue] = []
        for address, observation in participant_observations(metadata).items():
            identifier = hashlib.sha256(
                (self.scope.tenant_id + "\0" + address).encode()
            ).hexdigest()
            participants.append(
                {
                    "resolved_entity_id": "email_party_" + identifier,
                    **observation,
                }
            )

        record.update(message_observation(metadata))
        return {**command.payload, "record": record, "data": participants}


def email_participants(
    scope: PluginScope, step: PipelineStep
) -> EmailParticipants:
    """Participant extraction has no network, credential or model authority."""
    del step
    return EmailParticipants(scope)
