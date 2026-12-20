"""Private, bounded Gateway ingress in the already connected Vision Ray driver."""

from __future__ import annotations

import asyncio
import hmac
import json
import os
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import Thread
from time import monotonic, sleep, time_ns
from typing import Protocol, runtime_checkable

import ray
import uvicorn
from fastapi import FastAPI, Request, Response
from galadril_pipeline.model_contracts import RayTarget
from pydantic import JsonValue, SecretStr, TypeAdapter

from .model_actor import LocalCall, ModelActor, ResidentIdentity
from .model_batches import dispatch

_OBJECT = TypeAdapter(dict[str, JsonValue])
_attribute: Callable[[object, str], object] = getattr


@runtime_checkable
class _Method(Protocol):
    def remote(self, data: bytes) -> object: ...


@runtime_checkable
class _Cluster(Protocol):
    def available_resources(self) -> dict[str, float]: ...
    def get(self, ref: object, /, *, timeout: float) -> object: ...
    def kill(self, actor: object, /, *, no_restart: bool) -> None: ...


@dataclass(slots=True)
class _Resident:
    actor: object
    busy: bool
    last_used: float
    cpus: int
    gpus: int
    retire_when_idle: bool = False


class ActorPool:
    """A single event loop owns admissions. Each actor has one native invocation."""

    def __init__(self, root: Path, limit: int, timeout: float) -> None:
        sdk: object = ray
        if not isinstance(sdk, _Cluster) or not root.is_absolute():
            raise ValueError("Invalid Ray model settings")
        self._cluster = sdk
        self._root = root
        self._limit = limit
        self._timeout = timeout
        self._actor_starts = 0
        self._residents: dict[ResidentIdentity, _Resident] = {}
        self._admission = asyncio.Lock()
        self._actor_class = ray.remote(ModelActor)

    @property
    def actor_starts(self) -> int:
        """Count actor submissions, including replacements after eviction or failure."""
        return self._actor_starts

    @property
    def resident_count(self) -> int:
        """Return the number of active native model actors."""
        return len(self._residents)

    def _retire(self, identity: ResidentIdentity) -> None:
        actor = self._residents[identity].actor
        self._cluster.kill(actor, no_restart=True)
        del self._residents[identity]

    def _make_room(
        self,
        identity: ResidentIdentity,
        target: RayTarget,
        free: dict[str, float],
    ) -> None:
        """Release obsolete and then least-recently-used idle reservations."""
        cpu = free.get("CPU", 0.0)
        gpu = free.get("GPU", 0.0)
        for key, resident in sorted(
            self._residents.items(),
            key=lambda item: (
                not item[0].superseded_by(identity),
                item[1].last_used,
            ),
        ):
            stale = key.superseded_by(identity)
            if resident.busy:
                if stale:
                    resident.retire_when_idle = True
                continue
            if (
                stale
                or len(self._residents) >= self._limit
                or cpu < target.cpus
                or (gpu < target.gpus and resident.gpus)
            ):
                self._retire(key)
                cpu += resident.cpus
                gpu += resident.gpus
        if len(self._residents) >= self._limit:
            raise BufferError("Model capacity unavailable")

    async def _admit(
        self, identity: ResidentIdentity, request: LocalCall
    ) -> _Resident:
        if existing := self._residents.get(identity):
            if existing.busy or existing.retire_when_idle:
                raise BufferError("Resident model busy")
            existing.busy = True
            return existing
        route = request.route()
        target = route.target
        if not isinstance(target, RayTarget):
            raise ValueError("Not a local model")
        if self._residents:
            free = await asyncio.to_thread(self._cluster.available_resources)
            self._make_room(identity, target, free)
        scope = (
            self._root / "platform"
            if route.execution.origin == "platform"
            else self._root / "tenants" / request.tenant
        )
        handle: object = self._actor_class.options(
            num_cpus=target.cpus,
            num_gpus=target.gpus,
            max_restarts=0,
            max_task_retries=0,
            max_concurrency=1,
            max_pending_calls=1,
        ).remote(str(scope))
        item = _Resident(handle, True, monotonic(), target.cpus, target.gpus)
        self._actor_starts += 1
        self._residents[identity] = item
        return item

    async def execute(
        self, request: LocalCall, *, deadline: float | None = None
    ) -> bytes:
        """Wait for one result. Uncertain actors cannot be returned to the pool."""
        identity = request.identity()
        limit = monotonic() + self._timeout
        expires = min(limit, deadline) if deadline is not None else limit
        remaining = expires - monotonic()
        if remaining <= 0:
            raise TimeoutError("Model lease expired")
        async with asyncio.timeout(remaining), self._admission:
            item = await self._admit(identity, request)
        success = False
        try:
            method = _attribute(item.actor, "execute")
            if not isinstance(method, _Method):
                raise ValueError("Missing actor entrypoint")

            def run(part: LocalCall) -> bytes:
                data = part.model_dump_json().encode()
                remaining = expires - monotonic()
                if remaining <= 0:
                    raise TimeoutError("Model lease expired")
                ref = method.remote(data)
                result = self._cluster.get(ref, timeout=remaining)
                if (
                    not isinstance(result, bytes)
                    or len(result) > 4 * 1024 * 1024
                ):
                    raise ValueError("Malformed model response")
                return result

            async with asyncio.timeout(expires - monotonic()):
                result = await asyncio.to_thread(dispatch, request, run)
            if len(result) > 4 * 1024 * 1024:
                raise ValueError("Oversized model response")
            success = True
            return result
        finally:
            if success and not item.retire_when_idle:
                item.busy = False
                item.last_used = monotonic()
            else:
                self._retire(identity)

    def close(self) -> None:
        """Release every worker before disconnecting the parent driver."""
        for identity in tuple(self._residents):
            self._retire(identity)


def _identity(path: Path) -> SecretStr:
    with path.open("rb") as source:
        encoded = source.read(33)
    if len(encoded) != 32:
        raise ValueError("Missing workload identity")
    return SecretStr("Bearer " + encoded.hex())


def model_app(pool: ActorPool, key_file: Path) -> FastAPI:
    """Require exactly one operator credential before parsing any request."""
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.post("/internal/models/execute")
    async def execute(request: Request) -> Response:
        try:
            credentials = request.headers.getlist("authorization")
            expected = await asyncio.to_thread(_identity, key_file)
            if len(credentials) != 1 or not hmac.compare_digest(
                credentials[0].encode(), expected.get_secret_value().encode()
            ):
                return Response(status_code=403)
            deadlines = request.headers.getlist("x-galadril-model-deadline")
            if len(deadlines) != 1:
                return Response(status_code=400)
            value_ms = deadlines[0]
            if (
                len(value_ms) != 13
                or not value_ms.isascii()
                or not value_ms.isdecimal()
            ):
                return Response(status_code=400)
            start = monotonic()
            remaining = (int(value_ms) * 1_000_000 - time_ns()) / 1e9
            if remaining <= 0:
                return Response(status_code=408)
            deadline = start + remaining
            body = bytearray()
            async with asyncio.timeout(min(10, remaining)):
                async for part in request.stream():
                    if len(body) + len(part) > 36_000_000:
                        return Response(status_code=413)
                    body.extend(part)
            call = LocalCall.model_validate_json(body)
            output = await pool.execute(call, deadline=deadline)
            current = await asyncio.to_thread(_identity, key_file)
            if not hmac.compare_digest(
                current.get_secret_value(), expected.get_secret_value()
            ):
                return Response(status_code=403)
            result = _OBJECT.validate_json(output)
            value = json.dumps(
                {
                    "execution": call.route().execution.model_dump(mode="json"),
                    "output": result["output"],
                    "usage": result["usage"],
                },
                allow_nan=False,
            )
            if monotonic() >= deadline:
                return Response(status_code=408)
            return Response(value, media_type="application/json")
        except TimeoutError:
            return Response(status_code=408)
        except BufferError:
            return Response(status_code=429)
        except Exception:
            return Response(status_code=503)

    return app


@contextmanager
def serve_models(limit: int, timeout: float) -> Generator[None]:
    """The driver owns the socket, shared Ray connection and actor pool lifetime."""
    bind = os.environ["GALADRIL_MODEL_RAY_BIND"]
    host, _, port = bind.rpartition(":")
    if not host or not port.isdecimal() or not 1 <= int(port) <= 65535:
        raise ValueError("Invalid model listener")
    path = Path("/run/model-secrets/ray-key")
    if os.environ.get("GALADRIL_MODEL_RAY_KEY_FILE") != str(path):
        raise ValueError("Invalid model identity mount")
    _identity(path)
    capacity = int(
        os.getenv("GALADRIL_MODEL_RAY_MAX_RESIDENTS", str(min(2, limit)))
    )
    if not 1 <= capacity <= limit:
        raise ValueError("Invalid Ray resident capacity")
    pool = ActorPool(
        Path(os.environ["GALADRIL_MODEL_ARTIFACT_ROOT"]), capacity, timeout
    )
    config = uvicorn.Config(
        model_app(pool, path),
        host=host,
        port=int(port),
        log_config=None,
        access_log=False,
        proxy_headers=False,
        limit_concurrency=min(capacity + 2, 16),
        timeout_keep_alive=2,
        timeout_graceful_shutdown=5,
        ws="none",
    )
    server = uvicorn.Server(config)
    thread = Thread(target=server.run, name="vision-model-ingress", daemon=True)
    thread.start()
    try:
        deadline = monotonic() + 10
        while not server.started:
            if not thread.is_alive() or monotonic() > deadline:
                raise RuntimeError("Model ingress unavailable")
            sleep(0.01)
        yield
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        pool.close()
