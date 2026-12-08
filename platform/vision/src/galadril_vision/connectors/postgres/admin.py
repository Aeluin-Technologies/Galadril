"""One-shot provisioning of Vision's shared PostgreSQL schema."""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence
from pathlib import Path
from typing import cast

import yaml
from pydantic import BaseModel
from structlog.stdlib import get_logger

from galadril_vision.common.config import PostgresConnectorConfig
from galadril_vision.connectors.postgres.client import PostgresClient

logger = get_logger(__name__)


class _DatabaseConnector(BaseModel):
    postgres: PostgresConnectorConfig


class _DatabaseSettings(BaseModel):
    connectors: _DatabaseConnector


class _Arguments(argparse.Namespace):
    config: Path


async def provision_database(client: PostgresClient) -> None:
    """Provision the shared schema and preserve any primary startup error."""
    try:
        await client.connect(initialize_database_infrastructure=True)
    except BaseException:
        try:
            await client.close()
        except Exception as error:
            logger.warning(
                "vision_database_startup_cleanup_failed",
                error_type=type(error).__name__,
            )
        raise
    else:
        await client.close()


def main(argv: Sequence[str] | None = None) -> int:
    """Apply PostgreSQL migrations using only the storage connector settings."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args(argv, namespace=_Arguments())
    try:
        with args.config.open(encoding="utf-8") as config_file:
            config = _DatabaseSettings.model_validate(
                cast("object", yaml.safe_load(config_file))
            )
        asyncio.run(
            provision_database(PostgresClient(config.connectors.postgres))
        )
    except Exception as error:
        logger.error(
            "vision_database_provisioning_failed",
            error_type=type(error).__name__,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
