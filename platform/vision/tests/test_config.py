"""Unit tests for galadril-vision multi-tenant configuration models."""

from __future__ import annotations

from pathlib import Path

import pytest
from galadril_vision.common.config import (
    IdentityResolutionConfig,
    RayConfig,
    VisionConfig,
)
from pydantic import ValidationError


def test_vision_config_inference_uses_dedicated_models_bucket() -> None:
    """Ensures raw assets and model artifacts use separate buckets."""
    cfg = VisionConfig.model_validate(
        {
            "name": "test-vision",
            "connectors": {
                "kafka": {
                    "brokers": ["localhost:9092"],
                    "schema_registry": "http://schema-registry:8081",
                    "consumer_group": "vision-test",
                },
                "s3": {
                    "endpoint": "http://minio:9000",
                    "access_key": "access",
                    "secret_key": "secret",
                    "region": "us-east-1",
                    "bucket": "vision-data",
                    "models_bucket": "models",
                    "config_bucket": "tenant-pipelines",  # Added multi-tenant property
                },
                "postgres": {
                    "database": "galadril",
                    "host": "postgres",
                    "user": "galadril",
                    "password": "galadril",
                },
                "spicedb": {
                    "endpoint": "http://spicedb:50051",
                    "token": "token",
                },
            },
        }
    )

    # Validate your existing storage boundaries
    assert cfg.raw_store.bucket == "vision-data"
    assert cfg.raw_store.prefix == ""

    models_store = cfg.models_store
    inference_store = cfg.inference

    assert models_store.bucket == "models"
    assert models_store.prefix == ""
    assert inference_store.bucket == "models"
    assert inference_store.prefix == ""

    assert hasattr(cfg.connectors.s3, "config_bucket"), (
        "S3ConnectorConfig missing config_bucket field"
    )
    assert cfg.connectors.s3.config_bucket == "tenant-pipelines"


def test_vision_config_provides_default_config_bucket() -> None:
    """Ensures a fallback config_bucket value is assigned if omitted by an infrastructure layout."""
    cfg = VisionConfig.model_validate(
        {
            "name": "test-vision-fallback",
            "connectors": {
                "kafka": {
                    "brokers": ["localhost:9092"],
                    "schema_registry": "http://schema-registry:8081",
                    "consumer_group": "vision-test",
                },
                "s3": {
                    "endpoint": "http://minio:9000",
                    "access_key": "access",
                    "secret_key": "secret",
                    "region": "us-east-1",
                    "bucket": "vision-data",
                    # config_bucket omitted intentionally.
                },
                "postgres": {
                    "database": "galadril",
                    "host": "postgres",
                    "user": "galadril",
                    "password": "galadril",
                },
                "spicedb": {
                    "endpoint": "http://spicedb:50051",
                    "token": "token",
                },
            },
        }
    )

    assert cfg.connectors.s3.config_bucket == "config"


def test_vision_config_loads_ray_and_graph_settings() -> None:
    """Ensures Ray actors receive YAML-backed runtime and graph settings."""
    cfg = VisionConfig.model_validate(
        {
            "name": "test-vision-runtime",
            "connectors": {
                "kafka": {
                    "brokers": ["localhost:9092"],
                    "schema_registry": "http://schema-registry:8081",
                    "consumer_group": "vision-test",
                },
                "s3": {
                    "endpoint": "http://minio:9000",
                    "access_key": "access",
                    "secret_key": "secret",
                    "region": "us-east-1",
                    "bucket": "vision-data",
                },
                "postgres": {
                    "database": "galadril",
                    "host": "postgres",
                    "user": "galadril",
                    "password": "galadril",
                },
                "spicedb": {
                    "endpoint": "http://spicedb:50051",
                    "token": "token",
                },
            },
            "ray": {"num_cpus": 4},
            "graph": {"name": "vision_graph"},
        }
    )

    assert cfg.ray.num_cpus == 4
    assert cfg.graph == {"name": "vision_graph"}


def test_ray_config_accepts_ray_client_address() -> None:
    """Accepts a private External Ray endpoint exposed through Ray Client."""
    config = RayConfig.model_validate(
        {"address": "ray://galadril-ray-head-svc:10001"}
    )

    assert config.address == "ray://galadril-ray-head-svc:10001"


@pytest.mark.parametrize(
    "address",
    [
        "ray-head:10001",
        "http://ray-head:10001",
        "ray://ray-head",
        "ray://ray-head:0",
    ],
)
def test_ray_config_rejects_invalid_cluster_address(address: str) -> None:
    """Rejects endpoints that cannot establish a Ray Client connection."""
    with pytest.raises(ValidationError, match="Ray address"):
        RayConfig.model_validate({"address": address})


def test_identity_resolution_config_bounds_calibration_and_h3() -> None:
    """Validates safe native runtime defaults and bounded H3 parameters."""
    config = IdentityResolutionConfig()

    assert config.enabled is True
    assert config.candidate_top_k == 8
    assert config.h3_resolution == 9
    assert config.vector_similarity_midpoint == 0.85

    with pytest.raises(ValidationError):
        IdentityResolutionConfig(h3_resolution=16)
    with pytest.raises(ValidationError):
        IdentityResolutionConfig(probability_epsilon=0.5)


def test_identity_resolution_requires_single_actor_owner() -> None:
    """Rejects identity ID allocation across independent actor runtimes."""
    base = {
        "name": "identity-owner-test",
        "connectors": {
            "kafka": {
                "brokers": ["localhost:9092"],
                "schema_registry": "http://localhost:8081",
                "consumer_group": "test",
            },
            "s3": {
                "endpoint": "http://localhost:9000",
                "access_key": "test",
                "secret_key": "test",
                "region": "us-east-1",
                "bucket": "raw",
            },
            "postgres": {
                "database": "test",
                "host": "localhost:5432",
                "user": "test",
                "password": "test",
            },
            "spicedb": {"endpoint": "localhost:50051", "token": "test"},
        },
        "ray": {"actor_replicas": 2},
    }

    with pytest.raises(ValidationError, match="actor_replicas=1"):
        VisionConfig.model_validate(base)

    base["identity_resolution"] = {"enabled": False}
    config = VisionConfig.model_validate(base)
    assert config.ray.actor_replicas == 2


def test_separate_pipeline_cannot_override_service_credentials() -> None:
    """Tenant documents cannot supply privileged connector settings."""
    with pytest.raises(ValueError, match="connectors"):
        VisionConfig.with_pipeline({}, {"name": "bad", "connectors": {}})


def test_split_configuration_preserves_service_settings() -> None:
    """Only DAG fields are composed into the trusted bootstrap configuration."""
    bootstrap = {
        "name": "service",
        "connectors": {
            "kafka": {
                "brokers": ["kafka:9092"],
                "schema_registry": "http://kafka:8081",
                "consumer_group": "test",
            },
            "s3": {
                "endpoint": "http://s3:9000",
                "access_key": "a",
                "secret_key": "b",
                "region": "us-east-1",
                "bucket": "raw",
            },
            "postgres": {
                "database": "test",
                "host": "postgres",
                "user": "app",
                "password": "secret",
            },
            "spicedb": {"endpoint": "spicedb:50051", "token": "secret"},
        },
    }
    config = VisionConfig.with_pipeline(
        bootstrap, {"name": "example", "sources": [], "pipeline": []}
    )
    assert config.name == "example"
    assert config.postgres.user == "app"


def test_yaml_pipeline_rejects_non_string_keys(tmp_path: Path) -> None:
    pipeline = tmp_path / "pipeline.yaml"
    pipeline.write_text("1: unexpected\nname: daily\n", encoding="utf-8")

    with pytest.raises(ValueError, match="Pipeline configuration.*string keys"):
        VisionConfig.from_yaml(
            "infrastructure/docker/connectors.yaml", str(pipeline)
        )


def test_official_configuration_files_form_a_valid_pipeline() -> None:
    config = VisionConfig.from_yaml(
        "infrastructure/docker/connectors.yaml",
        "infrastructure/configuration/pipeline.yaml",
    )
    pipeline = config.to_pipeline_config()
    assert pipeline.name == "track_criminals"
    assert len(pipeline.sources) == 2
    assert len(pipeline.pipeline) == 4


def test_gol_endpoint_comes_from_operator_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GOL_GATEWAY_ENDPOINT", "http://gateway:8081")
    config = VisionConfig.model_construct()
    assert config.gol_gateway_endpoint == "http://gateway:8081"


def test_gol_worker_key_is_an_operator_only_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Tenant pipeline documents cannot replace the workload credential path."""
    monkeypatch.setenv("GOL_WORKER_KEY_PATH", "/run/secrets/gol_worker_key")
    assert (
        VisionConfig.model_fields["gol_worker_key_path"].get_default(
            call_default_factory=True
        )
        == "/run/secrets/gol_worker_key"
    )
    with pytest.raises(ValueError):
        VisionConfig.with_pipeline({}, {"gol_worker_key_path": "/tmp/attacker"})


@pytest.mark.parametrize(
    ("variable", "value", "field"),
    [
        ("GOL_WORKER_KEY_PATH", "relative/key", "gol_worker_key_path"),
        ("GOL_GATEWAY_ENDPOINT", "invalid-origin", "gol_gateway_endpoint"),
    ],
)
def test_operator_gol_defaults_are_validated(
    monkeypatch: pytest.MonkeyPatch, variable: str, value: str, field: str
) -> None:
    monkeypatch.setenv(variable, value)

    with pytest.raises(ValidationError, match=field):
        VisionConfig.from_yaml("infrastructure/docker/connectors.yaml")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
