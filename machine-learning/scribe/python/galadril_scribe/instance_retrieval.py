"""Ephemeral HippoRAG projection of a model-authorized GOL neighborhood."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import batched
from pathlib import Path
from tempfile import TemporaryDirectory

from galadril_pipeline.embedding_profiles import EmbeddingProfile
from galadril_plugin_sdk.instances import Instance, InstanceHit, ModelContext
from pydantic import Field

from galadril_scribe.retrieval import Fact, Passage
from galadril_scribe.retrieval_contracts import Contract, EmbeddedTexts


class ProfiledModelContext(Contract):
    """One host-approved graph and its tenant-approved encoder pair."""

    context: ModelContext = Field(repr=False)
    embedding_profile: EmbeddingProfile = Field(repr=False)


def validate_topology(context: ModelContext, root_id: str) -> None:
    """Check the host-selected root and role endpoints before any disclosure."""
    entities = {
        node.instance_id
        for node in context.instances
        if node.definition.kind == "entity"
    }
    if (
        context.instances[0].instance_id != root_id
        or root_id not in entities
        or any(node.state != "active" for node in context.instances)
    ):
        raise ValueError("Invalid graph scope")
    for item in context.instances:
        for targets in item.body.roles.values():
            if item.definition.kind != "relation" or not entities.issuperset(
                targets
            ):
                raise ValueError("Role outside the authorized graph")


def _facts(item: Instance, aliases: dict[str, str]) -> tuple[Fact, ...]:
    subject = aliases[item.instance_id]
    symbol = item.definition.symbol
    facts = [Fact(subject=subject, predicate="type", object=f"type {symbol}")]
    for role, targets in sorted(item.body.roles.items()):
        facts.extend(
            Fact(
                subject=subject,
                predicate=f"{symbol} {role}",
                object=aliases[target],
            )
            for target in targets
        )
    return tuple(facts)


@dataclass(frozen=True, slots=True, repr=False)
class InstanceView:
    """Request-local aliases keep values, identifiers and files out of the index."""

    passages: tuple[Passage, ...]
    sources: dict[str, tuple[str, int]]

    @classmethod
    def project(cls, context: ModelContext, root_id: str) -> InstanceView:
        """Reject inactive nodes and incomplete role bindings before embedding."""
        validate_topology(context, root_id)
        aliases = {
            node.instance_id: f"node {index}"
            for index, node in enumerate(context.instances)
        }
        passages: list[Passage] = []
        sources: dict[str, tuple[str, int]] = {}
        for node in context.instances:
            for facts in batched(_facts(node, aliases), 8):
                if len(passages) >= 256:
                    raise ValueError("Graph exceeds passage budget")
                key = str(len(passages))
                text = " ".join(
                    f"{fact.subject} {fact.predicate} {fact.object}."
                    for fact in facts
                )
                passages.append(Passage(id=key, text=text, facts=facts))
                sources[key] = (node.instance_id, node.revision)
        return cls(tuple(passages), sources)

    def retrieve(
        self,
        query: str,
        embedding: EmbeddedTexts,
        vectors: dict[str, tuple[float, ...]],
        space_id: str,
    ) -> tuple[InstanceHit, ...]:
        """Run the pinned upstream graph once and release its stores on all exits."""
        from galadril_scribe.official_hipporag import OfficialHippoRAG

        with (
            TemporaryDirectory(prefix="galadril-gol-") as directory,
            OfficialHippoRAG(
                Path(directory),
                self.passages,
                vectors,
                profile=space_id,
            ) as engine,
        ):
            ranking = engine.retrieve(
                query,
                embedding.vectors[0],
                recognized=tuple(
                    fact for passage in self.passages for fact in passage.facts
                ),
            )
            if (
                not engine.used_graph
                or {key for key, _ in ranking} != self.sources.keys()
            ):
                raise ValueError("Incomplete graph result")
        references = dict.fromkeys(self.sources[key] for key, _ in ranking)
        return tuple(
            InstanceHit(instance_id=identifier, revision=revision, rank=rank)
            for rank, (identifier, revision) in enumerate(references, 1)
        )
