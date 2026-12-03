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
from galadril_scribe.runtime import Runtime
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


class ConsultationRuntime(Runtime):
    __slots__ = ()

    def toolsets(
        self, request: RunRequest, alias: str
    ) -> list[AbstractToolset[Dependencies]]:
        return []


@pytest.mark.parametrize(
    "outcome", ["allowed", "exhausted", "retry", "cancelled"]
)
def test_resumed_team_consultation_admission(
    outcome: Literal["allowed", "exhausted", "retry", "cancelled"],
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

        state = ExecutionState(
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
            cost_usd=Decimal("1" if outcome == "exhausted" else "0.5"),
            elapsed_seconds=1,
            safe=True,
            mission="Complete the synthesis",
            team_reports=TeamReports(
                reports=(AgentReport(agent_id="reviewer", content="A report."),)
            ).model_dump_json(),
        )
        async with httpx.AsyncClient() as client:
            runtime = ConsultationRuntime(
                Settings(
                    gateway_tools_url="http://gateway/tools",
                    models={
                        "local": ModelConfig(
                            model="local", base_url="http://model/v1"
                        )
                    },
                    default_model="local",
                    chat_cost_limit_usd=Decimal("1"),
                ),
                client,
                model=FunctionModel(specialist, stream_function=synthesis),
            )
            request = RunRequest(
                prompt="Continue the research",
                capability=SecretStr("a" * 64),
                resume_state=state.model_dump_json(),
                resume_source="b" * 32,
                team=TeamDefinition(
                    id="user.team.research",
                    name="Research",
                    agents=(
                        AgentDefinition(
                            id="reviewer", mission="Verify evidence"
                        ),
                    ),
                ),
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
            else:
                assert len(results) == 1
                assert "Verified the filing deadline." in results[0]

    asyncio.run(scenario())


if __name__ == "__main__":
    sys.exit(pytest.main([__file__]))
