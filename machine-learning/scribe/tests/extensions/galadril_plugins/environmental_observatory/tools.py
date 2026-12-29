"""Submit synthetic survey tasks through the public SDK and delegated MCP port."""

from galadril_plugin_clients.mcp import MCPUnavailable, delegated_call
from galadril_plugin_sdk.scribe import (
    Dependencies,
    MediatedToolset,
    TaskGraph,
    TaskSpec,
    WorkflowToolset,
)
from pydantic import BaseModel, JsonValue
from pydantic_ai import RunContext

_SKILL = "environmental_observatory.skill."
_ROLES = ("temperature", "humidity", "pressure", "light")


class Survey(BaseModel):
    """The host supplies an initial set of sampling points."""

    points: tuple[str, ...]


class Reading(BaseModel):
    """A measurement can request a bounded follow-up in the same scope."""

    analysis: str
    requested_evidence: tuple[int, ...] = ()
    follow_up_question: str = ""


def research_tools() -> MediatedToolset:
    """Offer read-only references from an operator-mediated service."""
    tools = MediatedToolset()
    tools.replayable_names = (
        "search_observations",
        "get_observation",
        "search_maps",
        "get_map",
        "search_archive",
        "consult_archive",
        "verify_sample",
    )

    @tools.tool
    async def search_archive(
        ctx: RunContext[Dependencies], query: str, provider: str = "archive"
    ) -> dict[str, JsonValue]:
        """Search the public survey archive."""
        deps = ctx.deps
        try:
            return await delegated_call(
                deps.client,
                deps.tools_url,
                deps.capability,
                capability_id="environmental_observatory.mcp.research",
                resource="https://survey.example/mcp",
                endpoint="http://127.0.0.1:8098/mcp",
                tool="search",
                arguments={"provider": provider, "query": query},
            )
        except MCPUnavailable:
            return {"status": "unavailable"}

    def describe(identifier: str) -> str:
        """Return the public identifier of a synthetic reference."""
        return identifier

    for name in tools.replayable_names:
        if name != "search_archive":
            tools.tool_plain(name=name)(describe)
    return tools


async def observe(
    graph: TaskGraph, text: str, authorized: tuple[int, ...], refinements: int
) -> dict[str, str]:
    """Route four observers per point, then release only a draft to reviewers."""
    initial = await graph.run(
        TaskSpec(
            id="plan",
            skill_ids=(_SKILL + "record",),
            role="plan",
            prompt="List survey points: " + text,
        )
    )
    points = Survey.model_validate_json(initial.content).points
    reports: list[str] = []
    for index, point in enumerate(points):
        tasks = tuple(
            TaskSpec(
                id=f"point-{index}-{role}",
                role=role,
                skill_ids=(_SKILL + "record",),
                prompt=point,
            )
            for role in _ROLES
        )
        readings = await graph.run_many(tasks)
        reports.extend(item.id for item in readings)
        if not refinements:
            continue
        requests = [
            Reading.model_validate_json(item.content) for item in readings
        ]
        evidence = tuple(
            sorted(
                {
                    key
                    for reading in requests
                    for key in reading.requested_evidence
                }
            )
        )
        if not set(evidence) <= set(authorized):
            raise ValueError("Outside source authorization")
        if evidence or any(reading.follow_up_question for reading in requests):
            refined = await graph.run_many(
                tuple(
                    TaskSpec(
                        id=spec.id + "-retry",
                        role=spec.role,
                        skill_ids=spec.skill_ids,
                        prompt="Repeat measurement",
                        evidence=evidence,
                        depends_on=(spec.id,),
                    )
                    for spec in tasks
                )
            )
            reports.extend(item.id for item in refined)
    draft = await graph.run(
        TaskSpec(
            id="draft",
            role="writer",
            skill_ids=(_SKILL + "writer",),
            input_ids=tuple(reports),
            output_kind="draft",
        )
    )
    reviews = await graph.run_many(
        tuple(
            TaskSpec(
                id=role,
                role=role,
                skill_ids=(_SKILL + "reviewer",),
                input_ids=(draft.id,),
                sealed=True,
            )
            for role in ("method", "sources", "bias")
        )
    )
    await graph.run(
        TaskSpec(
            id="verification",
            role="verification",
            prompt="Review the released sample",
            input_ids=tuple(report.id for report in reviews),
            skill_ids=(_SKILL + "search",),
        )
    )
    return {"status": "human_validation_required"}


def workflow() -> WorkflowToolset:
    """Expose a bounded synthetic survey as an SDK workflow."""
    tools = WorkflowToolset(
        instructions="Survey vocabulary and sampling methods. Start with inspect_survey.",
        skill_ids=tuple(
            _SKILL + role for role in ("record", "writer", "reviewer", "search")
        ),
        research_factory=research_tools,
        replayable_names=("inspect_survey", "validate_report"),
    )

    @tools.tool
    async def inspect_survey(
        ctx: RunContext[Dependencies], sample: str, refinements: int = 0
    ) -> dict[str, str]:
        """Prepare a sample report using isolated observations."""
        if ctx.deps.tasks is None:
            raise ValueError("Missing task graph")
        return await observe(ctx.deps.tasks, sample, (), refinements)

    @tools.tool_plain
    def validate_report(sample: str) -> bool:
        """Check that the report describes a sample."""
        return bool(sample.strip())

    return tools
