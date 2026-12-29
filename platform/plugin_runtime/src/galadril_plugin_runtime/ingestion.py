"""Preserve the runtime import path for delegated ingestion clients."""

from galadril_plugin_clients.ingestion import (
    IngestionClient,
    IngestionError,
    IngestionReceipt,
    IngestionRoute,
    IngestionSettings,
)

__all__ = [
    "IngestionClient",
    "IngestionError",
    "IngestionReceipt",
    "IngestionRoute",
    "IngestionSettings",
]
