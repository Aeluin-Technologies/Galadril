"""Check the isolated fixture contracts before composing the live services."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from catalog import build_catalog
from cryptography import x509
from model import app
from pydantic import JsonValue, TypeAdapter
from signalprobe_contract import (
    AUDIENCE,
    CALL_ID,
    CAPABILITY_ID,
    MODEL_TOOL,
    WORKLOAD,
    operator_routes,
)
from tls_bundle import issue_provider_certificate

_JSON = TypeAdapter(JsonValue)


@pytest.fixture
def anyio_backend() -> str:
    """Use asyncio, as the provider will under Uvicorn."""
    return "asyncio"


@pytest.mark.anyio
async def test_catalogue_exports_packaged_schema_and_rejects_bad_digest() -> (
    None
):
    """The operator approval derives from the provider's actual tool schema."""
    with pytest.raises(ValueError, match="manifest digest"):
        await build_catalog("invalid")
    digest = "a" * 64
    catalog = await build_catalog(digest)
    assert operator_routes(digest) == {
        WORKLOAD: {
            "artifact_sha256": digest,
            "audience": AUDIENCE,
            "endpoint": AUDIENCE,
        }
    }
    serialized = json.dumps(catalog)
    assert CAPABILITY_ID in serialized and AUDIENCE in serialized
    assert '"artifact_sha256": "' + "a" * 64 + '"' in serialized
    assert '"required": ["text"]' in serialized
    assert '"required": ["words"]' in serialized


@pytest.mark.anyio
async def test_model_fails_closed_and_only_reflects_the_tool_result() -> None:
    """The test model may choose a tool but cannot produce the expected count."""
    user: dict[str, JsonValue] = {
        "role": "user",
        "content": [
            {"type": "text", "text": "Count exactly this text: one two"}
        ],
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://fixture"
    ) as client:
        missing = await client.post(
            "/v1/chat/completions", json={"messages": [user]}
        )
        assert missing.status_code == 422
        selected = await client.post(
            "/v1/chat/completions",
            json={
                "messages": [user],
                "tools": [{"function": {"name": MODEL_TOOL}}],
            },
        )
        assert selected.status_code == 200 and MODEL_TOOL in selected.text
        reply = await client.post(
            "/v1/chat/completions",
            json={
                "messages": [
                    user,
                    {
                        "role": "tool",
                        "tool_call_id": CALL_ID,
                        "content": '{"words":17}',
                    },
                ]
            },
        )
        assert reply.status_code == 200
        first_event, *_ = reply.text.split("\n\n")
        decoded = _JSON.validate_json(first_event.removeprefix("data: "))
        assert isinstance(decoded, dict)
        choices = decoded.get("choices")
        assert isinstance(choices, list)
        (choice,) = choices
        assert isinstance(choice, dict)
        delta = choice.get("delta")
        assert isinstance(delta, dict)
        text = delta.get("content")
        assert isinstance(text, str)
        assert _JSON.validate_json(text) == {"signalprobe": {"words": 17}}


def test_provider_certificate_is_limited_to_the_fixture_hostname() -> None:
    """Only a single server-auth leaf chains to the disposable test root."""
    issued = issue_provider_certificate(datetime.now(UTC))
    authority = x509.load_pem_x509_certificate(issued.authority)
    server = x509.load_pem_x509_certificate(issued.certificate)
    server.verify_directly_issued_by(authority)
    assert server.extensions.get_extension_for_class(
        x509.SubjectAlternativeName
    ).value.get_values_for_type(x509.DNSName) == [WORKLOAD]
    assert authority.extensions.get_extension_for_class(
        x509.BasicConstraints
    ).value.ca
    assert not server.extensions.get_extension_for_class(
        x509.BasicConstraints
    ).value.ca
    assert issued.private_key.startswith(b"-----BEGIN PRIVATE KEY-----")


def test_fixture_sources_pass_the_locked_ruff_checks() -> None:
    """Use Bazel's pinned Ruff with the repository's existing lint configuration."""
    root = Path(os.environ["TEST_SRCDIR"]) / os.environ["TEST_WORKSPACE"]
    package = root / "tests/e2e/fixtures/signalprobe_mcp"
    sources = [
        str(package / name)
        for name in (
            "catalog.py",
            "fixture_test.py",
            "model.py",
            "provider.py",
            "signalprobe_contract.py",
            "tls_bundle.py",
        )
    ]
    for options in (("check",), ("format", "--check")):
        subprocess.run(
            [
                sys.executable,
                "-m",
                "ruff",
                *options,
                "--config",
                str(root / "pyproject.toml"),
                "--no-cache",
                *sources,
            ],
            check=True,
        )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
