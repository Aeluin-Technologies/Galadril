"""Coreference resolver using Outlines to group duplicate text entity mentions."""

from __future__ import annotations

import json

from structlog.stdlib import get_logger

from eru.common.exceptions import ReferenceResolutionError
from eru.common.types import ExtractedCandidate, ReferenceResolution
from eru.llm.outlines_base import OutlinesGenerator

logger = get_logger(__name__)


class OutlinesReferenceResolver(OutlinesGenerator):
    """Ask a structured backend to group mentions of the same entity."""

    def resolve(
        self,
        text: str,
        candidates: list[ExtractedCandidate],
    ) -> ReferenceResolution:
        """Ask the backend for candidate clusters of coreferent mentions.

        Args:
            text: The source raw text context.
            candidates: Initial raw entity candidates tracking internal mentions.

        Returns:
            Cluster proposals whose representatives copy extracted spans and
            whose members also occur in the source. The backend still proposes
            the identity relationships within each cluster.

        Raises:
            ReasoningError: If generation fails or the payload violates the schema.
            ReferenceResolutionError: If a proposed mention lacks source support.
        """
        log = logger.bind(
            text_length=len(text),
            incoming_candidates_count=len(candidates),
        )
        log.info("coreference_resolution_started")

        serialized_mentions: list[dict[str, object]] = []
        extracted_mentions: set[str] = set()
        for candidate in candidates:
            for mention in candidate.mentions:
                if mention.matches_source(text):
                    extracted_mentions.add(mention.text)
                    serialized_mentions.append(
                        {
                            "text": mention.text,
                            "labels": candidate.labels,
                            "start_char": mention.start_char,
                            "end_char": mention.end_char,
                        }
                    )

        log.debug(
            "flattened_mentions_for_payload",
            total_mentions_count=len(serialized_mentions),
        )

        system = (
            "You are an expert coreference resolution system.\n\n"
            "Task: Group disparate mentions that refer to the same real-world entity.\n\n"
            "Rules:\n"
            "- canonical_mention: Must be selected exactly from one of the provided mentions.\n"
            "- Consistency: Match text, aliases, pronouns, and absolute char spans exactly.\n"
            "- Restrictions: Do not invent mentions or entities. Do not merge if uncertain."
        )

        mentions_json = json.dumps(
            serialized_mentions, indent=2, ensure_ascii=False
        )
        user = f"TEXT:\n{text}\n\nENTITY MENTIONS:\n{mentions_json}"

        prompt = self.system_user_prompt(system, user)

        resolution_result = self.generate(prompt, ReferenceResolution)
        if (
            resolution_result.grounded_mentions(text, extracted_mentions)
            is None
        ):
            log.warning("coreference_mention_grounding_failed")
            raise ReferenceResolutionError(
                "A coreference proposal contains an ungrounded mention"
            )

        log.info("coreference_resolution_completed")
        return resolution_result
