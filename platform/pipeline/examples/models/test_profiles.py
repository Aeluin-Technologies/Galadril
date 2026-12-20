"""Contract checks shared by the SDK example and the native runtime demonstration."""

import re
import unittest
from pathlib import Path

from galadril_pipeline.config import PipelineConfig
from galadril_pipeline.embedding_profiles import EmbeddingProfile
from profiles import (
    add_remote_reranker,
    local_profile,
    remote_profile,
    snapshots,
)
from pydantic import TypeAdapter


def pair(profile: dict[str, object]) -> EmbeddingProfile:
    entries = TypeAdapter(list[dict[str, object]]).validate_python(
        profile["bindings"]
    )
    selected = next(
        entry for entry in entries if entry["capability"] == "embedding"
    )
    return EmbeddingProfile.model_validate(selected["embedding_profile"])


class ExampleTest(unittest.TestCase):
    def test_remote_declaration_has_its_own_space(self) -> None:
        connection, cloud = remote_profile()
        other, renewed = remote_profile()
        self.assertNotEqual(connection["credential"], other["credential"])
        self.assertEqual(pair(cloud), pair(renewed))
        self.assertNotEqual(
            pair(cloud).space_id, pair(local_profile(snapshots())).space_id
        )
        self.assertIsNone(pair(cloud).index.artifact_sha256)
        self.assertEqual(pair(cloud).dimension, 1024)

    def test_remote_only_profile_retains_encoder_and_separates_credentials(
        self,
    ) -> None:
        connection, profile = remote_profile()
        original = pair(profile)
        rank = add_remote_reranker(
            profile, "https://ranking.example.org/v1", model="cross-encoder"
        )
        self.assertNotEqual(connection["credential"], rank["credential"])
        self.assertEqual(pair(profile), original)
        self.assertNotIn("qwen", str(profile).lower())
        self.assertNotIn("bge", str(profile).lower())
        self.assertIn("cross-encoder", str(profile))

    def test_pipeline_and_custom_reranker(self) -> None:
        config = PipelineConfig.model_validate_json(
            Path(__file__).with_name("pipeline.json").read_bytes()
        )
        need = config.pipeline[0].model_requirement
        assert need is not None
        (source,) = config.sources
        self.assertIsNotNone(
            re.fullmatch(
                source.match_pattern, f"tenant/raw/default/{'a' * 32}/note.txt"
            )
        )
        self.assertIsNone(
            re.fullmatch(
                source.match_pattern, "tenant/raw/default/articles/note.txt"
            )
        )
        contract = source.ingestion
        assert contract is not None
        self.assertEqual(contract.model_requirements, (need,))
        self.assertEqual(source.ingestion_block, config.pipeline[0].step)
        self.assertEqual(
            config.pipeline[0].params.model_dump()["gol_transfer_symbol_key"],
            contract.symbol_key,
        )
        self.assertEqual(need.capability, "embedding")
        connection, tenant = remote_profile(
            private_endpoint="https://models.example.org/v1"
        )
        self.assertEqual(connection["protocol"], "mistral_chat")
        entries = TypeAdapter(list[dict[str, object]]).validate_python(
            tenant["bindings"]
        )
        self.assertEqual(
            {row["capability"] for row in entries}, {"generation", "reranking"}
        )
        self.assertEqual(snapshots(tenant=True)[0].runtime, "qwen-reranker")

    def test_enrollment_rejects_untrusted_origins(self) -> None:
        from enroll import gateway

        for address in (
            "http://example.org",
            "https://user@example.org",
            "https://example.org/path",
            "https://example.org?token=hidden",
        ):
            with self.assertRaises(ValueError):
                gateway(address)
        self.assertEqual(
            gateway("https://studio.example.org"), ("studio.example.org", 443)
        )


if __name__ == "__main__":
    unittest.main()
