"""Only the current generation can request associative plugin references."""

import unittest
from collections.abc import Awaitable, Callable

import httpx
from galadril_plugin_sdk.instances import InstanceHit
from galadril_scribe.contracts import FieldConsent, GenerationRequest
from galadril_scribe.dependencies import Dependencies
from galadril_scribe.instance_retrieval import ProfiledModelContext
from galadril_scribe.media import StorageMedia
from galadril_scribe.plugin_context_tool import (
    WorkingFacts,
    plugin_toolset,
    rank_references,
    read_facts,
    read_references,
)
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
        for key in ("project_instructions", "user_instructions"):
            with self.subTest(key=key), self.assertRaises(ValidationError):
                GenerationRequest.model_validate(
                    {**values, key: "external context"}
                )
        with self.assertRaises(ValidationError):
            GenerationRequest.model_validate(
                {**values, "plugin_root": None, "plugin_facts": True}
            )

    async def test_filtered_fields_never_accept_unselected_values_or_metadata(
        self,
    ) -> None:
        request = {
            "selectedFields": ["category"],
            "expectedRevision": 3,
            "expectedDigest": "a" * 64,
            "consent": True,
        }
        consent = FieldConsent.model_validate(request)

        async def rank(
            query: str,
            root: str,
            load: Callable[[], Awaitable[ProfiledModelContext]],
        ) -> tuple[InstanceHit, ...]:
            raise AssertionError("Registration cannot trigger ranking")

        self.assertNotIn("current_facts", plugin_toolset(_ROOT, rank).tools)
        self.assertIn(
            "current_facts", plugin_toolset(_ROOT, rank, consent).tools
        )
        generation = {
            "id": "a" * 32,
            "capability": "b" * 64,
            "prompt": "Find facts",
            "plugin_consent": request,
        }
        with self.assertRaises(ValidationError):
            GenerationRequest.model_validate(generation)
        self.assertEqual(
            GenerationRequest.model_validate(
                {**generation, "plugin_root": _ROOT}
            ).plugin_consent,
            consent,
        )
        overrides: tuple[dict[str, object], ...] = (
            {"consent": False},
            {"selectedFields": []},
            {"selectedFields": ["category", "category"]},
        )
        for override in overrides:
            with self.assertRaises(ValidationError):
                FieldConsent.model_validate({**request, **override})
        response: dict[str, object] = {
            "revision": 3,
            "sha256": "a" * 64,
            "fields": {"category": "approved"},
        }

        def handle(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.content, b'{"operation":"plugin_facts"}')
            return httpx.Response(200, json=response)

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
            self.assertIn("approved", await read_facts(deps, consent))
            memory, _ = await WorkingFacts.open(deps, consent)
            await memory.check(deps)
            for invalid in (
                {"fields": {"category": "value", "other": "private"}},
                {"actor_id": "private"},
                {"revision": 2},
                {"sha256": "b" * 64},
                {"fields": {"category": {"secret": "private"}}},
            ):
                snapshot = response.copy()
                response.update(invalid)
                with self.assertRaises(ValueError):
                    await memory.check(deps)
                self.assertEqual(
                    await read_facts(deps, consent), '{"status":"unavailable"}'
                )
                response.clear()
                response.update(snapshot)

            selection = FieldConsent.model_validate(
                {**request, "deduction": True}
            )
            unavailable = '{"status":"unavailable"}'
            self.assertEqual(await read_facts(deps, selection), unavailable)
            response["deduction"] = True
            for status in ("supported", "refuted", "unknown", "conflicting"):
                response["fields"] = {"category": status}
                memory, record = await WorkingFacts.open(deps, selection)
                self.assertIn(status, record)
                self.assertNotIn("sha256", record)
                self.assertEqual(await read_facts(deps, consent), unavailable)
                response["fields"] = {"category": "inferred"}
                with self.assertRaises(ValueError):
                    await memory.check(deps)
            with self.assertRaises(ValidationError):
                FieldConsent.model_validate(
                    {
                        **request,
                        "deduction": True,
                        "selectedFields": ["category", "serial"],
                    }
                )

    async def test_exact_references_preserve_pins_and_discard_scope(
        self,
    ) -> None:
        row: dict[str, object] = {
            "tenant_id": "private tenant",
            "actor_id": "private owner",
            "instance_id": _ROOT,
            "installation_id": _ROOT,
            "workspace_id": _ROOT,
            "state": "active",
            "revision": 7,
            "body": {
                "fields": {"label": "approved"},
                "documents": ["c" * 32],
                "assertions": [{"field": "label", "document": "c" * 32}],
            },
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

        def handle(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.content, b'{"operation":"plugin_context"}')
            return httpx.Response(
                200,
                json={
                    "embedding_profile": graph_profile().model_dump(
                        mode="json"
                    ),
                    "context": {"version": 1, "instances": [row]},
                },
            )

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
            result = await read_references(deps, _ROOT)
            self.assertIn('"definitions"', result)
            self.assertIn('"pin":0', result)
            for expected in ("Sample", "source_revision", "b" * 64, _ROOT):
                self.assertIn(expected, result)
            for hidden in (
                "private",
                "approved",
                "c" * 32,
                "assertions",
                "workspace_id",
                "installation_id",
                "embedding_profile",
            ):
                self.assertNotIn(hidden, result)
            for key, invalid in (
                ("state", "retired"),
                ("instance_id", "a" + _ROOT[1:]),
                ("body", {"fields": {"label": "x" * 65537}}),
                ("body", {"roles": {"outside": ["a" + _ROOT[1:]]}}),
            ):
                with self.subTest(key=key):
                    original = row[key]
                    row[key] = invalid
                    self.assertEqual(
                        await read_references(deps, _ROOT),
                        '{"status":"unavailable"}',
                    )
                    row[key] = original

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
