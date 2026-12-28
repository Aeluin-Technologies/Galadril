"""Reviewed transfer of a durable Vision observation to an installed GOL owner."""

import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass

from galadril_pipeline.config import StepType
from galadril_pipeline.events import EventStatus, StepResult
from galadril_plugin_runtime.instances import GatewayInstances, InstanceRejected
from galadril_plugin_sdk.instances import InstanceCommit
from galadril_plugin_sdk.knowledge import KnowledgeQuery, KnowledgeResult
from pydantic import JsonValue

from galadril_vision.knowledge.host import review_proposal


def validated_inference(result: StepResult) -> StepResult:
    """Require a released, completed inference without transient authority."""
    event = StepResult.model_validate(result.model_dump())
    route = event.pipeline.split("/")
    record = event.output.get("record")
    data = event.output.get("data")
    if (
        len(route) != 3
        or not all(route)
        or route[0] != event.tenant_id
        or event.step_type is not StepType.INFERENCE
        or event.status is not EventStatus.COMPLETED
        or event.failure is not None
        or event.error_type is not None
        or event.error_message is not None
        or event.admission is not None
        or event.command_id.int == 0
        or event.correlation_id.int == 0
        or not isinstance(record, dict)
        or record.get("tenant_id") != event.tenant_id
        or not isinstance(record.get("storage_path"), str)
        or not record.get("storage_path")
        or not isinstance(data, dict)
        or not isinstance(data.get("model_name"), str)
        or not data.get("model_name")
        or not isinstance(data.get("prediction"), dict)
        or not data.get("prediction")
    ):
        raise InstanceRejected()
    return event


@dataclass(frozen=True, slots=True, repr=False)
class Capture:
    """Private comparison pin, never a grant or an assertion of model accuracy.

    The host must approve both the exact result and its proposed interpretation.
    The immutable event ID is the GOL request ID, so a retry cannot switch
    targets or replace the reviewed observations within an installation scope.
    """

    tenant: str
    digest: bytes

    @classmethod
    def review(cls, result: StepResult, approved: InstanceCommit) -> "Capture":
        """Pin the complete publication, source, model output and host command."""
        try:
            event = validated_inference(result)
            command = InstanceCommit.model_validate(approved)
            if str(event.event_id) != command.request_id:
                raise InstanceRejected()
            envelope = json.dumps(
                [
                    "galadril.vision.capture.v2",
                    event.model_dump(mode="json"),
                    command.model_dump(mode="json"),
                ],
                sort_keys=True,
                allow_nan=False,
                separators=(",", ":"),
            ).encode()
            if len(envelope) > 4 * 1024 * 1024:
                raise InstanceRejected()
            return cls(event.tenant_id, hashlib.sha256(envelope).digest())
        except (ValueError, TypeError, RecursionError):
            raise InstanceRejected() from None


async def certify_capture(
    client: GatewayInstances,
    capture: Capture,
    resolve: Callable[[], Awaitable[StepResult]],
    proposal: Mapping[str, JsonValue],
    *,
    output_key: str,
    approved: InstanceCommit,
    query: KnowledgeQuery,
    previous_proof: str | None = None,
) -> KnowledgeResult:
    """Transfer a separately approved proposition from a completed inference.

    Only the trusted host supplies the resolver. It must reauthorize the
    exact durable event, its publication and source for each transfer.
    A broker notification alone cannot implement this contract. The plugin
    sees only its selected input. No payload, grant or proof is passed back.

    Raises:
        InstanceRejected: The comparison, commit or disclosure failed. A
            committed observation remains subject to its own GOL policy.
            Reconcile using the original event ID and identical approval.
    """
    command, question = review_proposal(approved, query, previous_proof)
    client.require_tenant(capture.tenant)

    async def recheck() -> None:
        if capture != Capture.review(await resolve(), command):
            raise InstanceRejected()

    await recheck()
    saved = await client.commit_proposal(
        proposal, output_key=output_key, approved=command
    )
    await recheck()
    answer = await client.knowledge(
        saved, question, previous_proof=previous_proof
    )
    await recheck()
    return answer
