# Galadril Pipeline Contracts

This package contains the immutable Pydantic v2 event contracts, validated
pipeline configuration, and startup-compiled routing table shared by
FastStream gateways and Ray actors. It intentionally contains no scheduler or
in-process execution engine: Kafka/Redpanda is the durable workflow log,
FastStream owns delivery and acknowledgement, and Ray owns compute placement.

Non-scheduled steps require one upstream input by default. Explicit forwarding
unions accept independent events from multiple inputs and visit each declared
edge once, preserving its first occurrence. Multi-input joins require a stateful
stream processor that defines replay, watermarks, and late data semantics.
