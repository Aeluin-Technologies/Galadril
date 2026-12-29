"""Serve packaged proposals inside an operator-provisioned isolated process."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from collections.abc import Callable, Sequence
from inspect import isawaitable, iscoroutinefunction
from typing import Annotated

from galadril_execution_adapter.local import LocalWorkerSession
from galadril_execution_adapter.wire import protocol_stdout, serve
from galadril_pipeline.capabilities import CapabilityId
from galadril_plugin_runtime import PluginRegistry
from galadril_plugin_runtime.registry import PluginExecutionError
from pydantic import BaseModel, ConfigDict, Field, JsonValue

Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9._:/-]{1,128}$")]
CapabilityVersion = Annotated[str, Field(pattern=r"^[A-Za-z0-9._+-]{1,64}$")]
type ProposalFunction = Callable[[JsonValue, dict[str, JsonValue]], object]

logger = logging.getLogger(__name__)


class _Contract(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, hide_input_in_errors=True
    )


class ProposalBinding(_Contract):
    """Names one plugin release, OCI artifact and Registry publication."""

    capability_id: CapabilityId
    capability_version: CapabilityVersion
    publication_sha256: Digest
    artifact_sha256: Digest


class _Invocation(_Contract):
    plugin_binding: ProposalBinding
    data: JsonValue
    parameters: dict[str, JsonValue]


class _Options(ProposalBinding):
    profile: Identifier
    entrypoint: Identifier


async def _invoke(handler: ProposalFunction, invocation: _Invocation) -> object:
    pending = handler(invocation.data, invocation.parameters)
    if not isawaitable(pending):
        raise ValueError("Proposal must return an awaitable")
    result: object = await pending
    return result


class ProposalWorker:
    """Evaluate one proposal at a time under a fixed launch binding."""

    def __init__(
        self,
        registry: PluginRegistry,
        binding: ProposalBinding,
        entrypoint: str,
    ) -> None:
        self._contract = registry.proposal_contract(
            binding.capability_id, binding.capability_version
        )
        self._binding = binding
        self._entrypoint = entrypoint
        self._handler: ProposalFunction | None = None

    def load(self, model: str) -> None:
        """The proposal profile has only its fixed no-model sentinel."""
        if model != "no-model":
            raise ValueError("Proposal model unavailable")

    def execute(
        self, entrypoint: str, payload: dict[str, JsonValue]
    ) -> dict[str, JsonValue]:
        """Check the exact launch binding before reading the proposal function."""
        invocation = _Invocation.model_validate(payload)
        if (
            entrypoint != self._entrypoint
            or invocation.plugin_binding != self._binding
        ):
            raise ValueError("Proposal binding unavailable")

        self._contract.validate_parameters(invocation.parameters)
        try:
            handler = self._handler
            if handler is None:
                loaded = self._contract.load_factory()
                if not iscoroutinefunction(loaded):
                    raise ValueError("Proposal must be asynchronous")
                handler = loaded
                self._handler = handler
            proposal = self._contract.validate_output(
                asyncio.run(_invoke(handler, invocation))
            )
        except Exception as error:
            logger.warning(
                "Proposal execution failed (%s)", type(error).__name__
            )
            raise PluginExecutionError("Plugin proposal rejected") from None
        return {"type": "completed", "output": {"proposal": proposal}}

    def drain(self) -> None:
        """Execution is synchronous at the worker boundary."""


def main(arguments: Sequence[str] | None = None) -> None:
    """Run the protocol after the launcher authenticates the isolation and image.

    The supervising launcher owns OCI identity verification, access controls,
    resource limits and process termination. The launch binding then restricts
    this protocol process to the exact approved invocation.
    """
    parser = argparse.ArgumentParser(
        description="Isolated Galadril plugin proposal worker"
    )
    parser.add_argument("--profile", required=True)
    parser.add_argument("--entrypoint", required=True)
    parser.add_argument("--capability-id", required=True)
    parser.add_argument("--capability-version", required=True)
    parser.add_argument("--publication-sha256", required=True)
    parser.add_argument("--artifact-sha256", required=True)
    options = _Options.model_validate(vars(parser.parse_args(arguments)))
    binding = ProposalBinding.model_validate(
        options.model_dump(exclude={"profile", "entrypoint"})
    )

    with protocol_stdout() as sink:
        registry = PluginRegistry.discover()
        session = LocalWorkerSession(
            {
                options.profile: lambda: ProposalWorker(
                    registry, binding, options.entrypoint
                )
            }
        )
        try:
            serve(sys.stdin.buffer, sink, session.dispatch)
        finally:
            session.drain()


if __name__ == "__main__":
    main()
