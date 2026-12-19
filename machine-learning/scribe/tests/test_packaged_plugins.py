"""Exercise real packaged discovery and factories in a fresh runtime process."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


def test_official_bundle_is_discovered_and_executed_across_runtimes(
    tmp_path: Path,
) -> None:
    package = tmp_path / "galadril_plugins"
    fixture = Path(__file__).parents[3] / "plugins/tests/fixtures/fixture"
    shutil.copytree(fixture, package / "fixture")
    script = tmp_path / "check_bundle.py"
    script.write_text("""
import asyncio
import sys
from uuid import uuid4
import httpx
from galadril_ontology import GolLease, GolRequest, GolRuntimeManager, active_gol_lease
from galadril_plugin_runtime import PluginRegistry
from galadril_plugin_sdk import PluginScope
from galadril_plugin_runtime.worker import serve
from galadril_pipeline.config import PipelineStep
from galadril_pipeline.events import PipelineCommand
from galadril_scribe.contracts import Settings
from galadril_scribe.runtime import create_app
from scribe_fixture_runtime import FixtureRuntime as Runtime
from galadril_scribe.teams import AgentDefinition, TeamDefinition
from galadril_vision.application.errors import CommandProcessingError
from galadril_vision.application.execution import execute_bound_step

class FixtureGateway:
    async def open(self, request: GolRequest, admission: str) -> GolLease:
        assert admission == "bundle-admission"
        assert (request.tenant_id, request.pipeline_id, request.pipeline_revision_id,
                request.block_id, request.source_object_id) == (
            "tenant", "pipeline", "r" * 32, "count", "raw:tenant/source/object"
        )
        return GolLease(
            tenant_id=request.tenant_id, ontology_id="fixture",
            ontology_version="1.0.0", source_revision="fixture-source",
            generation_id="fixture-generation", context_id="fixture-context",
        )

async def main():
    registry = PluginRegistry.discover()
    templates = [item for item in registry.document_templates() if item["plugin_id"] == "fixture"]
    assert len(templates) == 1
    assert templates[0]["plugin_id"] == "fixture"
    assert templates[0]["template"]["scope"] == "plugin"
    assert "owner" not in templates[0]["template"]
    assert any(asset["path"] == "letter.cls" for asset in templates[0]["template"]["assets"])
    assert len([item for item in registry.catalog.capabilities if item.plugin_id == "fixture"]) == 5
    utils_capabilities = {item.id for item in registry.catalog.capabilities if item.plugin_id == "utils"}
    assert utils_capabilities == {
        "utils.input.email",
        "utils.algorithm.message_observation",
        "utils.algorithm.attachment_observation",
    }, utils_capabilities
    assert "galadril_plugins.utils.service" not in sys.modules
    assert "galadril_plugins.utils.pipelines.proposals" not in sys.modules
    assert "galadril_plugins.fixture.scribe" not in sys.modules
    assert "galadril_plugins.fixture.handlers" not in sys.modules
    await serve("fixture", "listener", {})
    assert "galadril_plugins.fixture.scribe" not in sys.modules
    step = PipelineStep.model_validate({"step":"count","type":"algorithm","input_from":["input"],"capability_id":"fixture.algorithm.count","capability_version":"1.0.0","params":{}})
    handler = registry.handler(PluginScope("tenant","pipeline","revision","execution"),step)
    command = PipelineCommand(correlation_id=uuid4(),tenant_id="tenant",pipeline="execution",step="count",step_type="algorithm",resource_class="cpu")
    assert await handler.execute(command,step) == {"count":2,"tenant":"tenant"}
    ontology = GolRuntimeManager(FixtureGateway())
    async def execute(command):
        return await execute_bound_step(
            command, step=step, invoke=handler.execute, ontology=ontology,
            pipeline_id="pipeline", revision_id="r" * 32,
        )
    scoped = command.model_copy(update={
        "payload": {"record": {"storage_path": "s3://raw/tenant/source/object"}},
    })
    try:
        await execute(scoped)
    except CommandProcessingError:
        pass
    else:
        raise AssertionError("A packaged plugin ran without GOL admission")
    assert active_gol_lease() is None
    admitted = scoped.model_copy(update={"admission": "bundle-admission"})
    assert await execute(admitted) == {"count":2,"tenant":"tenant"}
    assert active_gol_lease() is None
    async with httpx.AsyncClient() as http:
        runtime = Runtime(Settings(gateway_tools_url="http://gateway/internal/chat/tools",default_model="fixture.model.text"),http)
        assert not runtime.plugins.unavailable, runtime.plugins.unavailable
        assert runtime.catalog.default_model == "fixture.model.text"
        assert {item.id for item in runtime.capabilities.capabilities}.issuperset({"fixture.model.text","fixture.skill.count","fixture.mcp.tools"})
        assert all(item.plugin_id != "utils" for item in runtime.capabilities.capabilities)
        law_skills = {item.capability.id for item in registry.skills() if item.capability.plugin_id == "recours_contentieux_administratif"}
        judicial_skills = {item.capability.id for item in registry.skills() if item.capability.plugin_id == "contentieux_judiciaire"}
        assert judicial_skills == {"contentieux_judiciaire.skill.judiciaire", "contentieux_judiciaire.skill.penal"}
        assert not any(item.capability.plugin_id == "law" for item in registry.skills())
        assert len(law_skills) == 10
        prefix = "recours_contentieux_administratif."
        team = TeamDefinition(id="user.team.chat",name="Draft",agents=tuple(
            AgentDefinition(id=role,mission="Review",skill_ids=(prefix+"skill."+role,))
            for role in ("redaction","jurisprudence")
        ))
        context = prefix + "administratif"
        writer, researcher = runtime.teams.writing_instructions(team,runtime.capabilities,context)
        assert "Rédaction contentieuse" in writer and "Rechercher les décisions pertinentes" in researcher
        assert "Composer avec recoursadmin.cls" not in writer
        assert "Composer avec recoursadmin.cls" in runtime.teams.instructions(team.agents[0].skill_ids,runtime.capabilities,context)
        assert len(writer)+len(researcher)<10000
        assert {item.id for item in runtime.teams.capabilities if item.plugin_id == "recours_contentieux_administratif"} == law_skills
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(runtime)),base_url="http://scribe") as api:
            catalog = await api.get("/pipeline-capabilities")
            assert catalog.status_code == 200, catalog.text
            capabilities = catalog.json()["capabilities"]
            assert "fixture.input.text" in {item["id"] for item in capabilities}
            utils_inputs = {item["id"] for item in capabilities if item["plugin_id"] == "utils"}
            assert utils_inputs == utils_capabilities, utils_inputs
            retired = await api.post("/utils/draft", json={})
            assert retired.status_code == 404, retired.text
            response = await api.post("/pipeline/route",json={"model_alias":"fixture.model.text","text":"document","labels":["match","other"],"instructions":"Choose"})
            assert response.status_code == 200, response.text
            assert response.json()["branch"] == "match"
asyncio.run(main())
""")
    result = subprocess.run(
        [sys.executable, str(script)],
        env={
            **os.environ,
            "PYTHONPATH": os.pathsep.join((str(tmp_path), *sys.path)),
        },
        capture_output=True,
        text=True,
        timeout=45,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
