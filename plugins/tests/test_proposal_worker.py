"""An isolated proposal receives only the data and parameters its host admits."""

from __future__ import annotations

import json
from io import BytesIO

import pytest
from galadril_execution_adapter.local import LocalWorkerSession
from galadril_execution_adapter.wire import Response, serve
from galadril_plugin_runtime import PluginRegistry
from galadril_plugin_runtime import registry as module
from galadril_plugin_sdk.discovery import discovery_signals
from pydantic import JsonValue, ValidationError

from plugins.proposal_worker import ProposalBinding, ProposalWorker

_BINDING = ProposalBinding(
    capability_id="workbench.algorithm.count",
    capability_version="1.0.0",
    publication_sha256="a" * 64,
    artifact_sha256="b" * 64,
)


def test_proposal_binding_matches_published_capability_identity_bounds() -> (
    None
):
    binding = _BINDING.model_dump(mode="json")
    longest = "probe." + "a" * 122
    assert len(longest) == 128
    approved = ProposalBinding.model_validate(
        {
            **binding,
            "capability_id": longest,
            "capability_version": "1.0.0-rc.2+build.5",
        }
    )
    assert approved.capability_id == longest
    assert approved.capability_version == "1.0.0-rc.2+build.5"
    for wrong in (
        {"capability_id": longest + "a"},
        {"capability_id": "probe..count"},
        {"capability_id": "probe/algorithm/count"},
        {"capability_version": "v/1.0"},
        {"capability_version": "v" * 65},
    ):
        with pytest.raises(ValidationError):
            ProposalBinding.model_validate({**binding, **wrong})


def _registry() -> PluginRegistry:
    return PluginRegistry.from_manifests(
        [
            {
                "id": "workbench",
                "version": "1.0.0",
                "capabilities": [
                    {
                        "id": _BINDING.capability_id,
                        "plugin_id": "workbench",
                        "plugin_version": "1.0.0",
                        "kind": "algorithm",
                        "targets": ["pipeline"],
                        "step_type": "algorithm",
                        "name": "Count",
                        "description": "Count items",
                        "parameters_schema": {
                            "type": "object",
                            "additionalProperties": False,
                            "properties": {"factor": {"type": "integer"}},
                            "required": ["factor"],
                        },
                    }
                ],
                "bindings": {
                    _BINDING.capability_id: {
                        "proposal": "galadril_plugins.workbench.count.propose",
                        "proposal_schema": {
                            "type": "object",
                            "additionalProperties": False,
                            "properties": {"count": {"type": "integer"}},
                            "required": ["count"],
                        },
                    }
                },
            }
        ]
    )


def _payload() -> dict[str, JsonValue]:
    return {
        "plugin_binding": {
            "capability_id": _BINDING.capability_id,
            "capability_version": _BINDING.capability_version,
            "publication_sha256": _BINDING.publication_sha256,
            "artifact_sha256": _BINDING.artifact_sha256,
        },
        "data": ["ab", "cd"],
        "parameters": {"factor": 2},
    }


def test_discovery_projection_is_consumable_by_an_isolated_proposal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from galadril_inference.models.discovery import RobustOutlier
    from galadril_inference.partition import Plan, Snapshot, execute

    report = execute(
        RobustOutlier(),
        Plan.model_validate(
            {
                "features": ["x"],
                "version": "1.0.0",
                "axes": [{"field": "region", "kind": "category"}],
                "discovery": {"series": "screen"},
            }
        ),
        Snapshot.model_validate(
            [{"x": x, "region": "north"} for x in [1, 2, 3, 4, 5, 6, 7, 100]]
        ),
    )
    assert report.discovery is not None
    payload = _payload()
    payload["data"] = report.discovery.model_dump(mode="json")

    async def propose(
        data: JsonValue, parameters: dict[str, JsonValue]
    ) -> dict[str, JsonValue]:
        signals = discovery_signals(data)
        assert len(signals) == 1 and signals[0].kind == "score"
        return {"count": len(signals)}

    def load(path: str) -> object:
        assert path == "galadril_plugins.workbench.count.propose"
        return propose

    monkeypatch.setattr(module, "_load", load)
    worker = ProposalWorker(_registry(), _BINDING, "count")
    worker.load("no-model")
    try:
        assert worker.execute("count", payload) == {
            "type": "completed",
            "output": {"proposal": {"count": 1}},
        }
    finally:
        worker.drain()


def test_proposal_worker_exchanges_existing_execution_frames(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def propose(
        data: JsonValue, parameters: dict[str, JsonValue]
    ) -> dict[str, JsonValue]:
        assert (data, parameters) == (["ab", "cd"], {"factor": 2})
        return {"count": 4}

    def load(path: str) -> object:
        assert path == "galadril_plugins.workbench.count.propose"
        return propose

    monkeypatch.setattr(module, "_load", load)
    worker = ProposalWorker(_registry(), _BINDING, "count")
    session = LocalWorkerSession({"profile": lambda: worker})
    operations: list[dict[str, JsonValue]] = [
        {
            "type": "start",
            "worker": "plugin",
            "profile": "profile",
            "resources": {
                "cpu_millis": 100,
                "memory_bytes": 1024,
                "gpu_millis": 0,
                "vram_bytes": 0,
            },
        },
        {"type": "load", "worker": "plugin", "model": "no-model"},
        {
            "type": "execute",
            "worker": "plugin",
            "entrypoint": "count",
            "input": _payload(),
        },
        {"type": "destroy", "worker": "plugin"},
        {"type": "status", "worker": "plugin"},
    ]
    source = BytesIO(
        b"".join(
            (
                json.dumps({"version": 1, "id": index, "operation": operation})
                + "\n"
            ).encode()
            for index, operation in enumerate(operations)
        )
    )
    sink = BytesIO()
    serve(source, sink, session.dispatch)
    replies = [
        Response.model_validate_json(line)
        for line in sink.getvalue().splitlines()
    ]

    assert [reply.id for reply in replies] == list(range(5))
    assert [reply.outcome.model_dump() for reply in replies] == [
        {"type": "ack"},
        {"type": "ack"},
        {
            "type": "result",
            "output": {
                "type": "completed",
                "output": {"proposal": {"count": 4}},
            },
        },
        {"type": "ack"},
        {"type": "status", "state": "absent"},
    ]


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("capability_id", "other.algorithm.count"),
        ("capability_version", "2.0.0"),
        ("publication_sha256", "c" * 64),
        ("artifact_sha256", "c" * 64),
        ("gateway_url", "http://private"),
    ],
)
def test_proposal_worker_rejects_mismatched_deployment_or_extra_authority(
    field: str, replacement: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(_path: str) -> object:
        pytest.fail("Rejected invocation imported the package")

    monkeypatch.setattr(module, "_load", refuse)
    worker = ProposalWorker(_registry(), _BINDING, "count")
    payload = _payload()
    binding = payload["plugin_binding"]
    assert isinstance(binding, dict)
    binding[field] = replacement
    with pytest.raises(ValueError):
        worker.execute("count", payload)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
