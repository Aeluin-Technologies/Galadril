"""Publish an explicitly approved Vision proposal and request its conclusion.

This host integration is outside the isolated plugin process. An algorithm
receives neither Gateway credentials nor the resulting evidence.
"""

from collections.abc import Mapping

from galadril_plugin_runtime.instances import GatewayInstances, InstanceRejected
from galadril_plugin_sdk.instances import InstanceCommit
from galadril_plugin_sdk.knowledge import (
    KnowledgeQuery,
    KnowledgeRequest,
    KnowledgeResult,
    Observations,
)
from pydantic import JsonValue


def review_proposal(
    approved: InstanceCommit, query: KnowledgeQuery, previous_proof: str | None
) -> tuple[InstanceCommit, KnowledgeQuery]:
    """Fail before a durable write for malformed host or observation inputs."""
    try:
        command = InstanceCommit.model_validate(approved)
        question = KnowledgeQuery.model_validate(query)
        if command.definition.kind == "entity":
            Observations.from_field(command.body.fields.get("observations"))
            KnowledgeRequest.for_revision(
                command.instance_id,
                command.expected_revision + 1,
                question,
                previous_proof=previous_proof,
            )
            return command, question
    except ValueError:
        pass
    raise InstanceRejected("Instance operation unavailable")


async def certify_proposal(
    client: GatewayInstances,
    result: Mapping[str, JsonValue],
    *,
    output_key: str,
    approved: InstanceCommit,
    query: KnowledgeQuery,
    previous_proof: str | None = None,
) -> KnowledgeResult:
    """Commit a reviewed replacement, then read a separately authorized result.

    Only the host chooses the output key, approved command, query and optional
    predecessor receipt. Gateway compares the current revision and rechecks
    historical evidence for an incremental request.

    Raises:
        InstanceRejected: The approval, submission or deduction is unavailable.
            A write may already have succeeded. Reconcile with the original
            request ID and identical command. Never switch to a different
            query or discard the predecessor as an automatic fallback.
    """
    command, question = review_proposal(approved, query, previous_proof)
    saved = await client.commit_proposal(
        result, output_key=output_key, approved=command
    )
    return await client.knowledge(
        saved, question, previous_proof=previous_proof
    )
