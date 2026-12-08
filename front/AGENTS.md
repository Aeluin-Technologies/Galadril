# Frontend rules

These rules extend the repository instructions for all files under `front/`.

* Read `front/DESIGN_SYSTEM.md` for visual or interaction changes and
  `front/ui/README.md` before changing shared UI architecture.
* The shared package is `front/ui`, named `@galadril/ui`. It owns visual
  tokens, a Tailwind preset, UI primitives and reusable presentation patterns.
  It must not depend on the dashboard or application-specific business logic.
* Use its declared public exports and Nuxt module. Keep package imports,
  the frontend pnpm lockfile and Bazel source/package targets synchronized.
* Keep one authoritative implementation per shared control. Consolidate existing
  controls incrementally; do not maintain competing local and package versions.
* Dependency direction is application pages/features -> shared patterns -> UI
  primitives -> tokens. Shared UI must not import application stores, API clients,
  authentication policy or feature components.
* Before adding a component, search existing controls and consumers. Reuse an
  existing contract, extend it when appropriate, or explain the distinct need.
* Keep shared component APIs typed and explicit. Prefer props, emits and slots
  over configuration languages, boolean-prop combinations or hidden global state.
* Keep Vue components focused on one UI responsibility with a small, typed
  interface. Extract independently testable behavior or reusable UI into
  feature components, and move genuinely shared presentation into `front/ui`.
  Use the [Elk component tree](https://github.com/elk-zone/elk/tree/main/app/components)
  as a reference for composition by feature. Avoid trivial wrappers and
  speculative abstractions.
* Use TSDoc for public TypeScript contracts and for Vue props and emits when
  their lifecycle, defaults or side effects require explanation.
* Consumer classes may control placement, width and layout. Shared components
  own typography, color, borders, radii, elevation and interaction states.
* Use semantic tokens for application chrome. Raw colors belong only to the
  authoritative token definitions; domain data visualizations may use documented
  palettes with legends and accessible alternatives.
* Treat the charter as intended design, not proof of current compliance.
  Migrate touched workflows in reviewable steps and record remaining consumers.
* Prefer named `const name = (...) => { ... }` bindings over function declarations.
  Keep ordinary class methods; retain declarations only for concrete language
  constraints such as overloads.
* For code changes, write failing behavior tests before implementation; establish
  characterization coverage before behavior-preserving extraction. Documentation
  changes require link and consistency review rather than artificial unit tests.
* Expose checks through Bazel. Validate changed shared controls across consumers
  and verify visual changes in a browser. Report failures and missing evidence.

## Skill routing

* Use `$galadril-design-system` for shared visual components and tokens, `$galadril-frontend-engineering` for Vue and Nuxt integration, and `$galadril-design-engineering` for interactions and prototypes.
* Use `$galadril-ui-review` for independent browser and accessibility review and `$galadril-data-visualization` for charts and maps.
* Follow [the active design charter](DESIGN_SYSTEM.md). The [Carbon reference](../.agents/references/design/CARBON.md) describes the implemented integration. Keep the charter and executable tokens synchronized. Use Tailwind for composition and shared semantic utilities.
