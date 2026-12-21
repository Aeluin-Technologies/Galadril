---
name: galadril-ontology
description: >-
  Use for GOL source, compilation, Registry publication, authorized projections, ESKG references, semantic imports and pipeline bindings; not generic SQL tuning.
metadata:
  version: "2.0.0"
---

# Ontology

Follow the closest `AGENTS.md` and the [contract map](../../references/GALADRIL_CONTRACTS.md). Use this as a conditional workflow, not an override of repository policy. Verify the current checkout; distinguish existing contracts from target architecture. Do not install dependencies, configure external tools, publish or send private data without authorization.

## Current contract (verify checkout)
Read `docs/src/architecture/gol-registry.md`, `gol-dashboard.md`, `gol.md`, applicable semantics/security docs and `eskg.md`. Registry owns UTF-8 `.gol` packages in lakeFS and compilation/activation of `.golc` in RustFS. Do not introduce a second ontology format, parser or active pointer. Pipeline definitions/collaboration remain independent of the GOL source migration.

1. Resolve qualified primary module, companion modules, tenant, exact source revision and generation. Source revisions are tenant commits; unrelated pipeline writes can advance them. Save may accept invalid source; preserve draft and original CAS base on failure.
2. Inspect admitted imports incrementally, active dependency pins and approved module ownership. Validate with shared compiler; distinguish syntax/type, publication cycle, authority pending and activation failure. No caller path/URL authority. Business relation cycles are not publication dependency cycles.
3. Activation stages/verifies GOLC and updates sole RustFS manifest by CAS. Recheck live authority and dependency snapshots; failure must not activate partial content. Private lakeFS staging branches are not user collaboration; multi-package atomic publication is not implemented at baseline.
4. Preserve full `GraphGolReference` and runtime binding provenance: tenant, ontology, module version, source revision, generation, symbol key/kind. Validate exact published/deployed pins and distinguish metadata from instance permissions. ESKG structural node/edge roles differ from business types; observations, hypotheses and evidence stay distinct.
5. Authoring requires protected source admission; runtime exploration uses authorized symbol/schema projections. Never reparse protected GOL in browser or Vision; map UTF-8 diagnostic spans to complete Unicode characters/UTF-16 selections. Cancel and discard protected data after access invalidation.
6. Preserve immutable evidence; no silent upgrade to a new generation. Test invalid imports, cycles as defined, CAS races, deletion/deactivation, wrong tenant/kind, revoked authorization, Unicode spans and pinned deployment. Locate real test targets; separate fixtures from integration evidence.
7. Report contract, current vs proposed behavior, migration and permissions, rejection cases and evidence. Use registry-experience for UI or security for authority changes.

For [acquisition sources](../../../platform/registry/src/domain/acquisition.rs), distinguish Registry head, source generation, catalog version and immutable pipeline revision. Verify [Gateway destination checks](../../../services/gateway/src/application/usecases/sources.rs) against the exact published source, ontology and symbol. Never infer GOL authority from connector metadata.

## Load on demand

- [GOL_REGISTRY.md](../../references/semantics/GOL_REGISTRY.md)
- [GALADRIL_CONTRACTS.md](../../references/GALADRIL_CONTRACTS.md)
