"""The controller cannot grant model code host files, credentials or networking."""

import asyncio
import stat
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from galadril_sandbox.contracts import ExecutionRequest
from galadril_sandbox.controller import (
    Controller,
    ControllerSettings,
    container_config,
    private_listener,
)
from galadril_sandbox.service import create_app
from pydantic import JsonValue, TypeAdapter, ValidationError

_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])
_JSON_OBJECTS = TypeAdapter(list[dict[str, JsonValue]])
_STRINGS = TypeAdapter(list[str])


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def test_local_execution_uses_a_private_socket_without_an_api_key(
    tmp_path: Path,
) -> None:
    settings = ControllerSettings(
        deployment="development", worker_image="worker:local"
    )
    assert settings.socket_path == "/run/galadril-python/execute.sock"
    path = tmp_path / "private" / "execute.sock"
    with private_listener(str(path)) as listener:
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
        assert listener.getsockname() == str(path)
        with pytest.raises(OSError):
            private_listener(str(path))


def test_packages_are_names_from_a_closed_policy_not_install_arguments() -> (
    None
):
    for libraries in [
        ["requests"],
        ["numpy==1.0"],
        ["git+https://example.com"],
        ["--index-url=https://example.com"],
        ["numpy", "numpy"],
    ]:
        with pytest.raises(ValidationError):
            ExecutionRequest.model_validate(
                {"code": "print(42)", "libraries": libraries}
            )
    assert ExecutionRequest(
        code="import pandas", libraries=("pandas",)
    ).libraries == ("pandas",)


def test_each_worker_is_ephemeral_unprivileged_offline_and_has_no_host_mounts() -> (
    None
):
    settings = ControllerSettings(
        deployment="development", worker_image="worker:local"
    )
    config = container_config(
        settings, ExecutionRequest(code="print(42)", libraries=("pandas",))
    )
    host = _JSON_OBJECT.validate_python(config["HostConfig"], strict=True)
    assert host["NetworkMode"] == "none" and config["NetworkDisabled"] is True
    assert config["User"] == "65532:65532"
    assert host["ReadonlyRootfs"] is True and host["CapDrop"] == ["ALL"]
    security_options = _STRINGS.validate_python(
        host["SecurityOpt"], strict=True
    )
    assert "no-new-privileges" in security_options
    assert "Binds" not in host and "Mounts" not in host
    assert "Privileged" not in host and "PidMode" not in host
    file_limit = next(
        limit
        for limit in _JSON_OBJECTS.validate_python(host["Ulimits"], strict=True)
        if limit["Name"] == "fsize"
    )
    hard_limit = file_limit["Hard"]
    assert isinstance(hard_limit, int) and hard_limit >= 64 * 1024 * 1024
    work_mount = _JSON_OBJECT.validate_python(host["Tmpfs"], strict=True)[
        "/work"
    ]
    assert isinstance(work_mount, str)
    assert "size=536870912" in work_mount
    assert "exec" in work_mount.split(",")
    environment = _STRINGS.validate_python(config["Env"], strict=True)
    assert "PYTHON_SANDBOX_API_KEY" not in " ".join(environment)
    with pytest.raises(ValidationError):
        ControllerSettings(worker_image="worker:latest", runtime="runc")


@pytest.mark.anyio
async def test_worker_is_destroyed_when_execution_or_delivery_fails() -> None:
    calls: list[httpx.Request] = []

    def engine(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path.endswith("/containers/create"):
            return httpx.Response(201, json={"Id": "worker1"})
        if request.url.path.endswith("/start"):
            return httpx.Response(204)
        if request.url.path.endswith("/wait"):
            return httpx.Response(200, json={"StatusCode": 1})
        if request.method == "DELETE":
            return httpx.Response(204)
        raise AssertionError(request.url)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(engine), base_url="http://docker/v1.47/"
    ) as client:
        controller = Controller(
            ControllerSettings(
                deployment="development",
                worker_image="worker:local",
            ),
            client,
        )
        result = await controller.execute(
            ExecutionRequest(code="raise RuntimeError()")
        )
    assert result.status == "failed"
    assert (
        calls[-1].method == "DELETE" and calls[-1].url.params["force"] == "true"
    )
    created = _JSON_OBJECT.validate_json(calls[0].content)
    host = _JSON_OBJECT.validate_python(created["HostConfig"], strict=True)
    assert host["NetworkMode"] == "none"


@pytest.mark.anyio
async def test_reaper_confirms_container_ownership_from_inventory() -> None:
    removed: list[str] = []
    finished = asyncio.Event()
    owned = "b" * 64

    def engine(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            assert _JSON_OBJECT.validate_json(
                request.url.params["filters"]
            ) == {"label": ["galadril.python-sandbox=true"]}
            return httpx.Response(
                200,
                json=[
                    {
                        "Id": "a" * 64,
                        "Created": 1,
                        "Labels": {"another.service": "true"},
                    },
                    {
                        "Id": "c" * 64,
                        "Created": True,
                        "Labels": {"galadril.python-sandbox": "true"},
                    },
                    {
                        "Id": "d" * 64,
                        "Created": 1,
                        "Labels": {"galadril.python-sandbox": "false"},
                    },
                    {
                        "Id": owned,
                        "Created": 1,
                        "Labels": {"galadril.python-sandbox": "true"},
                    },
                ],
            )
        assert request.method == "DELETE"
        identifier = request.url.path.rsplit("/", 1)[-1]
        removed.append(identifier)
        if identifier == owned:
            finished.set()
        return httpx.Response(204)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(engine), base_url="http://docker/v1.47/"
    ) as client:
        controller = Controller(
            ControllerSettings(
                deployment="development", worker_image="worker:local"
            ),
            client,
        )
        app = create_app(controller)
        async with app.router.lifespan_context(app):
            await asyncio.wait_for(finished.wait(), timeout=2)
    assert removed == [owned]


@pytest.mark.anyio
async def test_reaper_stops_reading_an_oversize_inventory() -> None:
    closed = asyncio.Event()
    consumed_tail = False

    class OversizeInventory(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            nonlocal consumed_tail
            yield b" " * (1024 * 1024 + 1)
            consumed_tail = True
            yield b"[]"

        async def aclose(self) -> None:
            closed.set()

    def engine(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        return httpx.Response(200, stream=OversizeInventory())

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(engine), base_url="http://docker/v1.47/"
    ) as client:
        controller = Controller(
            ControllerSettings(
                deployment="development", worker_image="worker:local"
            ),
            client,
        )
        app = create_app(controller)
        async with app.router.lifespan_context(app):
            await asyncio.wait_for(closed.wait(), timeout=2)
    assert not consumed_tail


if __name__ == "__main__":
    sys.exit(pytest.main([__file__]))
