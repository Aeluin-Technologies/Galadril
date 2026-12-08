# Carbon in Galadril Studio

The active charter is [DESIGN_SYSTEM.md](../../../front/DESIGN_SYSTEM.md). Studio uses the Gray 10 canvas and a Gray 100 shell. The canonical Galadril accent extends Carbon in [the theme definition](../../../front/ui/src/_galadril-theme.scss). The [package integration notes](../../../front/ui/README.md#carbon-integration) record pinned versions, licensing and installation behavior.

## Foundations
- Carbon Core and Carbon for IBM Products are primary visual/pattern authorities. Reuse official packages when compatible; preserve `@galadril/ui` public ownership. Carbon Web Components first for suitable primitives; official Sass styles plus Vue/Reka where necessary. Verify package coverage and public extension points; no React migration or generic SaaS overrides.
- IBM Plex Sans for interface, IBM Plex Mono for GOL/logs/technical identifiers; self-host licensed font assets with required notices. Productive typography: 12/16 metadata, 14/20 UI, 16/24 reading, 18/24 section, 24/32 page. Use tabular numerals where supported; verify real font rendering.
- Carbon 2x Grid and spacing scale (2,4,8,12,16,24,32,40,48,64,80,96,160 px). Align dashboard widgets; condensed gutters for related data. Rectangular tiles, fields, buttons, panels; shadows only for real elevation. Keep one primary action per task region. No decorative cards, pill proliferation or arbitrary radii.
- Use the semantic action, focus, selection, status and chart tokens. Keep paired foreground and background colors in sync and verify their rendered contrast.
- Use Carbon context-aware layer, field, border, interactive, focus and text tokens; test nesting and portal inheritance. Tailwind consumes the same canonical tokens. Reconcile resets and opacity utilities; do not duplicate hex in application components. Carbon icons preferred after coverage and license check; preserve a single action icon family, add only domain-specific pictograms when needed.

## Product surfaces
Carbon tiles, tables, forms, shell, side panels, tearsheets and chart patterns. Use Zed for editor navigation, Graphite for review and changes, n8n/Kestra for workflow inspection, Palantir for semantic relations, without importing their aesthetics. A panel must support the task: nonmodal inspector for concurrent exploration, modal when necessary, tearsheet for complex creation. Verify actual SidePanel resize/slide-in compatibility and focus contract. Avoid adding overlay for ordinary inspection.

## Migration acceptance
Prototype form/table/menu/dialogue/inspector/chart/dashboard in existing playground; compare theme, layers, density, focus, keyboard, accessibility, browser lifecycle, bundle and build. Approve token/charter changes before rollout; update charter, executable theme, preset, adapters, docs and affected tests as one coherent scoped change. No second design source of truth. External aesthetic skills may critique but may not override Carbon. Public marketing sites may use more expressive direction only in their own scoped work; no automatic application to Studio.
