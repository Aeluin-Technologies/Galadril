---
name: galadril-analytics
description: >-
  Use for GOL-bound analytical queries, aggregation, TCD, DataFusion/Arrow evaluation, H3, shared query execution and inference separation.
metadata:
  version: "2.0.0"
---

# Analytics

Follow the closest `AGENTS.md` and the [contract map](../../references/GALADRIL_CONTRACTS.md). Use this as a conditional workflow, not an override of repository policy. Verify the current checkout; distinguish existing contracts from target architecture. Do not install dependencies, configure external tools, publish or send private data without authorization.

1. Trace current owners and authorized projections; identify grain, dimensions, measures, units, null policy, time windows, joins and aggregation semantics. No engine/API assumed deployed. Define typed query contract and explicit version/pin/snapshot semantics.
2. Authorize source rows, properties, joins, relationships and transfers before computation; use current Gateway authority, bounded results and resource limits. GOL reference is not permission. Reject arbitrary SQL/file/network access and unsafe user specs. Coordinate with security for aggregation leakage/differencing.
3. Select existing engine or prototype DataFusion/Arrow under approved dependency scope. Verify SQL dialect and physical plan, filter pushdown, groupings, resource use and cancellation; Mosaic DuckDB-specific SQL cannot be forwarded blindly. Keep optimizer and data-source adapters behind owned ports.
4. Define correct pivot/subtotal semantics (non-additive distinct counts/ratios/quantiles cannot sum child totals); preserve exact numeric and time semantics. For spatial use explicit H3 resolution and location policy, not equality of cell area. Use Arrow IPC only when transport size/typing warrants; benchmark conversion and end-to-end authorization.
5. Canonicalize request identity by semantic query, data/generation and effective authority; coalesce only safe identical work, bound cache, expire on access change and never return stale epoch. Separate query/aggregation from Vision prediction/simulation; reuse provenance-pinned results only under live admission.
6. Test oracle queries, null/empty, totals, units, mismatched pins, revocation, sparse differencing and noisy-neighbor contention. Measure representative latency/memory/throughput and report plan, correctness, security and deployment caveats.

## Load on demand

- [QUERY_EXECUTION.md](../../references/analytics/QUERY_EXECUTION.md)
- [GEOSPATIAL.md](../../references/analytics/GEOSPATIAL.md)
- [FORECASTING.md](../../references/analytics/FORECASTING.md)
- [GOL_REGISTRY.md](../../references/semantics/GOL_REGISTRY.md)
