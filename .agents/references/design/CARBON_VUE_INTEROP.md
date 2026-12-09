# Vue / Nuxt / Tailwind interoperability
Baseline Vue 3/Nuxt 4/Tailwind 3; verify actual manifest and lock. Preserve dashboard rendering strategy. Core Web Components use custom tags and Shadow DOM; register only needed public modules. Configure Vue compiler custom elements in Nuxt for verified `cds-` and `c4p-` tags; verify actual packages/tag ownership. Use client-only initialization only when needed; test hydration if SSR applies.

Example of illustrative config (not compiled here):
```ts
export default defineNuxtConfig({
  vue: { compilerOptions: { isCustomElement: (tag) =>
    tag.startsWith('cds-') || tag.startsWith('c4p-') } },
})
```
Lit `?disabled=${x}` is not Vue; bind boolean according to actual attribute/property reflection. `.value=${x}` maps to Vue `:value.prop` only if public DOM property warrants it. Inspect `CustomEvent` name, detail type, bubbles/composed, cancelable and retargeting. Bridge `modelValue`/`update:modelValue` in wrapper; do not assume native `v-model`, input/change or form internals. Validate reset, submission, label/description/error linkage, focus, readonly/disabled, keyboard and validation. Use typed props/emits/slots; no arbitrary type suppression. Tailwind styles host/layout, not hidden Shadow DOM. Use documented CSS tokens/parts/slots and verify computed layer contexts through teleport/overlays. Avoid global reset collisions.

## Charts
Upstream inspected v1.27.27: Vue named exports prefixed `Ccv`; verify installed package exports. `chartFactory.ts` initializes on mount and watches data/options but did not explicitly destroy at unmount or manage KeepAlive. Core exposes `destroy()`. This is a source observation, not measured leak. Compare official adapter with narrow wrapper around core API. Use mount/create after DOM ready, bounded data/options updates, capture listener disposer, explicit `destroy()` on unmount, pause or destroy when deactivated depending contract, re-admit/recreate on activation. Ensure cleanup on partial init and errors, resize after actual container readiness. Prevent duplicate chart instances and late writes. Profile repeated mount/unmount and cached route switches; use installed public event signatures and methods, not guessed internals. Direct core use retains official renderer, not a fork.

Shared rendering receives authorized data and emits typed intents; no GraphQL/store/security inside UI library. Verify Nuxt/Vite/Bazel build, strict Vue TSC, lock, CSS size, Web Components event/form tests, Playwright and accessibility. Sources: https://vuejs.org/guide/extras/web-components.html ; https://vuejs.org/guide/built-ins/keep-alive.html ; https://charts.carbondesignsystem.com/installation ; https://github.com/carbon-design-system/carbon-charts/tree/v1.27.27/packages/vue .
