"""Exercise isolated communication proposals against the packaged contracts."""

import unittest
from uuid import UUID

from galadril_plugin_runtime import PluginRegistry
from galadril_plugin_runtime.registry import PluginExecutionError
from galadril_plugin_sdk.instances import InstanceProposal
from galadril_proposal_worker import ProposalBinding, ProposalWorker
from pydantic import JsonValue, TypeAdapter

from plugins.tests.json_assertions import json_at

_JSON = TypeAdapter(JsonValue)


def _execute(
    capability: str, data: JsonValue, parameters: dict[str, JsonValue]
) -> InstanceProposal:
    binding = ProposalBinding(
        capability_id="utils.algorithm." + capability,
        capability_version="1.1.0",
        publication_sha256="b" * 64,
        artifact_sha256="c" * 64,
    )
    worker = ProposalWorker(PluginRegistry.discover(), binding, "observe")
    result = worker.execute(
        "observe",
        {
            "plugin_binding": binding.model_dump(mode="json"),
            "data": data,
            "parameters": parameters,
        },
    )
    proposal = json_at(result, "output", "proposal")
    return InstanceProposal.model_validate_json(_JSON.dump_json(proposal))


class Proposals(unittest.TestCase):
    def test_message_keeps_occurrence_distinct_from_reused_header(self) -> None:
        data: dict[str, JsonValue] = {
            "occurrence_id": "a" * 32,
            "message_id": "<shared@example.org>",
            "subject": "Récépissé",
            "source_date": "undated",
        }
        first = _execute("message_observation", data, {})
        self.assertEqual(first.symbol, "Message")
        self.assertEqual(
            first.body.fields,
            {
                "occurrence_id": data["occurrence_id"],
                "id": data["message_id"],
                "subject": data["subject"],
                "source_date": data["source_date"],
                "date": None,
            },
        )
        self.assertEqual(first, _execute("message_observation", data, {}))
        self.assertNotEqual(
            first,
            _execute(
                "message_observation", {**data, "occurrence_id": "b" * 32}, {}
            ),
        )
        for forged in (
            {"instance_id": "a" * 32},
            {"sender": "unexpected"},
            {"occurrence_id": "0" * 32},
        ):
            with self.assertRaises(PluginExecutionError):
                _execute("message_observation", {**data, **forged}, {})

    def test_attachment_identity_is_by_occurrence_and_ordinal(self) -> None:
        item: dict[str, JsonValue] = {
            "name": "same.txt",
            "mime": "text/plain",
            "sha256": "d" * 64,
        }
        data: dict[str, JsonValue] = {
            "occurrence_id": "a" * 32,
            "items": [item, item],
        }
        first = _execute("attachment_observation", data, {"index": 0})
        second = _execute("attachment_observation", data, {"index": 1})
        self.assertEqual(first.symbol, "Attachment")
        self.assertEqual(first.body.fields["message"], str(UUID(hex="a" * 32)))
        self.assertEqual(first.body.fields["sha256"], item["sha256"])
        self.assertFalse(first.body.documents)
        self.assertNotEqual(
            first.body.fields["attachment_id"],
            second.body.fields["attachment_id"],
        )
        self.assertEqual(
            first, _execute("attachment_observation", data, {"index": 0})
        )
        with self.assertRaises(PluginExecutionError):
            _execute("attachment_observation", data, {"index": 2})
        for forged in (
            {"source_key": "unexpected"},
            {"sha256": "g" * 64},
            {"mime": "../etc"},
        ):
            with self.assertRaises(PluginExecutionError):
                _execute(
                    "attachment_observation",
                    {**data, "items": [{**item, **forged}]},
                    {"index": 0},
                )


if __name__ == "__main__":
    unittest.main()
