"""Verify service admission and shutdown without external plugin work."""

from __future__ import annotations

import asyncio
import signal
import sys
from collections.abc import Callable, Mapping
from contextlib import suppress
from types import ModuleType

import pytest
from galadril_plugin_runtime import PluginRegistry
from galadril_plugin_runtime.worker import run_service, serve


def _install_service(
    monkeypatch: pytest.MonkeyPatch,
    factory: Callable[[Mapping[str, str]], object],
) -> None:
    path = "galadril_plugins.fixture.service"
    module = ModuleType(path)
    monkeypatch.setattr(module, "create", factory, raising=False)
    monkeypatch.setitem(sys.modules, path, module)

    def discover() -> PluginRegistry:
        return PluginRegistry.from_manifests(
            (
                {
                    "id": "fixture",
                    "version": "1.0.0",
                    "capabilities": [],
                    "bindings": {},
                    "services": {"listener": path + ".create"},
                },
            )
        )

    monkeypatch.setattr(PluginRegistry, "discover", discover)


def test_factory_failure_omits_private_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    marker = "fixture-private-account-configuration"

    def fail(environment: Mapping[str, str]) -> object:
        raise ValueError(environment["PASSWORD"])

    _install_service(monkeypatch, fail)
    with pytest.raises(
        RuntimeError, match="Plugin service startup failed"
    ) as error:
        asyncio.run(serve("fixture", "listener", {"PASSWORD": marker}))
    assert marker not in str(error.value)
    assert error.value.__suppress_context__


def test_worker_checks_runtime_before_installing_signal_handlers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _SynchronousService:
        def run(self, stop: asyncio.Event) -> None:
            raise AssertionError("a synchronous service must not run")

    def factory(environment: Mapping[str, str]) -> object:
        return _SynchronousService()

    _install_service(monkeypatch, factory)

    async def run() -> None:
        loop = asyncio.get_running_loop()
        signals: list[int] = []

        def register(number: int, callback: Callable[[], None]) -> None:
            signals.append(number)

        monkeypatch.setattr(loop, "add_signal_handler", register)
        with pytest.raises(RuntimeError, match="Plugin service startup failed"):
            await serve("fixture", "listener", {})
        assert not signals

    asyncio.run(run())


def test_partial_signal_setup_removes_only_the_registered_handler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Service:
        async def run(self, stop: asyncio.Event) -> None:
            raise AssertionError(
                "an incomplete startup must not start the worker"
            )

    def factory(environment: Mapping[str, str]) -> object:
        return _Service()

    _install_service(monkeypatch, factory)

    async def verify() -> None:
        loop = asyncio.get_running_loop()
        registered: list[int] = []
        removed: list[int] = []

        def register(number: int, callback: Callable[[], None]) -> None:
            if number == signal.SIGTERM:
                raise RuntimeError("signal fixture failed")
            registered.append(number)

        def remove(number: int) -> bool:
            removed.append(number)
            return True

        monkeypatch.setattr(loop, "add_signal_handler", register)
        monkeypatch.setattr(loop, "remove_signal_handler", remove)
        with pytest.raises(RuntimeError, match="Plugin service startup failed"):
            await serve("fixture", "listener", {})

        assert registered == removed == [signal.SIGINT]

    asyncio.run(verify())


def test_real_empty_allowlist_rejects_packaged_python_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GALADRIL_PLUGIN_ALLOWLIST", "sensor")
    assert ("sensor", "listener") in PluginRegistry.discover().services()
    monkeypatch.setenv("GALADRIL_PLUGIN_ALLOWLIST", "")
    assert PluginRegistry.discover().services() == ()

    with pytest.raises(ValueError, match="Unknown plugin service"):
        asyncio.run(serve("sensor", "listener", {}))


def test_execution_failure_releases_handlers_and_omits_configuration(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    marker = "fixture-private-execution-value"

    class _Service:
        def __init__(self, value: str) -> None:
            self.value = value

        async def run(self, stop: asyncio.Event) -> None:
            raise RuntimeError(self.value)

    def factory(environment: Mapping[str, str]) -> object:
        return _Service(environment["PASSWORD"])

    _install_service(monkeypatch, factory)

    async def verify() -> None:
        loop = asyncio.get_running_loop()
        registered: list[int] = []
        removed: list[int] = []

        def register(number: int, callback: Callable[[], None]) -> None:
            registered.append(number)

        def remove(number: int) -> bool:
            removed.append(number)
            return True

        monkeypatch.setattr(loop, "add_signal_handler", register)
        monkeypatch.setattr(loop, "remove_signal_handler", remove)
        with pytest.raises(
            RuntimeError, match="^Plugin service execution failed$"
        ) as error:
            await serve("fixture", "listener", {"PASSWORD": marker})
        assert error.value.__suppress_context__
        assert marker not in str(error.value)
        assert registered == removed == [signal.SIGINT, signal.SIGTERM]

    asyncio.run(verify())
    output = capsys.readouterr()
    assert marker not in output.out + output.err


def test_shutdown_deadline_does_not_wait_for_cancellation_acknowledgement() -> (
    None
):
    async def verify() -> None:
        stop = asyncio.Event()
        interrupted = asyncio.Event()
        release = asyncio.Event()
        exited = asyncio.Event()

        class _Service:
            async def run(self, stop: asyncio.Event) -> None:
                stop.set()
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    interrupted.set()
                    await release.wait()
                finally:
                    exited.set()

        supervisor = asyncio.create_task(
            run_service(_Service(), stop, grace_seconds=0.01)
        )
        try:
            await asyncio.wait_for(interrupted.wait(), timeout=1)
            done, _ = await asyncio.wait((supervisor,), timeout=0.25)
            assert supervisor in done
            with pytest.raises(
                RuntimeError, match="shutdown deadline exceeded"
            ):
                await supervisor
            assert not exited.is_set()
        finally:
            release.set()
            with suppress(RuntimeError):
                await supervisor
            await asyncio.wait_for(exited.wait(), timeout=1)

    asyncio.run(verify())


def test_worker_timeout_keeps_its_original_meaning_during_grace() -> None:
    class _Service:
        async def run(self, stop: asyncio.Event) -> None:
            stop.set()
            await asyncio.sleep(0.01)
            raise TimeoutError("fixture transport timeout")

    async def verify() -> None:
        with pytest.raises(TimeoutError, match="fixture transport timeout"):
            await run_service(_Service(), asyncio.Event(), grace_seconds=1.0)

    asyncio.run(verify())


@pytest.mark.parametrize(
    "grace_seconds", [float("inf"), float("nan"), 0.0, -1.0]
)
def test_invalid_grace_is_rejected_before_startup(grace_seconds: float) -> None:
    class _Service:
        async def run(self, stop: asyncio.Event) -> None:
            raise AssertionError("invalid grace must not start the worker")

    async def verify() -> None:
        with pytest.raises(ValueError, match="positive and finite"):
            await run_service(
                _Service(), asyncio.Event(), grace_seconds=grace_seconds
            )

    asyncio.run(verify())


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
