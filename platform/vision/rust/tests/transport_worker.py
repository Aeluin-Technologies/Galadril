"""One CPU fixture served by the production Local and Ray Managed bridges."""

from __future__ import annotations

import sys

from galadril_execution_adapter.wire import protocol_stdout, serve
from galadril_scientific_worker.local import LocalWorkerSession
from pydantic import JsonValue


class FixtureWorker:
    """Returns a constant scientific receipt with the loaded model identity."""

    def __init__(self) -> None:
        self._model: str | None = None

    def load(self, model: str) -> None:
        """Pins the fixture's model until the worker drains."""
        self._model = model

    def execute(
        self, entrypoint: str, payload: dict[str, JsonValue]
    ) -> dict[str, JsonValue]:
        """Echoes the small request after verifying the model was loaded."""
        if self._model is None:
            raise RuntimeError("Fixture model is not loaded")
        return {"entrypoint": entrypoint, "model": self._model, **payload}

    def drain(self) -> None:
        """Releases the fixture's model and any future use of its receipt."""
        self._model = None


def run_local() -> None:
    """Serves the fixture on the same framed pipes as a Local worker."""
    session = LocalWorkerSession({"fixture": FixtureWorker})
    with protocol_stdout() as sink:
        try:
            serve(sys.stdin.buffer, sink, session.dispatch)
        finally:
            session.drain()


def run_ray() -> None:
    """Runs one real Ray actor in the bridge's managed runtime."""
    from galadril_execution_adapter.ray_backend import (
        RaySettings,
        run_ray_bridge,
    )

    run_ray_bridge(
        RaySettings(mode="managed", call_timeout_seconds=20, max_workers=1),
        {"fixture": FixtureWorker},
    )


if __name__ == "__main__":
    if sys.argv[1:] == ["local"]:
        run_local()
    elif sys.argv[1:] == ["ray"]:
        run_ray()
    else:
        raise SystemExit("Specify local or ray transport")
