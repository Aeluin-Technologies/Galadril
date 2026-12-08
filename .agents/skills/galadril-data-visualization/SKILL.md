---
name: galadril-data-visualization
description: >-
  Use for Carbon Charts, Vega-Lite, ECharts, maps/H3, graph visualizations, uncertainty, axes, palettes, tooltips and visualization accessibility.
metadata:
  version: "2.0.0"
---

# Data Visualization

Follow the closest `AGENTS.md` and the [contract map](../../references/GALADRIL_CONTRACTS.md). Use this as a conditional workflow, not an override of repository policy. Verify the current checkout; distinguish existing contracts from target architecture. Do not install dependencies, configure external tools, publish or send private data without authorization.

1. Identify analytical question, authorized data semantics, units, grain, missingness, sample, uncertainty and comparison. Choose chart for meaning, not decoration. Follow the active charter and shared chart theme. Apply Carbon styling within a scoped migration.
2. Search Carbon Charts first with MCP schema→interfaces→full; verify actual exports, versions and public API. Try bounded-area/combo for forecasts before adding Vega-Lite. Use specialized engine only when requirement or benchmark warrants; ECharts already exists, MapLibre/H3/Vega are candidates until verified. No engine-specific options as canonical GOL definition by default.
3. Apply visualization reference: direct labels when readable, stable categorical colors, focus vs comparison palettes, zero baseline for magnitude bars, explicit scales/units/timezone, honest missing values, no misleading smoothing or dual axis by default. Display observations vs predictions, model lineage and true interval semantics; do not invent interval probabilities.
4. Encapsulate rendering, typed event adapters and resize/dispose; no private GOL/GraphQL in shared presentation. Verify chart destruction and KeepAlive; consider direct core wrapper if installed Vue adapter lacks lifecycle. Disable decorative animations for updates; use stable placeholders and genuine progressive readiness.
5. Emit typed selection intents to analytical context; do not mutate sibling widgets directly. Preserve explicit selection and accessible tabular alternatives. Sanitize tooltip HTML, labels, exports and external data loaders; no unchecked specs or network URLs.
6. Test zero/missing, extreme values, many categories, resize, locale, rapid filters, reduced motion, keyboard/alternative and authorization reset. Benchmark conversion/render separately when needed. Deliver chart rationale, engine/version, semantic contract, test evidence and limits.

## Load on demand

- [DATA_VISUALIZATION.md](../../references/analytics/DATA_VISUALIZATION.md)
- [FORECASTING.md](../../references/analytics/FORECASTING.md)
- [GEOSPATIAL.md](../../references/analytics/GEOSPATIAL.md)
- [CARBON_MCP.md](../../references/design/CARBON_MCP.md)
- [CARBON_VUE_INTEROP.md](../../references/design/CARBON_VUE_INTEROP.md)
