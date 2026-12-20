"""Verify runtime outcomes while the generation model is being prepared."""

import asyncio
import sys
from pathlib import Path
from typing import Literal

import httpx
import pytest
from galadril_scribe.activity import Activity, UsageActivity
from galadril_scribe.chatgpt_accounts import (
    AccountFailure,
    AccountStatus,
    ChatGPTAccounts,
)
from galadril_scribe.contracts import Chunk, ModelConfig, RunRequest, Settings
from galadril_scribe.execution import ExecutionState, pack_text
from pydantic import SecretStr, TypeAdapter
from scribe_fixture_runtime import FixtureRuntime as Runtime

_ACTIVITY = TypeAdapter(Activity)


@pytest.mark.parametrize(
    "outcome", ["error", "timeout", "exhausted", "cancelled"]
)
def test_model_preparation_obeys_the_generation_lifecycle(
    outcome: Literal["error", "timeout", "exhausted", "cancelled"],
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        started = asyncio.Event()
        released = asyncio.Event()
        prepared_owners: list[str] = []
        owner = "b" * 64
        private_status = "Private account status message"

        class Accounts(ChatGPTAccounts):
            __slots__ = ()

            async def status(self, owner: str) -> AccountStatus:
                prepared_owners.append(owner)
                started.set()
                try:
                    if outcome == "error":
                        raise AccountFailure(private_status)
                    await asyncio.Event().wait()
                    pytest.fail("Account status must be interrupted")
                finally:
                    released.set()

        def unexpected_request(request: httpx.Request) -> httpx.Response:
            pytest.fail(
                f"Unexpected outbound call during model setup: {request.method}"
            )

        settings = Settings(
            gateway_tools_url="http://gateway/tools",
            models={
                "selected": ModelConfig(provider="openai", model="gpt-4.1-mini")
            },
            default_model="selected",
            openai_api_key=SecretStr("fixture-model-key"),
            run_timeout_seconds=1,
        )
        state = ExecutionState(
            messages=pack_text("[]"),
            requests=3,
            tool_calls=2,
            input_tokens=17,
            output_tokens=7,
            elapsed_seconds=1 if outcome == "exhausted" else 0,
            safe=True,
            mission="Complete the synthesis",
        )
        request = RunRequest(
            prompt="Continue the research",
            capability=SecretStr("a" * 64),
            openai_owner_id=owner,
            resume_state=state.model_dump_json(),
            resume_source="c" * 32,
        )
        chunks: list[Chunk] = []
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(unexpected_request)
        ) as client:
            runtime = Runtime(settings, client)
            runtime.chatgpt = Accounts(
                tmp_path / "unused.sqlite", b"x" * 32, client
            )

            async def consume() -> None:
                async for chunk in runtime.stream(request):
                    chunks.append(chunk)

            async with asyncio.timeout(3):
                if outcome == "cancelled":
                    consumer = asyncio.create_task(consume())
                    try:
                        await started.wait()
                    finally:
                        consumer.cancel()
                        with pytest.raises(asyncio.CancelledError):
                            await consumer
                else:
                    await consume()

        assert prepared_owners == ([] if outcome == "exhausted" else [owner])
        assert released.is_set() == (outcome != "exhausted")
        if outcome == "cancelled":
            assert chunks == []
            return
        assert [chunk.kind for chunk in chunks] == ["activity", "failed"]
        progress = _ACTIVITY.validate_json(chunks[0].content)
        assert isinstance(progress, UsageActivity)
        assert progress.stop_reason == (
            "error" if outcome == "error" else "timeout"
        )
        assert progress.requests == state.requests
        assert progress.tool_calls == state.tool_calls
        assert progress.input_tokens == state.input_tokens
        assert progress.output_tokens == state.output_tokens
        assert progress.elapsed_seconds >= state.elapsed_seconds
        assert chunks[-1].content == "Agent generation failed"
        assert all(private_status not in chunk.content for chunk in chunks)

    asyncio.run(scenario())


if __name__ == "__main__":
    sys.exit(pytest.main([__file__]))
