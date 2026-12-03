"""Actor serialization must never retain a live Gateway transport."""

import asyncio
from importlib import import_module
from typing import Protocol, runtime_checkable
from unittest.mock import patch

import pytest
from galadril_ontology import GatewayGolClient


@runtime_checkable
class _ActorSerializer(Protocol):
    """The two operations Ray's cloudpickle codec provides for actor state."""

    def dumps(self, value: object) -> bytes: ...

    def loads(self, payload: bytes) -> object: ...


def test_runtime_transport_is_created_inside_the_actor() -> None:
    client = GatewayGolClient("http://api-proxy:8082")
    serializer = import_module("cloudpickle")
    assert isinstance(serializer, _ActorSerializer)
    restored = serializer.loads(serializer.dumps(client))
    assert isinstance(restored, GatewayGolClient)
    with patch("galadril_ontology.client.httpx.AsyncClient") as factory:
        asyncio.run(restored.close())
        factory.assert_not_called()


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
