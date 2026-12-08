"""Loads immutable tenant DAGs through the Registry gRPC boundary."""

from __future__ import annotations

import re
from typing import cast

import grpc
import orjson
from galadril_registry_api import PipelineArtifact, RegistryClient
from structlog.stdlib import get_logger

from galadril_vision.common.config import VisionConfig

logger = get_logger(__name__)
_PIPELINE = re.compile(r"[A-Za-z0-9_-]{1,128}")
_REVISION = re.compile(r"[A-Za-z0-9_-]{20,128}")


class PipelineUnavailable(RuntimeError):
    """A runtime cannot obtain an exact validated tenant publication."""


class PipelinePending(PipelineUnavailable):
    """The requested publication or Registry is not available yet."""


async def load_published_pipeline(
    bootstrap: VisionConfig,
    tenant_id: str,
    pipeline_id: str,
    revision_id: str | None = None,
) -> VisionConfig:
    """Loads one current publication or an explicitly pinned revision."""
    _validate_scope(tenant_id, pipeline_id, revision_id)
    client = RegistryClient(bootstrap.registry)
    try:
        validation = await client.validate_tenants((tenant_id,))
        if len(validation) != 1 or validation[0].tenant_id != tenant_id:
            raise PipelineUnavailable("Invalid Registry tenant validation")
        if not validation[0].exists:
            raise PipelinePending("Pipeline tenant is unavailable")
        if revision_id is not None:
            artifact = await client.get_runtime_pipeline(
                tenant_id, pipeline_id, revision_id
            )
            if (
                artifact.pipeline_id != pipeline_id
                or artifact.revision_id != revision_id
            ):
                logger.warning("pipeline_publication_identity_mismatch")
                raise PipelineUnavailable(
                    "Registry publication identity mismatch"
                )
        else:
            artifacts = await client.list_published_pipelines(tenant_id)
            for artifact in artifacts:
                if artifact.pipeline_id == pipeline_id:
                    break
            else:
                raise PipelinePending("Published pipeline is unavailable")
        config = pipeline_from_artifact(bootstrap, tenant_id, artifact)
    except BaseException as error:
        try:
            await client.close()
        except Exception as cleanup_error:
            logger.warning(
                "pipeline_registry_close_failed",
                error_type=type(cleanup_error).__name__,
            )
        if isinstance(error, PipelineUnavailable) or not isinstance(
            error, Exception
        ):
            raise
        if isinstance(error, grpc.RpcError):
            if error.code() in (
                grpc.StatusCode.NOT_FOUND,
                grpc.StatusCode.UNAVAILABLE,
                grpc.StatusCode.DEADLINE_EXCEEDED,
            ):
                raise PipelinePending(
                    "Registry publication is unavailable"
                ) from error
            _log_failure(tenant_id, pipeline_id, error)
            raise PipelineUnavailable(
                "Registry rejected pipeline loading"
            ) from error
        _log_failure(tenant_id, pipeline_id, error)
        raise PipelineUnavailable(
            "Unable to load published pipeline"
        ) from error
    else:
        await client.close()
        return config


def pipeline_from_artifact(
    bootstrap: VisionConfig,
    tenant_id: str,
    artifact: PipelineArtifact,
) -> VisionConfig:
    """Builds execution settings without accepting artifact-side credentials."""
    _validate_scope(tenant_id, artifact.pipeline_id, artifact.revision_id)
    try:
        data = cast(object, orjson.loads(artifact.definition_json))
    except orjson.JSONDecodeError as error:
        raise PipelineUnavailable(
            "Invalid published pipeline definition"
        ) from error
    if not isinstance(data, dict):
        raise PipelineUnavailable("Invalid published pipeline definition")

    # The JSON decoder only produces string keys for object members.
    definition = cast(dict[str, object], data)
    config = VisionConfig.with_pipeline(bootstrap.model_dump(), definition)
    # Reuse the trusted process configuration for every pinned revision.
    config.connectors = bootstrap.connectors
    config.ray = bootstrap.ray
    config.identity_resolution = bootstrap.identity_resolution
    config.name = f"{tenant_id}/{artifact.pipeline_id}/{artifact.revision_id}"
    config.runtime_tenant_id = tenant_id
    config.runtime_pipeline_id = artifact.pipeline_id
    config.runtime_revision_id = artifact.revision_id
    logger.info(
        "pipeline_revision_loaded",
        tenant_id=tenant_id,
        pipeline_id=artifact.pipeline_id,
        revision_id=artifact.revision_id,
        steps=len(config.pipeline),
    )
    return config


def _validate_scope(
    tenant_id: str, pipeline_id: str, revision_id: str | None
) -> None:
    if (
        not _valid_tenant(tenant_id)
        or _PIPELINE.fullmatch(pipeline_id) is None
        or (
            revision_id is not None and _REVISION.fullmatch(revision_id) is None
        )
    ):
        raise PipelineUnavailable("Invalid pipeline deployment scope")


def _valid_tenant(value: str) -> bool:
    """Checks one tenant segment without a shared permissive regex."""
    return (
        1 <= len(value) <= 64
        and value.isascii()
        and all(character.isalnum() or character in "_-" for character in value)
    )


def _log_failure(tenant_id: str, pipeline_id: str, error: Exception) -> None:
    logger.error(
        "pipeline_revision_load_failed",
        tenant_id=tenant_id,
        pipeline_id=pipeline_id,
        error_type=type(error).__name__,
    )
