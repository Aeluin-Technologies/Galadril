"""Private projection of the signed rows of one adjusted Vision study.

SQL narrows the candidate set. Only Gateway can admit the actual receipt
and fields. Compare every coordinate to the admitted value before use.
"""

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Literal

from amarth.observations import Observation
from galadril_ontology import GolEffect
from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter

_STATE = TypeAdapter(tuple[datetime, str, str, str, dict[str, JsonValue]])
_STUDY = TypeAdapter(tuple[datetime, datetime, dict[str, JsonValue]])
_STATE_FIELDS = (
    "tenant_id",
    "entity_id",
    "event_id",
    "state_type",
    "event_time",
    "confidence",
    "scalar_names",
    "scalar_values",
)
_REPORT_FIELDS = (
    "target",
    "cache_key",
    "status",
    "window_start",
    "window_end",
    "observation_count",
    "investigation",
)


class _Values(BaseModel):
    model_config = ConfigDict(
        strict=True,
        extra="forbid",
        allow_inf_nan=False,
        hide_input_in_errors=True,
    )
    tenant_id: str
    entity_id: str
    event_id: str
    state_type: Literal["E2E_OBSERVATION"]
    event_time: str
    confidence: float
    scalar_names: list[str] = Field(min_length=3, max_length=4)
    scalar_values: list[float] = Field(min_length=3, max_length=4)

    def scalars(self) -> dict[str, float]:
        """Retain the complete adjusted-study feature set without collisions."""
        keys = set(self.scalar_names)
        if (
            len(keys) != len(self.scalar_names)
            or keys - {"z", "x", "y", "signal"}
            or not {"z", "x", "y"} <= keys
        ):
            raise ValueError("Invalid adjusted features")
        return {
            "confidence": self.confidence,
            **dict(zip(self.scalar_names, self.scalar_values, strict=True)),
        }


@dataclass(frozen=True, slots=True, repr=False)
class SignedRead:
    """Immutable serialized proposal. The request itself conveys no grant."""

    encoded: bytes

    @classmethod
    def from_metadata(
        cls,
        metadata: dict[str, JsonValue],
        symbol: str,
        prefix: str,
        fields: tuple[str, ...],
    ) -> "SignedRead":
        """Construct only a read, pinned to the declared scientific contract."""
        if metadata.get(prefix + "_symbol_key") != symbol:
            raise ValueError("Unexpected study contract")
        effect = GolEffect.model_validate(
            {
                "operation": "read",
                "target": symbol,
                "purpose": "causal_analysis",
                "destination": "causal_state",
                "instanceId": metadata.get(prefix + "_id"),
                "receipt": metadata.get(prefix + "_receipt"),
                "proposal": metadata.get(prefix + "_value"),
                "readFields": fields,
            }
        )
        if not effect.receipt or not effect.instance_id or not effect.proposal:
            raise ValueError("Incomplete read")
        if (
            not fields
            or len(set(fields)) != len(fields)
            or any(key not in effect.proposal for key in fields)
        ):
            raise ValueError("Missing or repeated signed projection field")
        result = cls(
            effect.model_dump_json(by_alias=True, exclude_none=True).encode()
        )
        expected = effect.model_dump(
            mode="json", by_alias=True, exclude_none=True
        )
        if json.dumps(result.request(), allow_nan=False) != json.dumps(
            expected, allow_nan=False
        ):
            raise ValueError("Study receipt proposal changed in transit")
        return result

    def request(self) -> dict[str, object]:
        """Return a fresh wire value for Gateway authentication."""
        return GolEffect.model_validate_json(self.encoded).model_dump(
            mode="json", by_alias=True, exclude_none=True
        )

    def admitted(self, instance: str | None = None) -> dict[str, JsonValue]:
        """Select only the fields of this exact proposal under its live permit."""
        effect = GolEffect.model_validate_json(self.encoded)
        if instance is not None and effect.instance_id != instance:
            raise ValueError("Foreign study instance")
        if not effect.proposal or not effect.read_fields:
            raise ValueError("Incomplete projection")
        try:
            return {key: effect.proposal[key] for key in effect.read_fields}
        except KeyError:
            raise ValueError("Missing admitted field") from None


@dataclass(frozen=True, slots=True, repr=False)
class ObservationRow:
    """Binding of a single authorized observation to its storage coordinates."""

    time: datetime
    kind: str
    entity: str
    event: str
    read: SignedRead

    @classmethod
    def parse(cls, row: tuple[object, ...], ontology: str) -> "ObservationRow":
        """Parse a database tuple without using its scalar values."""
        instant, kind, entity, event, metadata = _STATE.validate_python(
            row, strict=True
        )
        return cls(
            instant,
            kind,
            entity,
            event,
            SignedRead.from_metadata(
                metadata,
                ontology + "::ObservationState",
                "gol_state",
                _STATE_FIELDS,
            ),
        )

    def observation(self, tenant: str, entity: str) -> Observation:
        """Resolve the authorized scalar row or reject inconsistent scope."""
        point = _Values.model_validate(self.read.admitted())
        if (
            point.tenant_id != tenant
            or self.entity != entity
            or point.entity_id != entity
            or self.kind != point.state_type
            or point.event_id != self.event
            or self.time.utcoffset() != timedelta(0)
            or datetime.fromisoformat(point.event_time) != self.time
        ):
            raise ValueError("Observation identity changed")
        return Observation(
            observation_id=f"state:{self.event}:{self.kind}",
            graph_node_id=entity,
            observed_at=self.time.astimezone(UTC),
            observation_type=self.kind,
            scalar_values=point.scalars(),
        )


@dataclass(frozen=True, slots=True, repr=False)
class StudyRow:
    """Original signed Vision report candidate and its authoritative bounds."""

    start: datetime
    end: datetime
    read: SignedRead

    @classmethod
    def parse(cls, row: tuple[object, ...], ontology: str) -> "StudyRow":
        """Prepare the study read without trusting the stored summary."""
        start, end, metadata = _STUDY.validate_python(row, strict=True)
        return cls(
            start,
            end,
            SignedRead.from_metadata(
                metadata, ontology + "::CausalRun", "gol", _REPORT_FIELDS
            ),
        )

    def document(
        self, entity: str, run: str, instance: str, original_digest: bytes
    ) -> str:
        """Return the unchanged report under the admitted, exact read."""
        values = self.read.admitted(instance)
        expected: dict[str, JsonValue] = {
            "target": "entity:" + entity,
            "cache_key": run,
            "status": "success",
            "window_start": self.start.astimezone(UTC).isoformat(),
            "window_end": self.end.astimezone(UTC).isoformat(),
            "observation_count": "30",
        }
        report = values.pop("investigation")
        if values != expected or not isinstance(report, str) or not report:
            raise ValueError("Inconsistent historical study")
        if sha256(report.encode()).digest() != original_digest:
            raise ValueError("Study report changed since initial projection")
        return report
