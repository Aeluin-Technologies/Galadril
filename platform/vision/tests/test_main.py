"""Tests for the role-specific FastStream service entry point."""

from __future__ import annotations

import asyncio
from functools import partial
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from galadril_vision.common.config import VisionConfig
from galadril_vision.main import create_app, main
from galadril_vision.streaming.app import ServiceRole


def _vision_config() -> VisionConfig:
    """Builds a minimal validated service configuration."""
    return VisionConfig.model_validate(
        {
            "name": "vision-test",
            "connectors": {
                "kafka": {
                    "brokers": ["kafka:9092"],
                    "schema_registry": "http://schema-registry:8081",
                    "consumer_group": "vision-tests",
                },
                "s3": {
                    "endpoint": "http://minio:9000",
                    "access_key": "access",
                    "secret_key": "secret",
                    "region": "eu-west-3",
                    "bucket": "raw",
                },
                "postgres": {
                    "database": "vision",
                    "host": "postgres:6432",
                    "user": "vision",
                    "password": "secret",
                },
                "spicedb": {
                    "endpoint": "spicedb:50051",
                    "token": "token",
                },
            },
            "sources": [
                {
                    "id": "raw-events",
                    "topic": "raw",
                    "match_pattern": ".*",
                    "schema_path": "schemas/raw.avsc",
                }
            ],
        }
    )


def test_create_app_configures_runtime_and_role() -> None:
    """Wires validated config into the selected FastStream role."""
    config = _vision_config()
    expected_app = MagicMock()
    with (
        patch.object(VisionConfig, "from_yaml", return_value=config) as load,
        patch("galadril_vision.main.configure_runtime") as runtime,
        patch(
            "galadril_vision.main.build_stream_app",
            return_value=expected_app,
        ) as build,
    ):
        app = create_app("/deployment/connectors.yaml", ServiceRole.GPU)

    assert app is expected_app
    load.assert_called_once_with("/deployment/connectors.yaml")
    runtime.assert_called_once_with(config, service_name="galadril-vision")
    build.assert_called_once_with(config, role=ServiceRole.GPU)


def test_main_runs_faststream_broker_lifecycle() -> None:
    """Starts FastStream directly without an embedded HTTP server."""
    app = MagicMock()
    run_app = AsyncMock()
    app.run = run_app
    config = _vision_config()
    with (
        patch.object(VisionConfig, "from_yaml", return_value=config) as load,
        patch("galadril_vision.main.configure_runtime"),
        patch(
            "galadril_vision.main.build_stream_app", return_value=app
        ) as factory,
    ):
        asyncio.run(
            main(
                [
                    "--bootstrap-config",
                    "/deployment/connectors.yaml",
                    "--pipeline-config",
                    "/deployment/pipeline.example.yaml",
                    "--role",
                    "cpu",
                ]
            )
        )

    load.assert_called_once_with(
        "/deployment/connectors.yaml", "/deployment/pipeline.example.yaml"
    )
    factory.assert_called_once_with(config, role=ServiceRole.CPU)
    run_app.assert_awaited_once_with()


def test_main_loads_only_the_requested_tenant_pipeline() -> None:
    """Production startup resolves one explicitly scoped Registry pipeline."""
    app = MagicMock()
    run_app = AsyncMock()
    app.run = run_app
    bootstrap = _vision_config()
    published = _vision_config()
    published.name = "tenant_a/daily/aaaaaaaa"
    with (
        patch.object(VisionConfig, "from_yaml", return_value=bootstrap),
        patch(
            "galadril_vision.main.prepare_database", AsyncMock(), create=True
        ) as prepare,
        patch(
            "galadril_vision.main.wait_for_published_pipeline",
            AsyncMock(return_value=published),
        ) as load,
        patch("galadril_vision.main.configure_runtime") as configure,
        patch(
            "galadril_vision.main.build_stream_app", return_value=app
        ) as factory,
    ):
        asyncio.run(
            main(
                [
                    "--bootstrap-config",
                    "/deployment/connectors.yaml",
                    "--role",
                    "all",
                    "--tenant-id",
                    "tenant_a",
                    "--pipeline-id",
                    "daily",
                    "--revision-id",
                    "aaaaaaaaaaaaaaaaaaaa",
                ]
            )
        )

    load.assert_awaited_once_with(
        bootstrap, "tenant_a", "daily", "aaaaaaaaaaaaaaaaaaaa"
    )
    configure.assert_called_once_with(bootstrap, service_name="galadril-vision")
    prepare.assert_awaited_once_with(bootstrap)
    factory.assert_called_once_with(
        bootstrap,
        role=ServiceRole.ALL,
        pipelines=(published,),
    )
    run_app.assert_awaited_once_with()


def test_database_preparation_does_not_require_a_published_pipeline() -> None:
    config = _vision_config()
    with (
        patch.object(VisionConfig, "from_yaml", return_value=config),
        patch("galadril_vision.main.configure_runtime"),
        patch("galadril_vision.main.prepare_database", AsyncMock()) as prepare,
        patch(
            "galadril_vision.main.wait_for_published_pipeline", AsyncMock()
        ) as wait,
        patch("galadril_vision.main.build_stream_app") as build,
    ):
        asyncio.run(
            main(
                [
                    "--bootstrap-config",
                    "/connectors.yaml",
                    "--prepare-database-only",
                ]
            )
        )
    prepare.assert_awaited_once_with(config)
    wait.assert_not_awaited()
    build.assert_not_called()


def test_default_startup_discovers_registry_tenants_without_assignment() -> (
    None
):
    config = _vision_config()
    with (
        patch.dict("os.environ", {}, clear=True),
        patch.object(VisionConfig, "from_yaml", return_value=config),
        patch("galadril_vision.main.configure_runtime"),
        patch("galadril_vision.main.prepare_database", AsyncMock()),
        patch("galadril_vision.main.serve_publications", AsyncMock()) as serve,
        patch(
            "galadril_vision.main.wait_for_published_pipeline", AsyncMock()
        ) as wait,
    ):
        asyncio.run(main(["--bootstrap-config", "/connectors.yaml"]))
    serve.assert_awaited_once_with(config, ServiceRole.ALL, None)
    wait.assert_not_awaited()


def test_native_discovery_finds_new_tenants_and_preserves_runtime_on_outage() -> (
    None
):
    from galadril_registry_api import PipelineArtifact
    from galadril_vision.main import serve_publications

    config = _vision_config()
    artifact = PipelineArtifact("mail", "a" * 32, b"{}")
    client = MagicMock()
    client.list_tenants = AsyncMock(
        side_effect=[(), ("tenant_a",), OSError("unavailable"), ("tenant_b",)]
    )
    client.list_published_pipelines = AsyncMock(return_value=(artifact,))
    close_client = AsyncMock()
    client.close = close_client
    app = MagicMock()
    stop_app = AsyncMock()
    app.stop = stop_app

    async def run() -> None:
        await asyncio.Event().wait()

    app.run = run
    real_sleep = asyncio.sleep
    polls = 0

    async def tick(delay: float) -> None:
        nonlocal polls
        polls += 1
        if polls == 4:
            raise asyncio.CancelledError
        if polls == 3:
            stop_app.assert_not_awaited()
        await real_sleep(0)

    with (
        patch("galadril_vision.main.RegistryClient", return_value=client),
        patch(
            "galadril_vision.main.pipeline_from_artifact", return_value=config
        ) as load,
        patch(
            "galadril_vision.main.build_stream_app", return_value=app
        ) as build,
        patch("galadril_vision.main.asyncio.sleep", side_effect=tick),
        pytest.raises(asyncio.CancelledError),
    ):
        asyncio.run(serve_publications(config, ServiceRole.ALL, None))
    assert [call.args[1] for call in load.call_args_list] == [
        "tenant_a",
        "tenant_b",
    ]
    assert build.call_count == 2
    assert stop_app.await_count == 2
    close_client.assert_awaited_once()


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))


def test_discovery_requires_explicit_tenant_scope() -> None:
    from galadril_vision.main import discovery_tenants

    assert discovery_tenants(" a, b,a ") == ("a", "b")
    with pytest.raises(ValueError):
        discovery_tenants(" ")
    with pytest.raises(ValueError):
        discovery_tenants("../foreign")


def test_discovery_joins_deactivated_consumer_before_reactivation() -> None:
    """Joins the old revision on deactivation and closes the new one on cancellation."""
    from galadril_registry_api import PipelineArtifact, RegistryClient
    from galadril_vision.main import serve_publications

    async def verify_lifecycle() -> None:
        bootstrap = _vision_config()
        definition = b'{"name":"mail","sources":[],"pipeline":[]}'
        original_artifact = PipelineArtifact("mail", "a" * 32, definition)
        replacement_artifact = PipelineArtifact("mail", "b" * 32, definition)
        close = AsyncMock()
        registry = MagicMock(
            spec=RegistryClient,
            close=close,
            list_published_pipelines=AsyncMock(
                side_effect=[
                    (original_artifact,),
                    (original_artifact,),
                    (),
                    (replacement_artifact,),
                ]
            ),
        )
        started = (asyncio.Event(), asyncio.Event())
        joined = (asyncio.Event(), asyncio.Event())

        async def run(index: int) -> None:
            started[index].set()
            try:
                await asyncio.Event().wait()
            finally:
                joined[index].set()

        stop_original = AsyncMock()
        stop_replacement = AsyncMock()
        original_app = MagicMock(run=partial(run, 0), stop=stop_original)
        replacement_app = MagicMock(run=partial(run, 1), stop=stop_replacement)
        apps = (original_app, replacement_app)
        started_revisions: list[str] = []

        def build_consumer(
            config: VisionConfig,
            *,
            role: ServiceRole,
            pipelines: tuple[VisionConfig, ...],
        ) -> MagicMock:
            assert config is bootstrap
            assert role is ServiceRole.CPU
            (pipeline,) = pipelines
            assert pipeline.runtime_tenant_id == "tenant"
            assert pipeline.runtime_pipeline_id == "mail"
            assert pipeline.connectors is bootstrap.connectors
            app = apps[len(started_revisions)]
            started_revisions.append(pipeline.name)
            return app

        polls = 0

        async def tick(_delay: float) -> None:
            nonlocal polls
            polls += 1
            if polls == 1:
                await started[0].wait()
            elif polls == 2:
                stop_original.assert_not_awaited()
                assert started_revisions == [
                    f"tenant/mail/{original_artifact.revision_id}"
                ]
            elif polls == 3:
                stop_original.assert_awaited_once()
                assert joined[0].is_set()
                assert started_revisions == [
                    f"tenant/mail/{original_artifact.revision_id}"
                ]
                close.assert_not_awaited()
            else:
                await started[1].wait()
                raise asyncio.CancelledError

        with (
            patch("galadril_vision.main.RegistryClient", return_value=registry),
            patch(
                "galadril_vision.main.build_stream_app",
                side_effect=build_consumer,
            ),
            patch("galadril_vision.main.asyncio.sleep", side_effect=tick),
            pytest.raises(asyncio.CancelledError),
        ):
            await asyncio.wait_for(
                serve_publications(bootstrap, ServiceRole.CPU, ("tenant",)),
                timeout=1.0,
            )

        assert started_revisions == [
            f"tenant/mail/{original_artifact.revision_id}",
            f"tenant/mail/{replacement_artifact.revision_id}",
        ]
        assert joined[1].is_set()
        stop_replacement.assert_awaited_once()
        close.assert_awaited_once()

    asyncio.run(verify_lifecycle())


def test_graphical_layout_is_accepted_without_changing_service_connectors() -> (
    None
):
    bootstrap = _vision_config()
    config = VisionConfig.with_pipeline(
        bootstrap.model_dump(),
        {
            "name": "mail",
            "sources": [
                {
                    "id": "mail",
                    "account_id": "a" * 32,
                    "topic": "raw",
                    "match_pattern": "email-.*",
                    "schema_path": "email.avsc",
                }
            ],
            "pipeline": [],
            "editor": {"positions": {"mail": {"x": 40, "y": 80}}},
        },
    )
    assert config.name == "mail"
    assert config.to_pipeline_config().sources[0].account_id == "a" * 32
    assert config.connectors == bootstrap.connectors
    assert "editor" not in config.model_dump()
    with pytest.raises(ValueError, match="service settings"):
        VisionConfig.with_pipeline(
            bootstrap.model_dump(),
            {
                "name": "bad",
                "sources": [],
                "pipeline": [],
                "editor": {},
                "connectors": {},
            },
        )


@pytest.mark.parametrize("fail_on_reload", [False, True])
def test_discovery_joins_consumer_and_closes_registry_when_stop_fails(
    fail_on_reload: bool,
) -> None:
    from galadril_registry_api import PipelineArtifact
    from galadril_vision.main import serve_publications

    async def verify_shutdown() -> None:
        started = asyncio.Event()
        stopped = asyncio.Event()

        async def run() -> None:
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        async def tick(delay: float) -> None:
            await started.wait()
            if not fail_on_reload:
                raise asyncio.CancelledError

        config = _vision_config()
        artifact = PipelineArtifact("mail", "a" * 32, b"{}")
        client = MagicMock()
        client.list_published_pipelines = AsyncMock(
            side_effect=[(artifact,), ()]
        )
        close = AsyncMock()
        client.close = close
        app = MagicMock()
        app.run = run
        stop = AsyncMock(side_effect=RuntimeError("stop failed"))
        app.stop = stop

        with (
            patch("galadril_vision.main.RegistryClient", return_value=client),
            patch(
                "galadril_vision.main.pipeline_from_artifact",
                return_value=config,
            ),
            patch("galadril_vision.main.build_stream_app", return_value=app),
            patch("galadril_vision.main.asyncio.sleep", side_effect=tick),
            pytest.raises(
                RuntimeError if fail_on_reload else asyncio.CancelledError
            ),
        ):
            await serve_publications(config, ServiceRole.ALL, ("tenant",))

        assert stopped.is_set()
        stop.assert_awaited_once()
        close.assert_awaited_once()

    asyncio.run(verify_shutdown())
