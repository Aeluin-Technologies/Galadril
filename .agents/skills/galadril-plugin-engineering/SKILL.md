---
name: galadril-plugin-engineering
description: >-
  Use when adding or modifying Galadril plugins, capability discovery, MCP tools, plugin GOL packages, pipeline steps or frontend contributions.
metadata:
  version: "2.0.0"
---

# Plugin Engineering

Follow the closest `AGENTS.md` and the [contract map](../../references/GALADRIL_CONTRACTS.md). Use this as a conditional workflow, not an override of repository policy. Verify the current checkout; distinguish existing contracts from target architecture. Do not install dependencies, configure external tools, publish or send private data without authorization.

1. Locate plugin manifest, host-owned ports, catalog and admission contracts, registration, GOL source and actual consumers. Trace discovery separately from invocation; verify plugin ownership and version compatibility. Do not assume proposed widgets/actions exist.
2. Preserve inward dependency direction; core owns generic extension contracts, plugin owns domain knowledge and implementation. Remove only demonstrated hardcoded domain remnants with migration/tests. Do not copy plugin types into core schemas when the extension contract suffices.
3. Register plugin GOL through current Registry compilation/publication and authorized discovery; verify GraphQL and frontend consume the same canonical data without parallel ontology. Respect immutable references and deletion dependencies.
4. Validate tool schemas and capability IDs, delegated scopes, approval of side effects, timeouts, safe error/telemetry, cancellation and revocation. Treat tool output as untrusted. No unrestricted code execution or arbitrary plugin UI bypass.
5. For future frontend contributions define typed capabilities, slots/widgets/actions and presentation contracts; use `@galadril/ui` Carbon direction and avoid importing application stores into shared UI. Require explicit contract support before adding renderer.
6. Test plugin absent/present, version mismatch, denied execution, wrong tenant, registration, GOL projection, routing and UI fallback. Run real Bazel architecture and integration gates; report contracts, migration, residual core coupling and gaps.

For [Intake contributions](../../../platform/plugin_sdk/examples/acquisition/plugin.json), verify manifest and adapter digests against [Gateway policy](../../../services/gateway/src/domain/source_policy.rs). Check catalog references and the isolated [snapshot reader](../../../services/intake-kotlin/acquisition/worker/README.md). Require separate evidence for the deployed adapter. Reject executable route definitions, endpoint URIs, raw credentials and plugin-defined GOL interpretation.

## Load on demand

- [PLUGINS.md](../../references/semantics/PLUGINS.md)
- [GOL_REGISTRY.md](../../references/semantics/GOL_REGISTRY.md)
- [CARBON.md](../../references/design/CARBON.md)
