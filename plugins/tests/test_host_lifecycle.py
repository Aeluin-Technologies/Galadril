"""Install a namespace, invoke a scoped step, quarantine it and retire its files."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from galadril_plugin_runtime import PluginRegistry
from galadril_plugin_runtime.registry import PluginExecutionError
from galadril_plugin_sdk import PluginManifest, PluginScope
from galadril_plugin_sdk.pipeline import PipelineCommand, PipelineStep, StepType
from pydantic import JsonValue

_IDENTIFIER = "parcel.algorithm.count"


class Counter:
    """Synthetic step implementation visible only through the installed binding."""

    def __init__(self, scope: PluginScope, step: PipelineStep) -> None:
        self.tenant = scope.tenant_id

    async def execute(
        self, command: PipelineCommand, step: PipelineStep
    ) -> dict[str, JsonValue]:
        """Emit an immutable result for the bound tenant."""
        return {"owner": self.tenant, "record": command.payload}


def _install(root: Path) -> Path:
    """Stage an operator-supplied distribution with an exact capability pin."""
    manifest = PluginManifest.model_validate(
        {
            "id": "parcel",
            "version": "1.0.0",
            "capabilities": [
                {
                    "id": _IDENTIFIER,
                    "plugin_id": "parcel",
                    "plugin_version": "1.0.0",
                    "kind": "algorithm",
                    "targets": ["pipeline"],
                    "step_type": "algorithm",
                    "name": "Count",
                    "description": "Count units",
                    "parameters_schema": {"type": "object"},
                }
            ],
            "bindings": {
                _IDENTIFIER: {"pipeline": "galadril_plugins.parcel.Counter"}
            },
        }
    )
    package = root / "galadril_plugins" / "parcel"
    package.mkdir(parents=True)
    (package / "plugin.json").write_text(
        manifest.model_dump_json(), encoding="utf-8"
    )
    (package / "__init__.py").write_text(
        f"from {__name__} import Counter as Counter\n", encoding="utf-8"
    )
    return package


class Lifecycle(unittest.IsolatedAsyncioTestCase):
    async def test_retirement_preserves_results_and_stops_captured_handlers(
        self,
    ) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, GALADRIL_PLUGIN_ALLOWLIST=""))
        self.enterContext(patch.object(sys, "path", [str(root), *sys.path]))
        self.addCleanup(sys.modules.pop, "galadril_plugins.parcel", None)
        self.assertEqual(PluginRegistry.discover().catalog.capabilities, ())
        package = _install(root)
        os.environ["GALADRIL_PLUGIN_ALLOWLIST"] = "parcel"
        registry = PluginRegistry.discover()
        step = PipelineStep(
            step="count",
            type=StepType.ALGORITHM,
            input_from=["input"],
            capability_id=_IDENTIFIER,
            capability_version="1.0.0",
        )
        scope = PluginScope(
            "tenant_a", "pipeline_a", "revision_a", "execution_a"
        )
        with self.assertRaises(ValueError):
            registry.handler(
                scope, step.model_copy(update={"capability_version": "2.0.0"})
            )
        handler = registry.handler(scope, step)
        command = PipelineCommand.model_validate(
            {
                "correlation_id": uuid4(),
                "tenant_id": "tenant_a",
                "pipeline": "execution_a",
                "step": "count",
                "step_type": "algorithm",
                "resource_class": "cpu",
                "payload": {"count": 3},
            }
        )
        evidence = await handler.execute(command, step)
        with self.assertRaisesRegex(ValueError, "tenant does not match"):
            await handler.execute(
                command.model_copy(update={"tenant_id": "tenant_b"}), step
            )
        registry.mark_unavailable(
            "parcel", stage="operator", error_type="Revoked"
        )
        with self.assertRaises(PluginExecutionError):
            await handler.execute(command, step)
        with self.assertRaises(ValueError):
            registry.handler(scope, step)
        package.rename(root / "retired")
        with self.assertRaisesRegex(ValueError, "allowlist"):
            PluginRegistry.discover()
        os.environ["GALADRIL_PLUGIN_ALLOWLIST"] = ""
        self.assertEqual(PluginRegistry.discover().catalog.capabilities, ())
        self.assertEqual(
            evidence, {"owner": "tenant_a", "record": {"count": 3}}
        )


if __name__ == "__main__":
    unittest.main()
