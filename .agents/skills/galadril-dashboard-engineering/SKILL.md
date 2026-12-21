---
name: galadril-dashboard-engineering
description: >-
  Use for custom dashboards, linked widgets, shared analytical context, TCD/pivot, dashboards as code and Registry-bound view definitions.
metadata:
  version: "2.0.0"
---

# Dashboard Engineering

Follow the closest `AGENTS.md` and the [contract map](../../references/GALADRIL_CONTRACTS.md). Use this as a conditional workflow, not an override of repository policy. Verify the current checkout; distinguish existing contracts from target architecture. Do not install dependencies, configure external tools, publish or send private data without authorization.

1. Determine implemented capabilities versus target proposal. Read GOL/Registry and UI contracts; do not assume dashboards already versioned or Mosaic/DataFusion integrated. Identify owner of definition, per-user preference, ephemeral selection, query result and inference result.
2. Design a declarative, typed view contract referencing authorized GOL dimensions/measures/relations, revision pins, widgets, layout and interaction rules. Persist canonical definitions in Registry only after backend support; do not canonize Carbon/Vega config, arbitrary SQL or JS callbacks. Specify migration/version/validation and permission checks.
3. Use shared analytical context: selections/predicates/collections, explicit dependencies and typed filter/scope/highlight modes. Coalesce changes, prevent feedback loops, recompute affected views only, cancel stale requests and correlate request epochs. Distinguish temporary interaction from saved revision. Mosaic is an optional coordinator prototype, not an authorization layer.
4. Separate consultation and edit mode; Carbon grid, tiles, tabs, inspectable widgets and accessible configuration. Support linked filtering and pivot totals/units, drill-through where authorized. Preserve context and local drafts; avoid arbitrary plugin visual themes.
5. Distinguish aggregation from new Vision inference. Use cached authorized results when valid; explicit on-demand execution and provenance. Never trigger model from hover or ordinary filtering without declared policy; signal stale data, do not show it after access loss.
6. Test linked map/pivot/chart selection, independent widgets, cycle prevention, missing data, cancellation, permissions, restore/validation and keyboard use. Compare fixtures vs backend evidence; report definition/state ownership, actual supported capabilities and proof.

## Load on demand

For provisioned service dashboards, follow [Intake diagnostics](../../../docs/src/operations/intake_dashboard.md) and [observability](../galadril-observability/SKILL.md). Reuse the service UID, data sources, grid and panel conventions. Translate community examples to measured OTLP names, units and labels. Test the deployed queries through Grafana with real traffic and a collection gap.

- [DASHBOARDS.md](../../references/analytics/DASHBOARDS.md)
- [QUERY_EXECUTION.md](../../references/analytics/QUERY_EXECUTION.md)
- [DATA_VISUALIZATION.md](../../references/analytics/DATA_VISUALIZATION.md)
- [GOL_REGISTRY.md](../../references/semantics/GOL_REGISTRY.md)
