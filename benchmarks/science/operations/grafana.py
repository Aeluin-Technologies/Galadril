"""Read-only Grafana proxy adapter with bounded, redacted responses."""

import math
import time
from dataclasses import dataclass
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from .signals import Window, queries

_ENDPOINT = (
    "http://127.0.0.1:13000/api/datasources/proxy/uid/mimir/api/v1/query"
)
_LIMIT = 16384


class _Point(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    metric: dict[str, str]
    value: tuple[float, str]


class _Vector(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    resultType: Literal["vector"]
    result: tuple[_Point, ...]


class _Response(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    status: Literal["success"]
    data: _Vector
    warnings: tuple[str, ...] = ()
    infos: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Report:
    """Environment aggregates and gaps, never individual tenant evidence."""

    window: Window
    values: dict[str, float]
    gaps: dict[str, str]

    @property
    def complete(self) -> bool:
        """All expressions produced one usable sample."""
        return (
            not self.gaps and self.values.keys() == queries(self.window).keys()
        )


def _decode(raw: bytes, end: int) -> float | None:
    response = _Response.model_validate_json(raw)
    if response.warnings or response.infos:
        raise ValueError("Partial data")
    if not response.data.result:
        return None
    (point,) = response.data.result
    ts, value = point.value
    if ts != end or point.metric:
        raise ValueError("Unexpected timestamp or dimension")
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ValueError("Invalid measurement")
    return number


def _sample(client: httpx.Client, expression: str, end: int) -> float | None:
    with client.stream(
        "GET", _ENDPOINT, params={"query": expression, "time": end}
    ) as response:
        response.raise_for_status()
        if response.headers.get("content-encoding", "identity") != "identity":
            raise ValueError("Encoded response")
        raw = bytearray()
        for part in response.iter_bytes(chunk_size=4096):
            if len(raw) + len(part) > _LIMIT:
                raise ValueError("Oversized response")
            raw.extend(part)
        return _decode(bytes(raw), end)


def collect(
    window: Window, token: str, *, transport: httpx.BaseTransport | None = None
) -> Report:
    """Read fixed aggregate queries. Stop on denied or unreachable Grafana."""
    if (
        not token
        or not token.isascii()
        or any(c not in "-_." and not c.isalnum() for c in token)
    ):
        raise ValueError("Expected a Grafana service token")
    report = Report(window, {}, {})
    deadline = time.monotonic() + 60
    with httpx.Client(
        headers={
            "Authorization": f"Bearer {token}",
            "Accept-Encoding": "identity",
        },
        trust_env=False,
        follow_redirects=False,
        timeout=3,
        transport=transport,
    ) as client:
        for name, expression in queries(window).items():
            if time.monotonic() >= deadline:
                report.gaps[name] = "deadline"
                break
            try:
                value = _sample(client, expression, window.end)
            except httpx.HTTPStatusError as failure:
                code = failure.response.status_code
                report.gaps[name] = (
                    "denied" if code in (401, 403) else "unavailable"
                )
                break
            except httpx.HTTPError:
                report.gaps[name] = "unavailable"
                break
            except (ValidationError, ValueError):
                report.gaps[name] = "invalid"
            else:
                if value is None:
                    report.gaps[name] = "absent"
                else:
                    report.values[name] = value
    for name in (
        queries(window).keys() - report.values.keys() - report.gaps.keys()
    ):
        report.gaps[name] = "untested"
    return report
