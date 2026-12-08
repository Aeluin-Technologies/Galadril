"""Lifecycle and maintenance boundary of the standalone authorization relay."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from galadril_vision.common.config import (
    KafkaConnectorConfig,
    PostgresConnectorConfig,
    SpiceDBConnectorConfig,
)
from galadril_vision.connectors.authz import relay


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _settings(*, maintenance: bool) -> relay.RelaySettings:
    return relay.RelaySettings(
        postgres=PostgresConnectorConfig(
            host="postgres",
            user="application",
            password="test-app",
            database="galadril",
            maintenance_user="galadril_maintenance" if maintenance else None,
            maintenance_password="test-maintenance" if maintenance else None,
        ),
        kafka=KafkaConnectorConfig(
            brokers=["broker:9092"],
            schema_registry="http://registry:8081",
            consumer_group="test",
        ),
        spicedb=SpiceDBConnectorConfig(endpoint="spicedb:50051", token="test"),
    )


@pytest.mark.anyio
async def test_relay_requires_maintenance_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connect = AsyncMock()
    monkeypatch.setattr(relay.AsyncConnection, "connect", connect)

    with pytest.raises(ValueError, match="maintenance credentials"):
        await relay.run_relay(_settings(maintenance=False), asyncio.Event())

    connect.assert_not_awaited()


class _Context:
    def __init__(self) -> None:
        self.close = AsyncMock()
        self.execute = AsyncMock()

    async def __aenter__(self) -> _Context:
        return self

    async def __aexit__(self, *_errors: object) -> None:
        await self.close()


@pytest.mark.anyio
@pytest.mark.parametrize("role_authorized", [True, False])
async def test_relay_checks_role_before_publishing_and_releases_resources(
    monkeypatch: pytest.MonkeyPatch, role_authorized: bool
) -> None:
    connection = _Context()
    connection.execute = AsyncMock(
        return_value=MagicMock(
            fetchone=AsyncMock(return_value=(role_authorized,))
        )
    )
    connect = AsyncMock(return_value=connection)
    monkeypatch.setattr(relay.AsyncConnection, "connect", connect)
    broker = _Context()
    kafka = MagicMock(return_value=broker)
    monkeypatch.setattr(relay, "KafkaBroker", kafka)
    writer = _Context()
    writer_factory = MagicMock(return_value=writer)
    monkeypatch.setattr(relay, "SpiceDBWriter", writer_factory)
    stop = asyncio.Event()

    def finish(**_: object) -> None:
        stop.set()

    run = AsyncMock(side_effect=finish)
    factory = MagicMock(return_value=MagicMock(run_forever=run))
    monkeypatch.setattr(relay, "AuthzOutboxFlusher", factory)

    settings = _settings(maintenance=True)
    if role_authorized:
        await relay.run_relay(settings, stop)
        run.assert_awaited_once_with(conn=connection, stop_event=stop)
        broker.close.assert_awaited_once()
        writer.close.assert_awaited_once()
    else:
        with pytest.raises(RuntimeError, match="maintenance role"):
            await relay.run_relay(settings, stop)
        kafka.assert_not_called()
        factory.assert_not_called()

    connect.assert_awaited_once_with(
        settings.postgres.maintenance_dsn, autocommit=True, connect_timeout=10
    )
    connection.close.assert_awaited_once()


def test_relay_accepts_a_connector_file_with_only_its_own_settings(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = tmp_path / "relay.yaml"
    config.write_text(
        """connectors:
  postgres:
    host: postgres
    database: galadril
    maintenance_user: galadril_maintenance
    maintenance_password: test
  kafka:
    brokers: ["broker:9092"]
  spicedb:
    endpoint: "spicedb:50051"
    token: test
  telemetry:
    enabled: false
""",
        encoding="utf-8",
    )
    serve = AsyncMock()
    monkeypatch.setattr(relay, "_serve", serve)

    assert relay.main(["--config", str(config)]) == 0

    serve.assert_awaited_once()


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
