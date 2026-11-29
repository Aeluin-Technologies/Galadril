"""Schema-based event type resolver."""

from __future__ import annotations

from collections.abc import Sequence
from typing import NamedTuple, Protocol

from confluent_kafka.schema_registry import AsyncSchemaRegistryClient
from pydantic import JsonValue, TypeAdapter, ValidationError
from structlog.stdlib import get_logger

logger = get_logger(__name__)
_SCHEMA = TypeAdapter(JsonValue)
_UNKNOWN_SOURCE = "UNKNOWN"


class SourceDefinition(Protocol):
    """Schema source fields consumed by the dynamic resolver."""

    @property
    def id(self) -> str: ...

    @property
    def schema_path(self) -> str: ...


class _RecordName(NamedTuple):
    """Identify a named Avro record for both qualified and local lookup."""

    qualified: str
    short: str


def _record_name(schema: JsonValue) -> _RecordName | None:
    """Extract identity only from an Avro record declaration."""
    if not isinstance(schema, dict) or schema.get("type") != "record":
        return None

    name = schema.get("name")
    namespace = schema.get("namespace")
    if not isinstance(name, str) or not name:
        return None

    if isinstance(namespace, str) and namespace:
        return _RecordName(f"{namespace}.{name}", name)
    return _RecordName(name, name)


class DynamicEventResolver:
    """Resolve Confluent schema IDs against the configured Avro record sources."""

    def __init__(
        self, sources: Sequence[SourceDefinition], schema_registry_url: str
    ) -> None:
        """Index local record schemas before serving incoming lookups."""
        self.registry_client = AsyncSchemaRegistryClient(
            {"url": schema_registry_url}
        )
        self.schema_id_to_event_type: dict[int, str] = {}
        self.record_name_to_event_type: dict[str, str] = {}

        for source in sources:
            self._index_source(source)

    def _index_source(self, source: SourceDefinition) -> None:
        """Keep unreadable or malformed local schemas out of the source index."""
        try:
            with open(source.schema_path, encoding="utf-8") as stream:
                schema = _SCHEMA.validate_json(stream.read())
        except (OSError, UnicodeError, ValidationError) as error:
            logger.error(
                "failed_to_parse_local_schema",
                source_id=source.id,
                error_type=type(error).__name__,
            )
            return

        name = _record_name(schema)
        if name is not None:
            self.record_name_to_event_type[name.qualified] = source.id
            self.record_name_to_event_type[name.short] = source.id
            logger.info("schema_indexed", source_id=source.id)

    async def resolve_event_type(self, raw_bytes: bytes) -> str:
        """Resolve a framed record, retaining only completed schema decisions.

        A failed Registry request leaves the schema ID retryable for later
        messages. Only an obtained, parseable schema can establish a match
        or an immutable miss.
        """
        if len(raw_bytes) < 5 or raw_bytes[0] != 0:
            logger.warning(
                "schema_resolution_skipped_invalid_header",
                length=len(raw_bytes),
            )
            return _UNKNOWN_SOURCE

        schema_id = int.from_bytes(raw_bytes[1:5])
        cached = self.schema_id_to_event_type.get(schema_id)
        if cached is not None:
            return cached

        try:
            schema = await self.registry_client.get_schema(schema_id)
        except Exception as error:
            logger.error(
                "failed_dynamic_schema_resolution",
                schema_id=schema_id,
                error_type=type(error).__name__,
            )
            return _UNKNOWN_SOURCE

        if not schema.schema_str:
            logger.error("schema_content_is_empty_or_null", schema_id=schema_id)
            return _UNKNOWN_SOURCE

        try:
            document = _SCHEMA.validate_json(schema.schema_str)
        except ValidationError:
            logger.warning("schema_content_is_invalid", schema_id=schema_id)
            return _UNKNOWN_SOURCE

        event_type = self._match_document(document)
        self.schema_id_to_event_type[schema_id] = event_type
        logger.info(
            "schema_resolved_successfully",
            schema_id=schema_id,
            event_type=event_type,
        )
        return event_type

    def _match_document(self, document: JsonValue) -> str:
        """Select the first configured record from a schema or an Avro union."""
        schemas = document if isinstance(document, list) else [document]
        for schema in schemas:
            name = _record_name(schema)
            if name is None:
                continue

            source = self.record_name_to_event_type.get(
                name.qualified
            ) or self.record_name_to_event_type.get(name.short)
            if source is not None:
                return source

        return _UNKNOWN_SOURCE

    async def close(self) -> None:
        """Release the owned asynchronous Schema Registry client."""
        await self.registry_client.aclose()
