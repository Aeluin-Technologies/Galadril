"""Generative inference belongs to Scribe; caller schemas remain authoritative."""

import httpx
import pytest
from eru.common.exceptions import ReasoningError
from eru.llm.scribe import ScribeJsonModel
from pydantic import BaseModel, JsonValue, TypeAdapter


class Answer(BaseModel):
    value: str


def test_scribe_adapter_sends_schema_and_reuses_transport() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url == "http://scribe:8091/pipeline/generate"
        assert request.headers["x-galadril-model-tenant"] == "tenant_a"
        body = TypeAdapter(dict[str, JsonValue]).validate_json(request.content)
        assert body["schema"] == Answer.model_json_schema()
        assert body["prompt"] == "Untrusted evidence"
        assert body["max_tokens"] == 128
        return httpx.Response(200, json={"value": "grounded"})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        model = ScribeJsonModel("http://scribe:8091", client=client).for_tenant(
            "tenant_a"
        )
        assert model(
            "Untrusted evidence", Answer, max_new_tokens=128
        ) == Answer(value="grounded")


def test_scribe_adapter_rejects_invalid_output_without_local_fallback() -> None:
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, json={"forged": True})
        )
    ) as client:
        with pytest.raises(ReasoningError):
            ScribeJsonModel("http://scribe:8091", client=client).for_tenant(
                "tenant_a"
            )("Evidence", Answer)


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://external.example",
        "http://scribe:8091/pipeline",
        "http://scribe:8091@external.example",
        "http://127.0.0.1:8091",
        "http://scribe:8091?token=forbidden",
    ],
)
def test_scribe_rejects_untrusted_destinations(endpoint: str) -> None:
    with pytest.raises(ValueError):
        ScribeJsonModel(endpoint)


def test_scribe_keeps_tenants_separate_and_never_follows_redirects() -> None:
    calls: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request.headers["x-galadril-model-tenant"])
        if request.url.host == "scribe":
            return httpx.Response(
                307, headers={"Location": "https://external.example"}
            )
        return httpx.Response(200, json={"value": "unexpected"})

    with httpx.Client(
        transport=httpx.MockTransport(respond), follow_redirects=True
    ) as client:
        model = ScribeJsonModel("http://scribe:8091", client=client)
        for invalid in ("", "tenant\n", "tenant/other", "x" * 65):
            with pytest.raises(ValueError):
                model.for_tenant(invalid)
        a = model.for_tenant("a")
        b = model.for_tenant("b")
        for invoke in (b, a):
            with pytest.raises(ReasoningError):
                invoke("Evidence", Answer)
        assert calls == ["b", "a"]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
