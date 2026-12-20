"""Private stdio launcher shared by the scientific worker executables."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from collections.abc import Mapping, Sequence
from functools import partial
from pathlib import Path
from typing import Literal

from galadril_execution_adapter.wire import (
    DEFAULT_FRAME_BYTES,
    protocol_stdout,
    serve,
)
from galadril_execution_adapter.worker import Worker, WorkerFactory
from galadril_vision.adapters.model_policy import broker_configured

from galadril_scientific_worker.local import LocalWorkerSession
from galadril_scientific_worker.profiles import WorkerProfile, read_profiles

type RuntimeMode = Literal["local", "managed", "distributed"]

logger = logging.getLogger(__name__)


class LaunchOptions(argparse.Namespace):
    """Typed fields populated once by argparse from the trusted process argv."""

    mode: RuntimeMode
    profiles: Path
    connectors: Path
    address: str | None
    namespace: str
    call_timeout_seconds: float
    max_workers: int


def parse_arguments(
    arguments: Sequence[str] | None,
    *,
    modes: tuple[RuntimeMode, ...],
) -> LaunchOptions:
    """Read the operator's process settings before opening the protocol."""
    parser = argparse.ArgumentParser(description="Galadril scientific worker")
    parser.add_argument("--mode", choices=modes, default=modes[0])
    parser.add_argument("--profiles", type=Path, required=True)
    parser.add_argument("--connectors", type=Path, required=True)
    if "distributed" in modes:
        parser.add_argument("--address")
        parser.add_argument("--namespace", default="galadril-vision")
        parser.add_argument("--call-timeout-seconds", type=float, default=30.0)
        parser.add_argument("--max-workers", type=int, default=64)
    else:
        parser.set_defaults(
            address=None,
            namespace="galadril-vision",
            call_timeout_seconds=30.0,
            max_workers=1,
        )
    return parser.parse_args(arguments, namespace=LaunchOptions())


def _create_worker(
    profile: WorkerProfile, connectors_path: Path, bindings: frozenset[str]
) -> Worker:
    # Preserve the selected process's device environment before loading ML libraries.
    from galadril_scientific_worker.worker import PublishedWorker

    return PublishedWorker.from_registry(
        profile, connectors_path, bindings=bindings
    )


def provisioned_factories(
    options: LaunchOptions, *, bindings: frozenset[str] = frozenset()
) -> dict[str, WorkerFactory]:
    """Build factories from operator profiles without serializing credentials."""
    connectors_path = options.connectors.resolve()
    # The production composition contributes no additional native bindings.
    # A configured driver drops even test-only bindings before serialization.
    if broker_configured():
        bindings = frozenset()
    return {
        identifier: partial(_create_worker, profile, connectors_path, bindings)
        for identifier, profile in read_profiles(options.profiles).items()
    }


def run_local(factories: Mapping[str, WorkerFactory]) -> None:
    """Serve a single CPU worker generation until the controller closes stdin."""
    os.environ["GALADRIL_DEVICE"] = "cpu"
    os.environ["CUDA_VISIBLE_DEVICES"] = ""
    session = LocalWorkerSession(factories)
    with protocol_stdout() as sink:
        try:
            serve(
                sys.stdin.buffer,
                sink,
                session.dispatch,
                max_frame_bytes=DEFAULT_FRAME_BYTES,
            )
        finally:
            session.drain()
