"""Resolve a reviewed native inference against Vision's tenant-scoped ledger."""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from galadril_pipeline.events import StepResult
from galadril_plugin_runtime.instances import InstanceRejected
from psycopg import AsyncConnection, Error
from psycopg.rows import class_row

from galadril_vision.knowledge.capture import _validated_inference


@dataclass(frozen=True, slots=True, repr=False)
class _PrivateRow:
    result_wire: object


def _canonical(result: StepResult) -> str:
    """Distinguish JSON booleans from numeric values during wire comparison."""
    return json.dumps(
        result.model_dump(mode="json"),
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )


async def read_inference[Row](
    connection: AsyncConnection[Row],
    notification: StepResult,
    *,
    tenant_id: str,
    pipeline_id: str,
    revision: str,
    step: str,
    storage_path: str,
    authorize: Callable[[], Awaitable[bool]],
) -> StepResult:
    """Resolve one complete result in a Vision tenant_connection transaction.

    The trusted host supplies the coordinates from an independent review.
    Its decision must check this caller, source, live publication, model,
    transfer purpose and destination before reading and before disclosure.
    Use a short-lived transaction for each call. No credential is accepted
    from the notification or returned to the producer plugin.

    Raises:
        InstanceRejected: The event, decision or private ledger is unavailable.
    """
    try:
        event = _validated_inference(notification)
        record = event.output.get("record")
        if (
            not all(
                part and "/" not in part
                for part in (tenant_id, pipeline_id, revision)
            )
            or event.pipeline != f"{tenant_id}/{pipeline_id}/{revision}"
            or event.tenant_id != tenant_id
            or event.step != step
            or not isinstance(record, dict)
            or record.get("tenant_id") != tenant_id
            or not storage_path
            or record.get("storage_path") != storage_path
        ):
            raise InstanceRejected()
        expected = _canonical(event)
        if len(expected.encode()) > 1048576 or await authorize() is not True:
            raise InstanceRejected()
        async with connection.cursor(
            row_factory=class_row(_PrivateRow)
        ) as cursor:
            await cursor.execute(
                """
                SELECT result_wire FROM public.pipeline_executions
                 WHERE current_user = 'galadril_app'
                   AND pg_catalog.row_security_active('public.pipeline_executions'::regclass)
                   AND tenant_id = pg_catalog.current_setting('app.tenant_id', true)
                   AND tenant_id = %s AND pipeline = %s AND publication_revision = %s
                   AND command_id = %s AND correlation_id = %s AND step = %s AND attempt = %s
                   AND status = 'completed' AND lease_token IS NOT NULL AND error IS NULL
                   AND NOT retry_pending AND result->>'event_id' = %s
                   AND result_wire::jsonb = result
                 LIMIT 2
                """,
                (
                    tenant_id,
                    event.pipeline,
                    revision,
                    str(event.command_id),
                    str(event.correlation_id),
                    step,
                    event.attempt,
                    str(event.event_id),
                ),
            )
            (row,) = await cursor.fetchall()
        wire = row.result_wire
        if not isinstance(wire, str):
            raise InstanceRejected()
        stored = StepResult.model_validate_json(wire)
        if _canonical(stored) == expected and await authorize() is True:
            return stored
    except (Error, TypeError, ValueError, RecursionError, TimeoutError):
        raise InstanceRejected() from None
    raise InstanceRejected()
