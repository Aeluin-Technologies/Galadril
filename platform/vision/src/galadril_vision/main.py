"""FastStream service entry point for role-specific pipeline workers."""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass

from faststream import FastStream
from galadril_registry_api import RegistryClient
from structlog.stdlib import get_logger

from galadril_vision.common.config import VisionConfig
from galadril_vision.common.pipelines import (
    pipeline_from_artifact,
    wait_for_published_pipeline,
)
from galadril_vision.runtime import configure_runtime, prepare_database
from galadril_vision.streaming.app import (
    ServiceRole,
    build_stream_app,
)
from galadril_vision.telemetry.logging import configure_logging
from galadril_vision.telemetry.tracing import (
    configure_telemetry,
    shutdown_telemetry,
)

logger = get_logger("main")


def discovery_tenants(value: str) -> tuple[str, ...]:
    """Validates an optional operator restriction on Registry discovery."""
    tenants = tuple(
        dict.fromkeys(item.strip() for item in value.split(",") if item.strip())
    )
    if (
        not tenants
        or len(tenants) > 100
        or any(
            re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tenant) is None
            for tenant in tenants
        )
    ):
        raise ValueError(
            "Discovery requires 1 to 100 explicit tenant identities"
        )
    return tenants


@dataclass(frozen=True, slots=True)
class _PublicationRun:
    """Owns the FastStream task for one set of published revisions."""

    app: FastStream
    task: asyncio.Task[None]
    ready: asyncio.Event

    @classmethod
    def start(cls, app: FastStream) -> _PublicationRun:
        """Starts the application and marks completed startup on its loop."""
        ready = asyncio.Event()

        async def mark_ready() -> None:
            ready.set()

        app.after_startup(mark_ready)
        task = asyncio.create_task(app.run())
        return cls(app, task, ready)

    async def retire(self) -> None:
        """Joins FastStream shutdown before a replacement takes ownership.

        A running application handles the exit request through its shutdown
        hooks. Cancelling an application that is still starting joins startup
        before its lifespan releases partially acquired resources.

        Raises:
            asyncio.CancelledError: If the supervisor is cancelled after
                requesting retirement. The application is still joined.
            Exception: If the application fails during retirement.
        """
        already_finished = self.task.done()
        if not already_finished:
            if self.ready.is_set():
                self.app.exit()
            else:
                self.task.cancel()

        joined = asyncio.gather(self.task, return_exceptions=True)
        try:
            (outcome,) = await asyncio.shield(joined)
        except asyncio.CancelledError:
            # Interrupting this join would abandon the only shutdown owner.
            await joined
            raise

        if not already_finished and isinstance(outcome, Exception):
            raise outcome


async def serve_publications(
    config: VisionConfig, role: ServiceRole, tenants: tuple[str, ...] | None
) -> None:
    """Reload a shared consumer only when immutable deployed revisions change."""
    client = RegistryClient(config.registry)
    consumer: _PublicationRun | None = None
    current: tuple[tuple[str, str, str], ...] = ()
    try:
        while True:
            try:
                discovered = (
                    tenants
                    if tenants is not None
                    else await client.list_tenants()
                )
                found = [
                    (tenant, artifact)
                    for tenant in discovered
                    for artifact in await client.list_published_pipelines(
                        tenant
                    )
                ]
            except Exception as error:
                logger.warning(
                    "pipeline.discovery.unavailable",
                    error_type=type(error).__name__,
                )
                await asyncio.sleep(5)
                continue
            identities = tuple(
                sorted(
                    (tenant, artifact.pipeline_id, artifact.revision_id)
                    for tenant, artifact in found
                )
            )
            task = consumer.task if consumer is not None else None
            if identities != current or task is not None and task.done():
                if task is not None and task.done() and not task.cancelled():
                    error = task.exception()
                    if error is not None:
                        logger.error(
                            "pipeline.runtime.failed",
                            error_type=type(error).__name__,
                        )
                pipelines = tuple(
                    pipeline_from_artifact(config, tenant, artifact)
                    for tenant, artifact in found
                )
                if consumer is not None:
                    previous, consumer = consumer, None
                    await previous.retire()
                if pipelines:
                    app = build_stream_app(
                        config, role=role, pipelines=pipelines
                    )
                    consumer = _PublicationRun.start(app)
                current = identities
                logger.info(
                    "pipeline.discovery.updated",
                    pipelines=len(pipelines),
                    tenants=len(discovered),
                )
            await asyncio.sleep(5)
    except BaseException:
        try:
            if consumer is not None:
                await consumer.retire()
        except Exception as error:
            logger.warning(
                "pipeline.runtime.stop_failed",
                error_type=type(error).__name__,
            )
        finally:
            try:
                await client.close()
            except Exception as error:
                logger.warning(
                    "pipeline.discovery.close_failed",
                    error_type=type(error).__name__,
                )
        raise


def create_app(
    config_path: str,
    role: ServiceRole,
    pipeline_path: str | None = None,
) -> FastStream:
    """Loads validated settings and creates the instrumented FastStream app."""
    config = (
        VisionConfig.from_yaml(config_path, pipeline_path)
        if pipeline_path
        else VisionConfig.from_yaml(config_path)
    )
    configure_runtime(config, service_name="galadril-vision")
    return build_stream_app(config, role=role)


class _Arguments(argparse.Namespace):
    """Expose the values populated by the command-line parser."""

    bootstrap_config: str
    role: ServiceRole
    pipeline_config: str | None
    prepare_database_only: bool
    discover_tenants: str | None
    tenant_id: str | None
    pipeline_id: str | None
    revision_id: str | None


async def main(argv: Sequence[str] | None = None) -> None:
    """Runs the role-specific FastStream broker lifecycle."""
    parser = argparse.ArgumentParser(
        description="Run a Galadril FastStream pipeline service."
    )
    parser.add_argument(
        "--bootstrap-config",
        default=os.getenv(
            "VISION_BOOTSTRAP_PATH", "/etc/galadril/connectors.yaml"
        ),
        help="Path to trusted service connector settings.",
    )
    parser.add_argument(
        "--role",
        type=ServiceRole,
        choices=tuple(ServiceRole),
        default=ServiceRole(os.getenv("PIPELINE_ROLE", ServiceRole.ALL.value)),
        help="Role to run: ingress, cpu, gpu, causal, or all.",
    )
    parser.add_argument(
        "--pipeline-config",
        help="Explicit local example DAG; not tenant database discovery.",
    )
    parser.add_argument(
        "--prepare-database-only",
        action="store_true",
        help="Provision operational tables and exit without loading a pipeline.",
    )
    parser.add_argument(
        "--discover-tenants",
        default=os.getenv("VISION_TENANT_IDS"),
        help="Optional tenant restriction; otherwise Registry discovers all initialized tenants.",
    )
    parser.add_argument(
        "--tenant-id",
        default=os.getenv("VISION_TENANT_ID"),
        help="Tenant owning the Registry pipeline loaded by this worker.",
    )
    parser.add_argument(
        "--pipeline-id",
        default=os.getenv("VISION_PIPELINE_ID"),
        help="Published Registry pipeline loaded by this worker.",
    )
    parser.add_argument(
        "--revision-id",
        default=os.getenv("VISION_PIPELINE_REVISION"),
        help="Optional immutable Registry revision.",
    )
    args = _Arguments()
    parser.parse_args(argv, namespace=args)
    if args.prepare_database_only:
        config = await asyncio.to_thread(
            VisionConfig.from_yaml, args.bootstrap_config
        )
        configure_runtime(config, service_name="galadril-vision")
        await prepare_database(config)
        return
    if args.pipeline_config:
        config = await asyncio.to_thread(
            VisionConfig.from_yaml, args.bootstrap_config, args.pipeline_config
        )
        configure_runtime(config, service_name="galadril-vision")
        pipelines = None
    else:
        config = await asyncio.to_thread(
            VisionConfig.from_yaml, args.bootstrap_config
        )
        if args.discover_tenants or (
            args.tenant_id is None
            and args.pipeline_id is None
            and args.revision_id is None
        ):
            tenants = (
                discovery_tenants(args.discover_tenants)
                if args.discover_tenants
                else None
            )
            configure_runtime(config, service_name="galadril-vision")
            await prepare_database(config)
            await serve_publications(config, args.role, tenants)
            return
        if args.tenant_id is None or args.pipeline_id is None:
            parser.error(
                "--tenant-id and --pipeline-id are required without --pipeline-config"
            )
        configure_runtime(config, service_name="galadril-vision")
        await prepare_database(config)
        pipelines = (
            await wait_for_published_pipeline(
                config,
                args.tenant_id,
                args.pipeline_id,
                args.revision_id,
            ),
        )
    app = (
        build_stream_app(config, role=args.role)
        if pipelines is None
        else build_stream_app(config, role=args.role, pipelines=pipelines)
    )
    await app.run()


if __name__ == "__main__":
    _tracer_provider, _meter_provider, logger_provider = configure_telemetry(
        service_name="galadril-vision",
        environment=os.getenv("DEPLOYMENT_ENVIRONMENT", "development"),
        version=os.getenv("OTEL_SERVICE_VERSION", "0.1.0"),
        otlp_endpoint=os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"),
        otlp_insecure=os.getenv("OTEL_EXPORTER_OTLP_INSECURE", "true").lower()
        == "true",
    )
    configure_logging(
        default_level=os.getenv("LOG_LEVEL", "INFO"),
        enable_json_format=True,
        otlp_logger_provider=logger_provider,
    )
    try:
        import uvloop

        uvloop.run(main())
    except Exception as error:
        logger.error("fatal_error", error=str(error))
        sys.exit(1)
    finally:
        shutdown_telemetry()
