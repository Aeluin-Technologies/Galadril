"""Model replacement, placement pressure and effective Ray receipts."""

import asyncio
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import time_ns
from unittest.mock import patch
from uuid import uuid4

import httpx
from galadril_pipeline.embedding_profiles import EmbeddingProfile, Encoder
from galadril_pipeline.model_contracts import (
    EmbeddingInput,
    ModelArtifact,
    ModelDefinition,
    ModelExecution,
    ModelPlan,
    ModelRoute,
    RayTarget,
)
from galadril_scientific_worker import model_listener
from galadril_scientific_worker.model_actor import LocalCall, ModelActor
from galadril_scientific_worker.model_listener import ActorPool, model_app
from pydantic import JsonValue, TypeAdapter


def _call(revision: str, slot: str = "entity.embedding") -> LocalCall:
    def encoder(role: str) -> Encoder:
        return Encoder.observe(
            model=role,
            revision="v1",
            artifact_sha256="a" * 64,
            modalities=("text",),
            preprocessing="native",
            tokenizer="native",
            pooling="last",
            normalization="l2",
            parameters={},
            instruction="",
        )

    profile = EmbeddingProfile.create(
        index=encoder("index"),
        query=encoder("query"),
        dimension=2,
        metric="cosine",
    )
    execution_id = str(uuid4())

    def route(role: str) -> ModelRoute:
        return ModelRoute(
            execution=ModelExecution(
                tenant="tenant_a",
                capability="embedding",
                slot=slot,
                origin="platform",
                profile_revision=revision * 40,
                execution_id=execution_id,
                deployment=role,
                model=role,
                revision="v1",
                provider="ray",
                adapter="qwen3",
                contract_sha256="b" * 64,
                remote_weights_unverified=False,
            ),
            definition=ModelDefinition(
                id=role,
                model=role,
                capabilities=("embedding",),
                modalities=("text",),
                input_schema="text",
                output_schema="vector",
                max_batch=8,
                context=8192,
                streaming=False,
                partition="none",
                composition="single",
            ),
            target=RayTarget(
                kind="ray",
                runtime="qwen3",
                cpus=1,
                gpus=0,
                artifact=ModelArtifact(
                    version="v1",
                    license="Apache-2.0",
                    weights="a" * 64,
                    tokenizer="b" * 64,
                    preprocessing="c" * 64,
                ),
            ),
        )

    index = route("index")
    return LocalCall(
        tenant="tenant_a",
        slot=slot,
        capability="embedding",
        plan=ModelPlan(
            execution=index.execution,
            definition=index.definition,
            target=index.target,
            embedding_profile=profile,
            query=route("query"),
        ),
        input=EmbeddingInput(texts=("test",), query=True),
    )


class _Method:
    def remote(self, data: bytes) -> bytes:
        return b'{"output": {}, "usage": {}}'


class _Handle:
    def __init__(self) -> None:
        self.execute = _Method()


class _Cluster:
    """Hold one CPU per resident until Ray receives an explicit retirement."""

    def __init__(self) -> None:
        self.actors: list[_Handle] = []
        self.cpus = 2
        self.started = Event()
        self.ready = Event()
        self.ready.set()

    def available_resources(self) -> dict[str, float]:
        return {"CPU": self.cpus - len(self.actors)}

    def remote(self, actor: type[ModelActor]) -> "_Factory":
        return _Factory(self)

    def get(self, ref: object, /, *, timeout: float) -> object:
        first = not self.started.is_set()
        self.started.set()
        if len(self.actors) > self.cpus or (
            first and not self.ready.wait(timeout)
        ):
            raise TimeoutError("No available CPU")
        return ref

    def kill(self, actor: object, /, *, no_restart: bool) -> None:
        if not isinstance(actor, _Handle) or not no_restart:
            raise ValueError("Unexpected actor")
        self.actors.remove(actor)


class _Factory:
    def __init__(self, cluster: _Cluster) -> None:
        self.cluster = cluster

    def options(self, **settings: int) -> "_Factory":
        return self

    def remote(self, scope: str) -> _Handle:
        actor = _Handle()
        self.cluster.actors.append(actor)
        return actor


class ListenerTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.cluster = _Cluster()
        with patch.object(model_listener, "ray", self.cluster):
            self.pool = ActorPool(self.root, 2, 5)
        self.addCleanup(self.pool.close)

    async def test_changed_binding_retires_old_idle_actor_before_capacity(
        self,
    ) -> None:
        await self.pool.execute(_call("a"))
        (first,) = self.cluster.actors
        await self.pool.execute(_call("a"))
        self.assertEqual(self.cluster.actors, [first])
        await self.pool.execute(_call("b"))
        self.assertNotIn(first, self.cluster.actors)
        self.assertEqual(self.pool.resident_count, 1)

    async def test_single_cpu_can_move_to_another_slot(self) -> None:
        self.cluster.cpus = 1
        await self.pool.execute(_call("a"))
        await self.pool.execute(_call("b", "document.embedding"))
        self.assertEqual(self.pool.resident_count, 1)

    async def test_busy_actor_is_not_retired_by_a_new_binding(self) -> None:
        self.cluster.ready.clear()
        first = asyncio.create_task(self.pool.execute(_call("a")))
        try:
            self.assertTrue(
                await asyncio.to_thread(self.cluster.started.wait, 2)
            )
            (running,) = self.cluster.actors
            await self.pool.execute(_call("b"))
            self.assertIn(running, self.cluster.actors)
        finally:
            self.cluster.ready.set()
            await first
        self.assertNotIn(running, self.cluster.actors)

    async def test_missing_duplicate_or_expired_deadlines_never_dispatch(
        self,
    ) -> None:
        key = self.root / "key"
        key.write_bytes(bytes(32))
        name = "x-galadril-model-deadline"
        current = time_ns() // 1_000_000
        live = (name, str(current + 10_000))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=model_app(self.pool, key)),
            base_url="http://vision",
        ) as client:
            cases: list[list[tuple[str, str]]] = [
                [],
                [live, live],
                [(name, str(current - 1))],
                [(name, "invalid")],
            ]
            for entries in cases:
                response = await client.post(
                    "/internal/models/execute",
                    headers=[
                        ("Authorization", "Bearer " + bytes(32).hex()),
                        *entries,
                    ],
                    content=_call("a").model_dump_json(),
                )
                self.assertFalse(response.is_success)
        self.assertFalse(self.cluster.started.is_set())

    async def test_effect_timeout_retires_an_uncertain_resident(self) -> None:
        key = self.root / "key"
        key.write_bytes(bytes(32))
        await self.pool.execute(_call("a"))
        self.cluster.started.clear()
        self.cluster.ready.clear()
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=model_app(self.pool, key)),
                base_url="http://vision",
            ) as client:
                response = await client.post(
                    "/internal/models/execute",
                    headers={
                        "Authorization": "Bearer " + bytes(32).hex(),
                        "x-galadril-model-deadline": str(
                            time_ns() // 1_000_000 + 500
                        ),
                    },
                    content=_call("a").model_dump_json(),
                )
                self.assertFalse(response.is_success)
                self.assertTrue(self.cluster.started.is_set())
                self.assertEqual(self.pool.resident_count, 0)
        finally:
            self.cluster.ready.set()

    async def test_ray_receipt_names_the_query_not_the_index(self) -> None:
        key = self.root / "key"
        key.write_bytes(bytes(32))
        call = _call("a")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=model_app(self.pool, key)),
            base_url="http://vision",
        ) as client:
            response = await client.post(
                "/internal/models/execute",
                headers={
                    "Authorization": "Bearer " + bytes(32).hex(),
                    "x-galadril-model-deadline": str(
                        time_ns() // 1_000_000 + 5_000
                    ),
                },
                content=call.model_dump_json(),
            )
        response.raise_for_status()
        result = TypeAdapter(dict[str, JsonValue]).validate_json(
            response.content
        )
        self.assertEqual(
            result["execution"],
            TypeAdapter(dict[str, JsonValue]).validate_json(
                call.route().execution.model_dump_json()
            ),
        )


if __name__ == "__main__":
    unittest.main()
