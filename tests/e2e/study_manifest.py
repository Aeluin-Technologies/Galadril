"""Private projection of the signed rows of one adjusted Vision study.

SQL narrows the candidate set. Only Gateway can admit the actual receipt
and fields. Compare every coordinate to the admitted value before use.
"""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from struct import pack
from typing import Literal

from amarth.observations import Observation
from galadril_ontology import GolEffect
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    TypeAdapter,
    ValidationError,
)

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


_SINK = TypeAdapter(tuple[str, str, str, str, str])


class _Subject(BaseModel):
    """Bound the adjusted fixture at its producer, before any inference."""

    model_config = ConfigDict(
        strict=True,
        extra="forbid",
        allow_inf_nan=False,
        hide_input_in_errors=True,
    )
    cohort: Literal["alpha"]
    signal: float = Field(ge=0, le=1)
    outcome: float = Field(ge=0, le=1)
    decoy: bool
    measurements: dict[Literal["z", "x", "y"], float] = Field(
        min_length=3, max_length=3
    )


def _measurement_digest(z: float, x: float, y: float) -> bytes:
    """Commit to the ordered adjustment, treatment and outcome in binary64."""
    return sha256(pack("!ddd", z, x, y)).digest()


@dataclass(frozen=True, slots=True, repr=False)
class Upload:
    """One promoted subject object under fixture-owner custody, never a grant."""

    key: str
    digest: str
    size: int
    measurement: bytes

    @classmethod
    def capture(cls, key: str, content: bytes) -> "Upload":
        """Commit to the immutable payload that was staged, after promotion.

        Raises:
            ValueError: If the subject is malformed or outside the study.
        """
        try:
            subject = _Subject.model_validate_json(content)
        except ValidationError:
            raise ValueError("Malformed adjusted subject") from None
        if subject.decoy:
            raise ValueError("Unexpected decoy")
        values = subject.measurements
        return cls(
            key,
            sha256(content).hexdigest(),
            len(content),
            _measurement_digest(values["z"], values["x"], values["y"]),
        )

    def verify(self, scalars: dict[str, float]) -> None:
        """Check the three study inputs inside a successful state permit."""
        if self.measurement != _measurement_digest(
            scalars["z"], scalars["x"], scalars["y"]
        ):
            raise ValueError("Source measurement changed")

    def path(self, tenant: str, index: int) -> str:
        """Check the exact namespace, ordinal and bounded SHA-256 reference."""
        prefix = f"{tenant}/raw/default/"
        nonce, _, name = self.key.removeprefix(prefix).partition("/")
        if (
            not self.key.startswith(prefix)
            or re.fullmatch(r"[a-zA-Z0-9_-]+", nonce) is None
            or name != f"e2e-record-{index:02d}.txt"
            or re.fullmatch(r"[0-9a-f]{64}", self.digest) is None
            or type(self.size) is not int
            or self.size <= 0
        ):
            raise ValueError("Invalid study upload reference")
        return "s3://lake/" + self.key


def _instance(source: str, local: str) -> str:
    """Reconstruct Vision's GOL identifier without entering a worker context."""
    return (
        "gol:"
        + sha256(source.encode()).hexdigest()
        + ":"
        + sha256(local.encode()).hexdigest()
    )


def subject_manifest(
    tenant: str, command: str, uploads: tuple[Upload, ...]
) -> dict[str, Upload]:
    """Require the original dispatch and all 30 distinct positional paths.

    Raises:
        ValueError: If the review names a foreign or incomplete input set.
    """
    if len(uploads) != 30:
        raise ValueError("Incomplete subject roster")
    if command != "raw:" + uploads[0].key:
        raise ValueError("Foreign dispatch source")
    return {item.path(tenant, i): item for i, item in enumerate(uploads)}


def bind_sources(
    tenant: str,
    command: str,
    uploads: tuple[Upload, ...],
    sink_rows: Sequence[tuple[object, ...]],
    events: tuple[str, ...],
) -> dict[str, Upload]:
    """Bind the subject set without changing the order used by Amarth.

    The host supplies only the original promoted subjects and the corresponding
    completed sink records from one tenant and pipeline revision. No release
    or statistical evidence follows from these private metadata checks.

    Raises:
        ValueError: If any occurrence, bytes or source coordinates disagree.
    """
    if len(sink_rows) != 30 or len(events) != 30:
        raise ValueError("Incomplete source evidence")
    expected = subject_manifest(tenant, command, uploads)
    bound: dict[str, Upload] = {}
    records: set[str] = set()
    for row in sink_rows:
        try:
            path, digest, size, record, event = _SINK.validate_python(
                row, strict=True
            )
        except ValidationError:
            raise ValueError("Malformed private sink coordinates") from None
        item = expected.pop(path, None)
        if item is None or digest != item.digest or size != str(item.size):
            raise ValueError("Unexpected promoted payload")
        source = "raw:" + item.key
        if (
            not record
            or record in records
            or event != _instance(source, "evt_" + record)
        ):
            raise ValueError("Unexpected event occurrence")
        records.add(record)
        bound[event] = item
    if expected or len(bound) != 30 or set(events) != bound.keys():
        raise ValueError("Unexpected source selection")
    return bound


class SourceMismatch(ValueError):
    """The signed state and the independently selected source disagree."""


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

    def observation(
        self, tenant: str, entity: str, *, source: Upload | None = None
    ) -> Observation:
        """Resolve the authorized scalar row or reject inconsistent scope."""
        point = _Values.model_validate(self.read.admitted())
        if source is not None:
            local = (
                f"state:{entity}:{self.event}:{self.kind}:{point.event_time}"
            )
            if self.read.request().get("instanceId") != _instance(
                "raw:" + source.key, local
            ):
                raise SourceMismatch("Unexpected observation source")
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
        scalars = point.scalars()
        if source is not None:
            source.verify(scalars)
        return Observation(
            observation_id=f"state:{self.event}:{self.kind}",
            graph_node_id=entity,
            observed_at=self.time.astimezone(UTC),
            observation_type=self.kind,
            scalar_values=scalars,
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
