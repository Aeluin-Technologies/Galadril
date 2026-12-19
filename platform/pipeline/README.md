# Galadril Pipeline Contracts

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

Select the built-in `core.model.entity_embedding` inference step and bind it
to a published ontology in Registry. The model identifier is
`galadril_scribe.retrieval_models.ProfiledEmbeddings`.
Vision delegates inference to the [Scribe workload](../../machine-learning/scribe/README.md#shared-entity-embedding-profile).
The identifier selects a fixed route. It does not authorize an arbitrary
model endpoint, artifact or caller-selected profile.

Set `params.embedding_space_id` to the canonical space approved for the active tenant.
Use `params.gol_transfer_symbol_key` for a symbol covered by the active
ontology binding. The worker needs an authorized source, a live GOL lease
and inline text. Configure the ESKG sink's own write targets separately.
Granting inference alone cannot authorize a sink write or a later query.
