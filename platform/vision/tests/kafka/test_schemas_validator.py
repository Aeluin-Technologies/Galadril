"""Unit tests targeting FastStream payload normalization."""

from datetime import UTC, datetime

import pytest
from galadril_vision.common.schemas import CanonicalRecord
from galadril_vision.common.types import EventType
from galadril_vision.connectors.kafka.schemas import EventNormalizer


def _trusted_authz(tenant_id: str) -> dict[str, object]:
    """Builds the minimum Intake-established authorization envelope."""
    raw_resource = f"raw:{tenant_id}/source/object"
    return {
        "tenant_id": tenant_id,
        "source_principal": "service:intake",
        "execution_identity": "service:intake",
        "authentication_provenance": "https://issuer.example",
        "delegation_id": "delegation-test",
        "requested_permission": "materialize",
        "requested_resource": raw_resource,
        "tuples": [
            {
                "resource": raw_resource,
                "relation": "parent",
                "subject": f"tenant:{tenant_id}",
            }
        ],
    }


def _legacy_record(
    source: str = "image_source", **fields: object
) -> CanonicalRecord:
    payload = {"id": "record", "authz": _trusted_authz("tn-1"), **fields}
    return CanonicalRecord.model_validate(
        EventNormalizer.normalize(payload, source)
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("image_source", "image"),
        ("AUDIO_SOURCE", "audio"),
        ("custom_pipeline_source", "data"),
    ],
)
def test_input_type_extraction_from_source_string(
    source: str, expected: str
) -> None:
    assert _legacy_record(source).input_type == expected


def test_event_normalizer_tenant_id_extraction() -> None:
    assert _legacy_record(tenant_id="tn-1").tenant_id == "tn-1"

    with pytest.raises(ValueError, match="tenant_id is required"):
        _legacy_record(authz=None)

    with pytest.raises(ValueError, match="tenant_id mismatch"):
        _legacy_record(tenant_id="tn-2")


def test_event_normalizer_timestamp_parsing() -> None:
    instant = datetime(2026, 3, 29, 12, 0, tzinfo=UTC)
    for value in (
        instant,
        instant.replace(tzinfo=None),
        1774785600000,
        "2026-03-29T12:00:00Z",
    ):
        normalized = EventNormalizer.normalize(
            {"authz": _trusted_authz("tn-1"), "timestamp": value},
            "image_source",
        )
        assert normalized["timestamp"] == instant

    before = datetime.now(UTC)
    observed = _legacy_record().timestamp
    assert before <= observed <= datetime.now(UTC)


def test_event_normalizer_geospatial_center_approximation() -> None:
    bbox = {
        "top_left_lat": 10.0,
        "top_left_lon": 20.0,
        "bottom_right_lat": 0.0,
        "bottom_right_lon": 10.0,
    }
    spatial = _legacy_record(geometry=bbox).spatial
    assert spatial is not None
    assert (spatial.latitude, spatial.longitude) == (5.0, 15.0)
    assert _legacy_record(geometry={"bad_key": 1.0}).spatial is None
    assert _legacy_record(geometry=None).spatial is None


def test_event_normalizer_normalize_mapping_variations() -> None:
    """Verifies semantic engine assignments and key cleanups matching registered input types."""
    base_payload = {
        "id": "uuid-1",
        "tenant_id": "t1",
        "timestamp": 1774785600000,
        "ingested_at": 1774785600000,
        "source": "sensor-a",
        "authz": _trusted_authz("t1"),
        "geometry": {
            "top_left_lat": 4.0,
            "top_left_lon": 4.0,
            "bottom_right_lat": 2.0,
            "bottom_right_lon": 2.0,
        },
    }

    ctx_image = EventNormalizer.normalize(base_payload, "image_source")
    assert ctx_image["event_type"] == EventType.OBSERVATION.value
    record = CanonicalRecord.model_validate(ctx_image)
    assert record.spatial is not None
    assert record.spatial.latitude == 3.0
    assert record.spatial.longitude == 3.0
    assert record.spatial.accuracy_meters > 0.0

    ctx_text = EventNormalizer.normalize(base_payload, "text_source")
    assert ctx_text["event_type"] == EventType.DOCUMENT_PUBLISHED.value

    ctx_unknown = EventNormalizer.normalize(base_payload, "UNKNOWN")
    assert ctx_unknown["event_type"] == EventType.OBSERVATION.value


def test_event_normalizer_rejects_forged_or_missing_security_context() -> None:
    """Rejects missing lineage and cross-tenant authorization resources."""
    payload: dict[str, object] = {
        "id": "uuid-1",
        "tenant_id": "tenant-a",
        "timestamp": 1774785600000,
        "ingested_at": 1774785600000,
        "source": "sensor-a",
    }
    with pytest.raises(ValueError, match="trusted authz context is required"):
        EventNormalizer.normalize(payload, "image_source")

    payload["authz"] = _trusted_authz("tenant-b")
    with pytest.raises(ValueError, match="tenant_id mismatch"):
        EventNormalizer.normalize(payload, "image_source")

    payload["authz"] = _trusted_authz("tenant-a")
    authz = payload["authz"]
    assert isinstance(authz, dict)
    authz["source_principal"] = "service:attacker"
    with pytest.raises(ValueError, match="not established by Intake"):
        EventNormalizer.normalize(payload, "image_source")


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("execution_identity", "service:gateway", "execution identity"),
        ("authentication_provenance", "", "provenance"),
        ("delegation_id", "", "delegation"),
        ("requested_permission", "view", "materialize permission"),
        ("requested_resource", "raw:tenant-b/object", "tenant scoped"),
        ("tuples", [], "relationship set"),
        (
            "tuples",
            [
                {
                    "resource": "raw:tenant-b/object",
                    "relation": "parent",
                    "subject": "tenant:tenant-b",
                }
            ],
            "cross-tenant",
        ),
        (
            "tuples",
            [
                {
                    "resource": "raw:tenant-a/object",
                    "relation": "administrator",
                    "subject": "user:mallory",
                }
            ],
            "not owned by Vision",
        ),
        (
            "tuples",
            [
                {
                    "resource": "raw:tenant-a/object",
                    "relation": [],
                    "subject": "tenant:tenant-a",
                }
            ],
            "not owned by Vision",
        ),
    ],
)
def test_event_normalizer_rejects_each_invalid_security_field(
    field: str,
    value: object,
    message: str,
) -> None:
    """Proves every field in the trusted envelope fails closed independently."""
    payload: dict[str, object] = {
        "id": "uuid-1",
        "tenant_id": "tenant-a",
        "timestamp": 1_774_785_600_000,
        "ingested_at": 1_774_785_600_000,
        "source": "sensor-a",
        "authz": _trusted_authz("tenant-a"),
    }
    authz = payload["authz"]
    assert isinstance(authz, dict)
    authz[field] = value
    with pytest.raises(ValueError, match=message):
        EventNormalizer.normalize(payload, "image_source")


def test_event_normalizer_preserves_li_eskg_observation_contract() -> None:
    """Carries lineage, both clocks, input type, and uncertainty into commands."""
    payload: dict[str, object] = {
        "id": "legacy-id",
        "authz": {
            **_trusted_authz("alpha"),
            "tenant": "tenant:alpha",
        },
        "observation": {
            "observation_id": "obs-stable-1",
            "source": {
                "source_id": "camera-east",
                "source_kind": "camera",
                "sensor_id": "cam-1",
                "sensor_type": "rgb",
                "device_id": None,
                "capture_id": "capture-9",
                "sequence_number": 4,
                "original_filename": "frame.jpg",
                "bucket": "bronze",
                "object_key": "alpha/frame.jpg",
            },
            "input_type": "IMAGE",
            "event_time": 1774785600000,
            "event_time_end": None,
            "ingestion_time": 1774785600100,
            "payload": {
                "uri": "s3://bronze/alpha/frame.jpg",
                "media_type": "image/jpeg",
                "size_bytes": 123,
                "content_hash": "etag-1",
                "hash_algorithm": "S3_ETAG",
                "encoding": None,
                "byte_offset": None,
                "byte_length": None,
            },
            "quality": {
                "confidence": 0.91,
                "calibration_id": "cal-v2",
                "localization_confidence": 0.87,
                "signal_to_noise_db": None,
                "sample_rate_hz": None,
                "frame_index": 4,
                "text_span_start": None,
                "text_span_end": None,
                "covariance": [1.0, 0.0, 0.0, 1.0],
                "attributes": {},
            },
            "spatial": {
                "reference_system": "WGS84",
                "latitude": 51.5,
                "longitude": -0.1,
                "altitude_meters": None,
                "accuracy_meters": 2.5,
                "geometry_wkt": None,
                "covariance": [1.0, 0.0, 0.0, 1.0],
            },
            "lineage": {
                "ingestion_id": "ing-1",
                "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
                "span_id": "00f067aa0ba902b7",
                "traceparent": "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01",
                "tracestate": None,
                "source_event_id": "s3:ObjectCreated:Put",
                "correlation_id": "source-object-1",
                "schema_version": "3.0.0",
                "parent_observation_ids": [],
                "supersedes_observation_id": None,
                "idempotency_key": "obs-stable-1",
            },
            "fragment_id": "detection:0",
            "concurrent_group_id": "capture-9",
        },
    }

    normalized = EventNormalizer.normalize(payload, "image_source")
    record = CanonicalRecord.model_validate(normalized)

    assert record.record_id == "obs-stable-1"
    assert record.input_type == "image"
    assert record.modality == "data"
    assert record.source_metadata is not None
    assert record.source_metadata.sensor_id == "cam-1"
    assert record.payload_ref is not None
    assert record.payload_ref.content_hash == "etag-1"
    assert record.quality.covariance == (1.0, 0.0, 0.0, 1.0)
    assert record.lineage is not None
    assert record.concurrent_group_id == "capture-9"
    assert record.spatial is not None
    assert record.spatial.accuracy_meters == 2.5
    assert record.spatial.covariance == (1.0, 0.0, 0.0, 1.0)


def test_gol_admission_is_preserved_separately_from_model_payloads() -> None:
    authz = {**_trusted_authz("tenant-a"), "gol_admission": "server-admission"}
    payload = {
        "id": "observation",
        "tenant_id": "tenant-a",
        "source": "input",
        "storage_path": "s3://lake/tenant-a/source/object",
        "authz": authz,
    }
    record = CanonicalRecord.model_validate(
        EventNormalizer.normalize(payload, "text_source")
    )
    assert record.admission == "server-admission"
    assert "admission" not in record.model_dump()
    normalized_authz = record.raw_payload["authz"]
    assert isinstance(normalized_authz, dict)
    assert "gol_admission" not in normalized_authz
    assert authz["gol_admission"] == "server-admission"


def test_gol_admission_rejects_unbounded_handles_and_wrong_source_object() -> (
    None
):
    for handle, uri in (
        ("x" * 4097, "s3://lake/tenant-a/source/object"),
        ("server-admission", "s3://lake/tenant-a/source/different"),
    ):
        payload = {
            "id": "o",
            "tenant_id": "tenant-a",
            "source": "input",
            "storage_path": uri,
            "authz": {**_trusted_authz("tenant-a"), "gol_admission": handle},
        }
        with pytest.raises(ValueError):
            CanonicalRecord.model_validate(
                EventNormalizer.normalize(payload, "text_source")
            )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
