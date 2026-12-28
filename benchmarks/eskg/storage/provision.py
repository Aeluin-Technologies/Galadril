"""Provision the ephemeral storage benchmark through Vision's public API."""

import asyncio
import sys
from ipaddress import ip_address

from galadril_vision.common.config import PostgresConnectorConfig
from galadril_vision.connectors.postgres.admin import provision_database
from galadril_vision.connectors.postgres.client import PostgresClient


def main() -> None:
    """Apply production migrations to an isolated loopback fixture."""
    _, host, raw_port = sys.argv
    port = int(raw_port)
    if host != "localhost" and not ip_address(host).is_loopback:
        raise ValueError("Storage benchmark requires local Docker")
    if not 0 < port <= 65535:
        raise ValueError("Invalid fixture port")
    config = PostgresConnectorConfig(
        host=f"{host}:{port}",
        user="galadril_app",
        password="vision_contract",
        database="galadril_dev",
        graph_name="storage_fixture",
        min_connections=1,
        max_connections=2,
    )
    asyncio.run(provision_database(PostgresClient(config)))


if __name__ == "__main__":
    main()
