"""Exercise Avro source resolution against real schema files and a typed registry."""

from dataclasses import dataclass, field
from pathlib import Path

import pytest
from galadril_vision.connectors.kafka.resolver import DynamicEventResolver

_IMAGE = '{"type":"record","name":"Image","namespace":"fixture"}'
_AUDIO = '{"type":"record","name":"Audio","namespace":"fixture"}'


@dataclass(frozen=True, slots=True)
class _Source:
    id: str
    schema_path: str


@dataclass(frozen=True, slots=True)
class _Schema:
    schema_str: str | None


@dataclass(slots=True)
class _Registry:
    schemas: dict[int, str | None] = field(default_factory=dict)
    fail_once: set[int] = field(default_factory=set)
    requests: list[int] = field(default_factory=list)
    closed: bool = False

    async def get_schema(self, schema_id: int) -> _Schema:
        self.requests.append(schema_id)
        if schema_id in self.fail_once:
            self.fail_once.remove(schema_id)
            raise ConnectionError("fixture registry unavailable")

        return _Schema(self.schemas[schema_id])

    async def aclose(self) -> None:
        self.closed = True


@pytest.fixture
def registry(monkeypatch: pytest.MonkeyPatch) -> _Registry:
    client = _Registry()

    def create_client(_config: object) -> _Registry:
        return client

    monkeypatch.setattr(
        "galadril_vision.connectors.kafka.resolver.AsyncSchemaRegistryClient",
        create_client,
    )
    return client


@pytest.fixture
def sources(tmp_path: Path) -> tuple[_Source, ...]:
    image = tmp_path / "image.avsc"
    audio = tmp_path / "audio.avsc"
    image.write_text(_IMAGE, encoding="utf-8")
    audio.write_text(_AUDIO, encoding="utf-8")
    return (
        _Source("image_source", str(image)),
        _Source("audio_source", str(audio)),
    )


def _message(schema_id: int) -> bytes:
    return b"\x00" + schema_id.to_bytes(4) + b"fixture"


def test_index_ignores_malformed_local_schema(
    registry: _Registry, sources: tuple[_Source, ...], tmp_path: Path
) -> None:
    broken = tmp_path / "broken.avsc"
    broken.write_text("invalid json", encoding="utf-8")
    resolver = DynamicEventResolver(
        (*sources, _Source("broken_source", str(broken))), "http://fixture"
    )

    assert resolver.record_name_to_event_type == {
        "fixture.Image": "image_source",
        "Image": "image_source",
        "fixture.Audio": "audio_source",
        "Audio": "audio_source",
    }
    assert registry.requests == []


@pytest.mark.anyio
async def test_invalid_headers_do_not_query_schema_registry(
    registry: _Registry, sources: tuple[_Source, ...]
) -> None:
    resolver = DynamicEventResolver(sources, "http://fixture")

    assert await resolver.resolve_event_type(b"\x01\x00\x00") == "UNKNOWN"
    assert (
        await resolver.resolve_event_type(b"\x01\x00\x00\x00\x02content")
        == "UNKNOWN"
    )
    assert registry.requests == []


@pytest.mark.anyio
async def test_completed_schema_decisions_are_cached(
    registry: _Registry, sources: tuple[_Source, ...]
) -> None:
    registry.schemas[1] = f'["null",{_AUDIO}]'
    registry.schemas[2] = '{"type":"record","name":"Unconfigured"}'
    resolver = DynamicEventResolver(sources, "http://fixture")

    for _ in range(2):
        assert await resolver.resolve_event_type(_message(1)) == "audio_source"
        assert await resolver.resolve_event_type(_message(2)) == "UNKNOWN"

    assert registry.requests == [1, 2]


@pytest.mark.anyio
@pytest.mark.parametrize("invalid", [None, "", '{"not valid json"'])
async def test_malformed_registry_payload_does_not_define_a_source(
    registry: _Registry, sources: tuple[_Source, ...], invalid: str | None
) -> None:
    registry.schemas[5] = invalid
    resolver = DynamicEventResolver(sources, "http://fixture")

    assert await resolver.resolve_event_type(_message(5)) == "UNKNOWN"
    registry.schemas[5] = _IMAGE
    assert await resolver.resolve_event_type(_message(5)) == "image_source"
    assert registry.requests == [5, 5]


@pytest.mark.anyio
async def test_transient_registry_failure_does_not_poison_schema_id(
    registry: _Registry, sources: tuple[_Source, ...]
) -> None:
    registry.schemas[5] = _IMAGE
    registry.fail_once.add(5)
    resolver = DynamicEventResolver(sources, "http://fixture")

    assert await resolver.resolve_event_type(_message(5)) == "UNKNOWN"
    assert await resolver.resolve_event_type(_message(5)) == "image_source"
    assert await resolver.resolve_event_type(_message(5)) == "image_source"
    assert registry.requests == [5, 5]


@pytest.mark.anyio
async def test_named_non_record_schema_never_routes_to_a_record_source(
    registry: _Registry, sources: tuple[_Source, ...]
) -> None:
    registry.schemas[6] = (
        '{"type":"fixed","name":"Image","namespace":"fixture","size":16}'
    )
    resolver = DynamicEventResolver(sources, "http://fixture")

    assert await resolver.resolve_event_type(_message(6)) == "UNKNOWN"


@pytest.mark.anyio
async def test_resolver_releases_its_registry_client(
    registry: _Registry, sources: tuple[_Source, ...]
) -> None:
    resolver = DynamicEventResolver(sources, "http://fixture")

    await resolver.close()

    assert registry.closed


@pytest.fixture
def anyio_backend() -> str:
    """Run async contracts on the production asyncio backend."""
    return "asyncio"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
