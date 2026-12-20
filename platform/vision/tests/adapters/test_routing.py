"""Native branch handlers preserve payloads and delegate model selection to Scribe."""

import asyncio
import json
from collections.abc import AsyncGenerator, Iterator
from contextlib import asynccontextmanager
from typing import Literal, cast
from unittest.mock import patch
from uuid import uuid4

import httpx
import pytest
from galadril_ontology import GolDenied, protected_gol_effect
from galadril_pipeline.config import PipelineStep, StepType
from galadril_pipeline.events import PipelineCommand
from galadril_pipeline.telemetry_contract import VisionResourceClass
from galadril_vision.adapters.routing import (
    RegexRouter,
    RoutingStepAdapter,
    SlmRouter,
)
from pydantic import JsonValue


@pytest.fixture(autouse=True)
def _unit_release_policy() -> Iterator[None]:
    """Supply an explicit permit for tests of the routing transport."""

    @asynccontextmanager
    async def scope(**_kwargs: object) -> AsyncGenerator[None]:
        yield

    with patch(
        "galadril_vision.adapters.routing.protected_gol_effect",
        new=scope,
    ):
        yield


def step(
    strategy: Literal["regex", "slm", "metadata"] = "regex",
    **options: JsonValue,
) -> PipelineStep:
    params: dict[str, JsonValue] = {}
    if strategy == "regex":
        params = {
            "field": "record.text",
            "pattern": r"dossier (?P<case>\d+)",
            "match_branch": "legal",
            "default_branch": "general",
            "gol_transfer_symbol_key": "communication.mail::Message",
        }
    elif strategy == "slm":
        params = {
            "field": "record.text",
            "instructions": "Classify",
            "fallback_models": ["api"],
            "gol_transfer_symbol_key": "communication.mail::Message",
        }

    return PipelineStep.model_validate(
        {
            "step": "choose",
            "type": "route",
            "routing": strategy,
            "model": "local" if strategy == "slm" else None,
            "input_from": ["input"],
            "branches": {"legal": ["law"], "general": ["archive"]},
            "params": params | options,
        }
    )


def command(
    text: str = "dossier 42", *, metadata: dict[str, JsonValue] | None = None
) -> PipelineCommand:
    record: dict[str, JsonValue] = {"text": text}
    if metadata is not None:
        record["metadata"] = metadata

    return PipelineCommand(
        correlation_id=uuid4(),
        tenant_id="a",
        pipeline="p",
        step="choose",
        step_type=StepType.ROUTE,
        resource_class=VisionResourceClass.CPU,
        payload={"record": record},
    )


def _scribe_request(request: httpx.Request) -> dict[str, JsonValue]:
    return cast("dict[str, JsonValue]", json.loads(request.content))


def _scribe_content(request: httpx.Request) -> object:
    text = _scribe_request(request)["text"]
    assert isinstance(text, str)
    return cast(object, json.loads(text))


def test_regex_extracts_and_selects_only_a_declared_branch() -> None:
    definition = step()
    handler = RoutingStepAdapter(definition, "http://scribe")
    event = command()
    result = asyncio.run(handler.execute(event, definition))
    assert result["branch"] == "legal"
    assert result["extractions"] == {"case": "42"}
    assert result["record"] is event.payload["record"]
    assert (
        asyncio.run(handler.execute(command("unmatched"), definition))["branch"]
        == "general"
    )


def test_regex_input_and_runtime_are_bounded() -> None:
    definition = step()
    handler = RegexRouter(definition)
    with pytest.raises(ValueError, match="bounded"):
        asyncio.run(handler.execute(command("a" * 262145), definition))
    definition = step(pattern="(a+)+$", timeout_seconds=0.001)
    with pytest.raises(TimeoutError):
        asyncio.run(
            RegexRouter(definition).execute(
                command("a" * 60000 + "!"), definition
            )
        )


def test_slm_uses_scribe_aliases_and_records_the_actual_fallback() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        body = _scribe_request(request)
        assert request.url == "http://scribe/pipeline/route"
        assert request.headers["x-galadril-model-tenant"] == "a"
        assert body["model_alias"] == "local"
        assert body["fallback_models"] == ["api"]
        assert body["labels"] == ["legal", "general"]
        assert "api_key" not in body
        return httpx.Response(
            200,
            json={"branch": "legal", "model_alias": "api", "fallback": True},
        )

    async def run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(respond)
        ) as client:
            definition = step("slm")
            event = command()
            result = await SlmRouter(
                definition, "http://scribe", client=client
            ).execute(event, definition)
            assert result["routing_model"] == "api"
            assert result["routing_fallback"] is True
            assert result["record"] is event.payload["record"]

    asyncio.run(run())


@pytest.mark.parametrize(
    "body",
    [
        {"branch": "outside", "model_alias": "api", "fallback": True},
        {"branch": "legal"},
        {"branch": "legal", "model_alias": "api", "fallback": "false"},
        {"branch": "legal", "model_alias": "api", "fallback": 1},
    ],
)
def test_scribe_cannot_return_an_undeclared_or_invalid_decision(
    body: dict[str, object],
) -> None:
    async def run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json=body)
            )
        ) as client:
            definition = step("slm")
            with pytest.raises(ValueError):
                await SlmRouter(
                    definition, "http://scribe", client=client
                ).execute(command(), definition)

    asyncio.run(run())


def test_compiled_transfer_preserves_the_same_payload() -> None:
    from galadril_vision.adapters.routing import ForwardingStepAdapter

    definition = PipelineStep.model_validate(
        {"step": "send", "type": "forward", "input_from": ["input"]}
    )
    event = command()
    assert (
        asyncio.run(ForwardingStepAdapter().execute(event, definition))
        is event.payload
    )


def test_regex_can_select_a_metadata_title_without_using_document_text() -> (
    None
):
    definition = step(field="record.metadata.title")
    event = command("unrelated content", metadata={"title": "dossier 42"})
    result = asyncio.run(RegexRouter(definition).execute(event, definition))
    assert result["branch"] == "legal"


def test_metadata_conditions_match_expected_values_without_type_coercion() -> (
    None
):
    definition = step(
        "metadata",
        conditions={
            "record.metadata.date": "2026-10-23",
            "record.metadata.title": "Appeal",
        },
        match_branch="legal",
        default_branch="general",
    )
    handler = RoutingStepAdapter(definition, "http://scribe")
    metadata: dict[str, JsonValue] = {
        "date": "2026-10-23",
        "title": "Appeal",
        "private": "excluded",
    }

    event = command(metadata=metadata)
    assert asyncio.run(handler.execute(event, definition))["branch"] == "legal"

    event = command(metadata=metadata | {"date": 20261023})
    assert (
        asyncio.run(handler.execute(event, definition))["branch"] == "general"
    )


def test_slm_receives_document_content_and_only_selected_metadata() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        content = _scribe_content(request)
        assert content == {
            "content": "dossier 42",
            "metadata": {"record.metadata.title": "Appeal"},
        }
        return httpx.Response(
            200,
            json={"branch": "legal", "model_alias": "local", "fallback": False},
        )

    async def run() -> None:
        definition = step("slm", metadata_fields=["record.metadata.title"])
        event = command(metadata={"title": "Appeal", "private": "excluded"})
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(respond)
        ) as client:
            await SlmRouter(definition, "http://scribe", client=client).execute(
                event, definition
            )

    asyncio.run(run())


def test_absent_optional_metadata_does_not_prevent_slm_content_routing() -> (
    None
):
    def respond(request: httpx.Request) -> httpx.Response:
        assert _scribe_content(request) == {
            "content": "dossier 42",
            "metadata": {"record.metadata.title": None},
        }
        return httpx.Response(
            200,
            json={"branch": "legal", "model_alias": "local", "fallback": False},
        )

    async def run() -> None:
        definition = step("slm", metadata_fields=["record.metadata.title"])
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(respond)
        ) as client:
            await SlmRouter(definition, "http://scribe", client=client).execute(
                command(), definition
            )

    asyncio.run(run())


@pytest.mark.parametrize(
    ("title", "message"),
    [
        ("a" * 65536, "Routing content and metadata exceed limit"),
        (float("nan"), "Routing metadata must be valid JSON"),
        (float("inf"), "Routing metadata must be valid JSON"),
    ],
)
def test_unserializable_or_oversized_metadata_does_not_reach_scribe(
    title: JsonValue, message: str
) -> None:
    def respond(_request: httpx.Request) -> httpx.Response:
        pytest.fail("Invalid routing metadata reached Scribe")

    async def run() -> None:
        definition = step("slm", metadata_fields=["record.metadata.title"])
        event = command(metadata={"title": title})
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(respond)
        ) as client:
            with pytest.raises(ValueError, match=message):
                await SlmRouter(
                    definition, "http://scribe", client=client
                ).execute(event, definition)

    asyncio.run(run())


def test_scribe_decision_limit_applies_across_response_chunks() -> None:
    class OversizedDecision(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self) -> AsyncGenerator[bytes]:
            yield b" " * 2048
            yield b" " * 2049
            pytest.fail("Scribe response was read after crossing the limit")

        async def aclose(self) -> None:
            self.closed = True

    async def run() -> None:
        stream = OversizedDecision()

        def respond(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, stream=stream)

        definition = step("slm")
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(respond)
        ) as client:
            with pytest.raises(
                ValueError, match="Routing decision exceeds limit"
            ):
                await SlmRouter(
                    definition, "http://scribe", client=client
                ).execute(command(), definition)
            assert stream.closed

    asyncio.run(run())


@pytest.mark.parametrize("cut", [1, 2048, 4095])
def test_exact_limit_keeps_the_same_decision_across_response_chunks(
    cut: int,
) -> None:
    """Accept an exact-limit decision independent of transport chunk sizes."""
    expected = {"branch": "legal", "model_alias": "api", "fallback": True}
    body = json.dumps(expected).encode().ljust(4096, b" ")

    class BoundedDecision(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self) -> AsyncGenerator[bytes]:
            yield body[:cut]
            yield body[cut:]

        async def aclose(self) -> None:
            self.closed = True

    async def run() -> None:
        stream = BoundedDecision()

        def respond(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, stream=stream)

        definition = step("slm")
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(respond)
        ) as client:
            response = await SlmRouter(
                definition, "http://scribe", client=client
            ).execute(command(), definition)
            assert response["branch"] == "legal"
            assert response["routing_model"] == "api"
            assert response["routing_fallback"] is True
            assert stream.closed

    asyncio.run(run())


def test_business_conditions_require_both_recipient_and_subject_without_payload_paths() -> (
    None
):
    from galadril_vision.adapters.routing import ConditionRouter

    definition = PipelineStep.model_validate(
        {
            "step": "selected",
            "type": "filter",
            "input_from": ["mail"],
            "params": {
                "conditions": [
                    {
                        "field": "recipient",
                        "operator": "equals",
                        "value": "support@example.org",
                    },
                    {
                        "field": "subject",
                        "operator": "contains",
                        "value": "Invoice",
                    },
                ]
            },
        }
    )
    handler = ConditionRouter(definition)
    event = command().model_copy(
        update={
            "payload": {
                "record": {
                    "raw_payload": {
                        "metadata": {
                            "condition_fields_v1": {
                                "recipient": ["support@example.org"],
                                "subject": ["Invoice 42"],
                            }
                        }
                    }
                }
            }
        }
    )
    result = asyncio.run(handler.execute(event, definition))
    assert result["filter_accepted"] is True
    assert result["record"] is event.payload["record"]
    event = event.model_copy(
        update={
            "payload": {
                "record": {
                    "raw_payload": {
                        "metadata": {
                            "condition_fields_v1": {
                                "recipient": ["other@example.org"],
                                "subject": ["Invoice 42"],
                            }
                        }
                    }
                }
            }
        }
    )
    assert (
        asyncio.run(handler.execute(event, definition))["filter_accepted"]
        is False
    )


def test_slm_without_trusted_transfer_cannot_send_private_content() -> None:
    async def run() -> None:
        calls: list[bytes] = []

        def response(request: httpx.Request) -> httpx.Response:
            calls.append(request.content)
            return httpx.Response(
                200,
                json={
                    "branch": "legal",
                    "model_alias": "local",
                    "fallback": False,
                },
            )

        definition = step("slm")
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(response)
        ) as client:
            with (
                patch(
                    "galadril_vision.adapters.routing.protected_gol_effect",
                    new=protected_gol_effect,
                ),
                pytest.raises(GolDenied),
            ):
                await SlmRouter(
                    definition, "http://scribe", client=client
                ).execute(command("private-document"), definition)
        assert calls == []

    asyncio.run(run())


def test_explicit_gol_routes_are_distinct_from_algorithm_options() -> None:
    definition = step(gol_transfer_symbol_key="communication.mail::Message")
    result = asyncio.run(RegexRouter(definition).execute(command(), definition))
    assert result["branch"] == "legal"


def test_route_adapter_rejects_steps_without_a_routing_strategy() -> None:
    definition = PipelineStep.model_validate(
        {"step": "persist", "type": "sink"}
    )

    with pytest.raises(ValueError, match="Unknown native routing strategy"):
        RoutingStepAdapter(definition, "http://scribe")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
