"""Only the current generation can request associative plugin references."""

import unittest
from collections.abc import Awaitable, Callable

import httpx
from galadril_plugin_sdk.instances import InstanceHit
from galadril_scribe.contracts import GenerationRequest
from galadril_scribe.dependencies import Dependencies
from galadril_scribe.instance_retrieval import ProfiledModelContext
from galadril_scribe.media import StorageMedia
from galadril_scribe.plugin_context_tool import rank_references
from graph_fixture import graph_profile
from pydantic import ValidationError

_ROOT = "fd824a34-6879-4cca-9af0-290d97f4d707"


class PluginToolTest(unittest.IsolatedAsyncioTestCase):
    def test_selection_is_host_only_and_non_replayable(self) -> None:
        values = {
            "id": "a" * 32,
            "capability": "b" * 64,
            "prompt": "Find references",
            "plugin_root": _ROOT,
        }
        request = GenerationRequest.model_validate(values)
        self.assertNotIn(_ROOT, repr(request))
        for field in ("web_search", "library_enabled", "conversation_memory"):
            with self.subTest(field=field), self.assertRaises(ValidationError):
                GenerationRequest.model_validate({**values, field: True})
        with self.assertRaises(ValidationError):
            GenerationRequest.model_validate({**values, "resume_state": "old"})

    async def test_no_model_arguments_can_change_the_binding(self) -> None:
        calls = 0

        def handle(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            self.assertEqual(request.content, b'{"operation":"plugin_context"}')
            self.assertEqual(request.headers["authorization"], "Bearer grant")
            if calls > 2:
                return httpx.Response(403, text="private diagnostic")
            return httpx.Response(
                200,
                json={
                    "embedding_profile": graph_profile().model_dump(
                        mode="json"
                    ),
                    "context": {
                        "version": 1,
                        "instances": [
                            {
                                "tenant_id": "private tenant",
                                "actor_id": "private owner",
                                "instance_id": _ROOT,
                                "installation_id": _ROOT,
                                "workspace_id": _ROOT,
                                "state": "active",
                                "revision": 1,
                                "body": {"fields": {"label": "private data"}},
                                "definition": {
                                    "symbol": "Sample",
                                    "kind": "entity",
                                    "ontology_id": "demo.sample",
                                    "source_revision": "source",
                                    "generation": "a" * 32,
                                    "sha256": "b" * 64,
                                    "module_version": "1.0.0",
                                },
                            }
                        ],
                    },
                },
            )

        async def rank(
            query: str,
            root: str,
            load: Callable[[], Awaitable[ProfiledModelContext]],
        ) -> tuple[InstanceHit, ...]:
            self.assertEqual(root, _ROOT)
            self.assertEqual(query, "sample")
            self.assertEqual(await load(), await load())
            return (InstanceHit(instance_id=root, revision=1, rank=1),)

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handle)
        ) as client:
            deps = Dependencies(
                client,
                "http://gateway/tools",
                "grant",
                None,
                StorageMedia(client),
            )
            result = await rank_references(deps, "sample", _ROOT, rank)
            self.assertIn("gol_association", result)
            self.assertNotIn("private", result)
            denied = await rank_references(deps, "sample", _ROOT, rank)
            self.assertNotIn(_ROOT, denied)
            self.assertNotIn("private", denied)
            self.assertEqual(calls, 3)


if __name__ == "__main__":
    unittest.main()
