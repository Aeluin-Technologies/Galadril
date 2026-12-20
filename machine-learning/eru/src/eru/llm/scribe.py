"""Scribe owns generative models while Eru retains schema validation."""

from __future__ import annotations

import re
from dataclasses import dataclass

import httpx
from opentelemetry import propagate
from pydantic import BaseModel
from structlog.stdlib import get_logger

from eru.common.exceptions import ReasoningError

_ORIGINS = frozenset(
    {
        "http://127.0.0.1:8092",
        "http://scribe:8091",
        "http://scribe.galadril.svc.cluster.local:8091",
    }
)


class ScribeJsonModel:
    """Pool connections only to the sidecar or the mesh Scribe service."""

    __slots__ = ("_endpoint", "_client")

    def __init__(
        self, endpoint: str, *, client: httpx.Client | None = None
    ) -> None:
        origin = endpoint.removesuffix("/")
        if origin not in _ORIGINS:
            raise ValueError("Untrusted Scribe destination")
        self._endpoint = origin + "/pipeline/generate"
        self._client = client or httpx.Client(
            follow_redirects=False, trust_env=False
        )

    def close(self) -> None:
        self._client.close()

    def for_tenant(self, tenant: str) -> _ScopedGeneration:
        """Bind one authorized prediction without mutating the pooled client."""
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tenant):
            raise ValueError("Invalid generation tenant")
        return _ScopedGeneration(self._client, self._endpoint, tenant)


@dataclass(frozen=True, slots=True)
class _ScopedGeneration:
    _client: httpx.Client
    _endpoint: str
    _tenant: str

    def __call__[T: BaseModel](
        self, prompt: str, schema: type[T], *, max_new_tokens: int = 1024
    ) -> T:
        """Bound transport memory and never fall back to an embedded model."""
        headers: dict[str, str] = {}
        propagate.inject(headers)
        headers["x-galadril-model-tenant"] = self._tenant
        try:
            with self._client.stream(
                "POST",
                self._endpoint,
                json={
                    "prompt": prompt,
                    "schema": schema.model_json_schema(),
                    "max_tokens": max_new_tokens,
                },
                headers=headers,
                follow_redirects=False,
                timeout=120,
            ) as response:
                response.raise_for_status()
                body = bytearray()
                for part in response.iter_bytes():
                    if len(body) + len(part) > 1048576:
                        raise ValueError("Scribe output exceeds limit")
                    body.extend(part)
            return schema.model_validate_json(body, strict=True)
        except Exception as error:
            get_logger(__name__).warning(
                "eru.scribe_generation_failed", error_type=type(error).__name__
            )
            raise ReasoningError(
                "Scribe structured generation failed"
            ) from None
