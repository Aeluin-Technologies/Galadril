# Galadril Pipeline Contracts

[Interchangeable model profiles](examples/models/README.md) covers logical inference slots, local Ray deployments, API credentials and reindexing.

[Automatic discovery](../vision/automatic-discovery.md) covers detector contracts, authorized evidence, investigation routing and temporal analysis with Amarth.

See [Partitioned inference](../vision/partition-inference.md) for GOL plans, the model SDK, Studio and replay.

This package contains the immutable Pydantic v2 event contracts, validated
pipeline configuration, and startup-compiled routing table shared by
FastStream gateways and Ray actors. It intentionally contains no scheduler or
in-process execution engine: Kafka/Redpanda is the durable workflow log,
FastStream owns delivery and acknowledgement, and Ray owns compute placement.

Non-scheduled steps require one upstream input by default. Explicit forwarding
unions accept independent events from multiple inputs and visit each declared
edge once, preserving its first occurrence. Multi-input joins require a stateful
stream processor that defines replay, watermarks, and late data semantics.

## Profiled entity indexing

Declare `model_requirement: {slot: entity.embedding, capability: embedding}`
on an inference step with `ontology_required: true`. Vision verifies the
Registry encoder pair, obtains a GOL transfer receipt and invokes the
authenticated Gateway port. The historical `core.model.entity_embedding`
identifier reaches this same route with an additional equality check against
its pinned `params.embedding_space_id`. Republish that legacy pin before
changing spaces. New logical steps follow the active binding on each run.

Use `params.gol_transfer_symbol_key` for a symbol covered by the active
ontology binding. The worker needs an authorized source, a live GOL lease
and inline text. Configure the ESKG sink's own write targets separately.
Granting inference alone cannot authorize a sink write or a later query.
