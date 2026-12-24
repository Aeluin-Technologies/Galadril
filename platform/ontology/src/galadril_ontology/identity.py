"""Tenant identity and exact GOL transport selector validation."""

from __future__ import annotations

from urllib.parse import urlsplit

from gol import (
    normalize_tenant_id,
)
from gol import (
    require_same_tenant as require_same_tenant,
)
from gol import (
    validate_symbol_key as validate_symbol_key,
)


def source_object_id(storage_path: object, tenant_id: str) -> str:
    """Preserves the exact S3 key spelling bound by Gateway finalization."""
    if not isinstance(storage_path, str) or len(storage_path) > 4096:
        raise ValueError("GOL source object unavailable")
    uri = urlsplit(storage_path)
    key = uri.path.removeprefix("/")
    if (
        uri.scheme != "s3"
        or not uri.netloc
        or uri.username
        or uri.password
        or uri.query
        or uri.fragment
        or not key.startswith(normalize_tenant_id(tenant_id) + "/")
    ):
        raise ValueError("GOL source object unavailable")
    return "raw:" + key
