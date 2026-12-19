"""Exercise consultation admission and review reports through Runtime.stream."""

import asyncio
import sys
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Literal

import httpx
import pytest
from galadril_scribe.contracts import Chunk, ModelConfig, RunRequest, Settings
from galadril_scribe.dependencies import Dependencies
from galadril_scribe.execution import ExecutionState, pack_text
from galadril_scribe.teams import (
    AgentDefinition,
    AgentReport,
    TeamDefinition,
    TeamReports,
)
from pydantic import SecretStr
from pydantic_ai.messages import (
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.toolsets import AbstractToolset
from scribe_fixture_runtime import FixtureRuntime as Runtime


def _settings(**updates: object) -> Settings:
    return Settings.model_validate(
        {
            "gateway_tools_url": "http://gateway/tools",
            "models": {
                "local": ModelConfig(model="local", base_url="http://model/v1")
            },
            "default_model": "local",
            **updates,
        }
    )


def _resumed_request(
    reports: tuple[AgentReport, ...], *, cost: Decimal | None = None
) -> RunRequest:
    return RunRequest(
        prompt="Continue the research",
        capability=SecretStr("a" * 64),
        resume_state=ExecutionState(
            messages=pack_text(
                ModelMessagesTypeAdapter.dump_json(
                    [
                        ModelRequest(
                            parts=[
                                UserPromptPart("Continue from the checkpoint")
                            ]
                        ),
                    ]
                ).decode()
            ),
            requests=1,
            tool_calls=0,
            input_tokens=8,
            output_tokens=2,
            cost_usd=cost,
            elapsed_seconds=1,
            safe=True,
            mission="Complete the synthesis",
            team_reports=TeamReports(reports=reports).model_dump_json(),
        ).model_dump_json(),
        resume_source="b" * 32,
        team=TeamDefinition(
            id="user.team.research",
            name="Research",
            agents=(AgentDefinition(id="reviewer", mission="Verify evidence"),),
        ),
    )


class ConsultationRuntime(Runtime):
    __slots__ = ()

    def toolsets(
        self,
        request: RunRequest,
        alias: str,
        *,
        allow_registered_mcp: bool = True,
    ) -> list[AbstractToolset[Dependencies]]:
        return []


@pytest.mark.parametrize(
    "outcome", ["allowed", "exhausted", "retry", "cancelled", "oversized"]
)
def test_resumed_team_consultation_admission(
    outcome: Literal["allowed", "exhausted", "retry", "cancelled", "oversized"],
) -> None:
    async def scenario() -> None:
        specialist_calls = 0
        results: list[str] = []
        entered = asyncio.Event()
        released = asyncio.Event()

        async def specialist_result() -> str:
            nonlocal specialist_calls
            specialist_calls += 1
            entered.set()
            try:
                if outcome == "retry":
                    raise RuntimeError("Specialist unavailable")
                if outcome == "cancelled":
                    await asyncio.Event().wait()
                if outcome == "oversized":
                    return "Evidence collected. " * 500
                return "Verified the filing deadline."
            finally:
                released.set()

        async def specialist(
            messages: list[ModelMessage], info: AgentInfo
        ) -> ModelResponse:
            return ModelResponse(parts=[TextPart(await specialist_result())])

        async def synthesis(
            messages: list[ModelMessage], info: AgentInfo
        ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
            if "Verify evidence" in (info.instructions or ""):
                yield await specialist_result()
                return
            last = messages[-1]
            if isinstance(last, ModelRequest):
                for part in last.parts:
                    if (
                        isinstance(part, ToolReturnPart)
                        and part.tool_name == "consult_specialist"
                    ):
                        assert isinstance(part.content, str)
                        results.append(part.content)
                        if outcome != "retry" or len(results) == 2:
                            yield "Synthesis complete."
                            return
                        break
            assert any(
                tool.name == "consult_specialist"
                for tool in info.function_tools
            )
            yield {
                0: DeltaToolCall(
                    name="consult_specialist",
                    tool_call_id=f"consult-{len(results)}",
                    json_args='{"agent_id":"reviewer","question":"What was the filing deadline?"}',
                )
            }

        request = _resumed_request(
            (AgentReport(agent_id="reviewer", content="A report."),),
            cost=Decimal("1" if outcome == "exhausted" else "0.5"),
        )
        async with httpx.AsyncClient() as client:
            runtime = ConsultationRuntime(
                _settings(chat_cost_limit_usd="1"),
                client,
                model=FunctionModel(specialist, stream_function=synthesis),
            )
            chunks: list[Chunk] = []

            async def consume() -> None:
                async for chunk in runtime.stream(request):
                    chunks.append(chunk)

            async with asyncio.timeout(5):
                if outcome == "cancelled":
                    consumption = asyncio.create_task(consume())
                    try:
                        await entered.wait()
                    finally:
                        consumption.cancel()
                        with pytest.raises(asyncio.CancelledError):
                            await consumption
                    assert released.is_set()
                    assert not results
                    assert all(
                        chunk.kind not in {"completed", "failed"}
                        for chunk in chunks
                    )
                    return
                await consume()

        assert chunks[-1].kind == "completed"
        operations = [chunk.content for chunk in chunks if chunk.kind == "tool"]
        unavailable = "Specialist unavailable for this follow-up."
        if outcome == "exhausted":
            assert specialist_calls == 0
            assert operations == []
            assert results == [unavailable]
        else:
            assert specialist_calls == 1
            assert operations == ["consult_specialist"]
            if outcome == "retry":
                assert results == [
                    "Specialist could not complete this follow-up.",
                    unavailable,
                ]
            elif outcome == "oversized":
                assert results == [
                    "Specialist follow-up exceeded its report budget."
                ]
            else:
                assert len(results) == 1
                assert "Verified the filing deadline." in results[0]

    asyncio.run(scenario())


@pytest.mark.parametrize("request_limit", [4, 8])
def test_isolated_archive_reports_reserve_disclosure_and_synthesis_turns(
    request_limit: int,
) -> None:
    async def scenario() -> None:
        archived_report = "Earlier independent review."
        results: list[str] = []
        reserved = request_limit == 4

        async def synthesis(
            messages: list[ModelMessage], info: AgentInfo
        ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
            assert "Verify evidence" not in (info.instructions or "")
            tools = {tool.name for tool in info.function_tools}
            if reserved:
                assert tools.isdisjoint(
                    {"consult_specialist", "read_isolated_reports"}
                )
                yield "Synthesis complete."
                return
            last = messages[-1]
            if isinstance(last, ModelRequest):
                for part in last.parts:
                    if isinstance(part, ToolReturnPart):
                        assert isinstance(part.content, str)
                        results.append(part.content)
            if not results:
                assert {"consult_specialist", "read_isolated_reports"} <= tools
                assert archived_report not in str(messages)
                yield {
                    0: DeltaToolCall(
                        name="read_isolated_reports", json_args="{}"
                    )
                }
            elif len(results) == 1:
                assert archived_report in results[0]
                yield {
                    0: DeltaToolCall(
                        name="consult_specialist",
                        json_args='{"agent_id":"reviewer","question":"Check the date."}',
                    )
                }
            else:
                yield "Synthesis complete."

        request = _resumed_request(
            (
                AgentReport(agent_id="reviewer", content="Current report."),
                AgentReport(agent_id="retired", content=archived_report),
            )
        )
        async with httpx.AsyncClient() as client:
            runtime = ConsultationRuntime(
                _settings(max_model_requests=request_limit),
                client,
                model=FunctionModel(stream_function=synthesis),
            )
            chunks = [chunk async for chunk in runtime.stream(request)]
        assert chunks[-1].kind == "completed"
        assert not any(chunk.kind == "tool" for chunk in chunks)
        if reserved:
            assert results == []
        else:
            assert len(results) == 2
            assert results[1] == "Specialist unavailable for this follow-up."

    asyncio.run(scenario())


if __name__ == "__main__":
    sys.exit(pytest.main([__file__]))
