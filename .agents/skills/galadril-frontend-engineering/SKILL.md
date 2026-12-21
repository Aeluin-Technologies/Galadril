---
name: galadril-frontend-engineering
description: >-
  Use for Vue 3, Nuxt, Tailwind, TypeScript, shared UI boundaries, Web Components adapters, lifecycle and browser integration.
metadata:
  version: "2.0.0"
---

# Frontend Engineering

Follow the closest `AGENTS.md` and the [contract map](../../references/GALADRIL_CONTRACTS.md). Use this as a conditional workflow, not an override of repository policy. Verify the current checkout; distinguish existing contracts from target architecture. Do not install dependencies, configure external tools, publish or send private data without authorization.

1. Read `front/AGENTS.md`, app-scoped rules, `front/ui/README.md`, package exports, lockfile, Bazel and actual runtime strategy. Search feature components and consumers; avoid rewriting working interfaces or migrating SSR without need.
2. Keep pages/features → shared patterns → primitives → tokens. Domain data, GraphQL, auth, stores, GOL resolution and analytical state stay in application layers. Use typed props/emits/slots, validated unknown at boundaries, discriminated states; no any, unchecked assertion or suppression. Prefer named const arrows as repository requires.
3. Use the shared Nuxt module for Carbon Core styles and IBM Plex. Use the local public adapter for Carbon controls and the lazy `@galadril/ui/charts` entry for charts. verify exact imports and registered `cds-`/`c4p-` tags; Nuxt compile custom elements only for verified tags/prefixes. Translate Lit syntax into Vue props/events; test custom events, form participation and Shadow DOM. See interop reference before implementing.
4. Separate async effects from render; cancel outdated requests via abort/epochs, reset on tenant or permission changes. On deactivation pause or release work and discard protected data per owning contract; on activation re-admit and reinitialize; on unmount dispose timers, listeners, chart instances, observers and subscriptions. Handle repeated activation and hydration when applicable.
5. Reuse CSS/Tailwind semantic classes and responsive layouts; keep per-frame updates outside Vue reactive graph when possible. No blanket transition-all or speculative dependencies. Compare actual bundle/build and browser traces for hot paths.
6. Write behavior tests first. In browser specs prefer roles, accessible names, form state, keyboard behavior and relative layout constraints over fixed CSS literals. Keep meaningful visual contracts and use the shared color checks in `front/ui/src/testing.ts` with the active theme and layer. Run owning Bazel lint, Vue TSC, browser and workspace checks. Keep pnpm lock and Bazel metadata synchronized if approved dependencies change. Deliver component API, lifecycle/cleanup, tests and unresolved browser/SSR risks.

## Browser coverage

Use the canonical production browser target `//front/dashboard:ui_browser_test`
for dashboard workflows. Filter by spec or test name for iteration. Use
`GALADRIL_UI_TEST_DEV=1` for dev-server-specific diagnostics. Keep fixture
state isolated per test and reuse the staged application build. Add a separate
browser target only when it verifies a distinct runtime contract. Test pure
transformations in the owning Node suite and leave browser coverage of their
rendered or interactive integration in place.

Read [Playwright best practices](https://playwright.dev/docs/best-practices)
and [Nuxt testing environments](https://nuxt.com/docs/4.x/getting-started/testing)
when deciding which layer owns a check.

For [Studio sources](../../../front/dashboard/app/services/acquisition.ts), render only authorized choices from the typed projection. Separate availability, installation, authorization, JVM and Native support, qualification and live status. Test stale revisions, tenant changes and redacted errors. Never request operator credentials or endpoint URIs.

## Load on demand

- [CARBON_VUE_INTEROP.md](../../references/design/CARBON_VUE_INTEROP.md)
- [INTERACTIONS.md](../../references/design/INTERACTIONS.md)
- [VERIFICATION.md](../../references/engineering/VERIFICATION.md)
- [DEPENDENCIES.md](../../references/engineering/DEPENDENCIES.md)
