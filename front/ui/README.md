# @galadril/ui

Private Vue 3 component package for Galadril. It implements the
[visual charter](../DESIGN_SYSTEM.md) with semantic CSS tokens, a Tailwind 3 preset
and a Nuxt 4 module. It has no application stores, API clients or authorization
policy. Vue and Heroicons are peer dependencies; the host owns their instances.

## Nuxt integration

The frontend pnpm workspace and lockfile live in `front/`. The dashboard declares
`"@galadril/ui": "workspace:*"` and registers this module:

```ts
export default defineNuxtConfig({
  modules: ["@galadril/ui/nuxt"],
});
```

The module installs `@nuxtjs/tailwindcss`, adds the preset and token stylesheet,
registers `Ui*` components on demand, and includes the package's Vue/TypeScript
sources in Tailwind's content scan. Keep application-specific Tailwind extensions
in the application's config; do not repeat shared token values there.

## Public entry points

| Export                    | Use                                                 |
| ------------------------- | --------------------------------------------------- |
| `@galadril/ui/nuxt`       | Nuxt module                                         |
| `@galadril/ui/tailwind`   | Tailwind 3 preset                                   |
| `@galadril/ui/tokens.css` | Light-theme semantic custom properties              |
| `@galadril/ui/components` | Named Vue component exports                         |
| `@galadril/ui/types`      | Action, variant, size, tone and select-option types |

For a Vue application without Nuxt, import the token stylesheet once, add the
preset to Tailwind, include the package's resolved `src/**/*.{vue,ts}` files in
its content configuration, and import components explicitly. The preset alone
cannot make Tailwind discover component classes. It supports opacity modifiers
such as `bg-primary/10` and does not install a second preflight.

## Components

| Component          | Contract                                                                                                                                            |
| ------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| `UiButton`         | `primary`, `secondary`, `ghost`, `danger`; `sm`, `md`, `lg`; `align="start"` or `center`; leading/trailing slots                                    |
| `UiIconButton`     | Required accessible `label` and Heroicons `icon`; tooltip defaults to the label                                                                     |
| `UiTooltip`        | Element `target` and `text`; responsive text, trigger-anchored arrow, focus/hover, Escape and native popover top layer                              |
| `UiMenu`           | Accessible action menu with labeled choices, optional descriptions/icons, disabled items and keyboard navigation                                    |
| `UiSpinner`        | Decorative Heroicons loading animation with reduced-motion support                                                                                  |
| `UiDialog`         | `v-model:open`, title, description, close label, optional dismissal; default/footer slots                                                           |
| `UiField`          | Label, help, error and required indicator; slot receives `id`, `describedby`, `invalid`                                                             |
| `UiInput`          | String `v-model`, label, help/error, native input attributes                                                                                        |
| `UiSelect`         | String `v-model`, typed options with nonempty values, label/help/error, placeholder/name; styled Reka UI listbox, keyboard navigation and typeahead |
| `UiCheckbox`       | Boolean `v-model`, label, optional help and disabled state                                                                                          |
| `UiBadge`          | Text and icon for neutral/info/success/warning/danger tones                                                                                         |
| `UiAlert`          | Accessible result feedback; danger is an alert, other tones are a status                                                                            |
| `UiCard`           | Optional title/description, content, actions and footer                                                                                             |
| `UiPageHeader`     | Page title, eyebrow, description and actions                                                                                                        |
| `UiNavigationLink` | Active internal-link presentation; `section` variant provides settings navigation spacing and selection states                                      |
| `UiEmptyState`     | Empty-state title, explanation and action slot                                                                                                      |

UI primitives own color, typography, radii, elevation and interaction states.
Use consumer classes for layout. Use `align="start"` for navigation instead of
adding a contradictory `justify-start` to a centered button. Use `UiIconButton`
for a consistently sized square target and a required accessible label.
The shared buttons render native controls with the Carbon button styles. The
`secondary` and `danger` variants use Carbon's outlined tertiary treatments.

`UiRadio` binds a string model to a group name and option value. An enclosing
label or `aria-label` supplies its accessible name, as with unlabeled `UiCheckbox`.
Use these choice primitives instead of changing the type of `UiInput`.

## Async feedback

Pass the real operation through `action` for automatic pending state:

```vue
<UiButton
  :action="save"
  :pending-label="$t('actions.working')"
  @action-error="showSaveError"
>
  {{ $t('actions.save') }}
</UiButton>
```

An action receives the click event and returns void or a promise. While pending,
repeat activation is blocked, an animated Heroicons spinner appears, `aria-busy`
and `aria-disabled` are set, and a separate polite status announces `pendingLabel`.
The focused button remains focusable. The original label remains visible unless
`loadingLabel` is supplied. State resets after success or failure. Handle
`action-error` with a contextual message; raw exceptions never go into UI telemetry.

For state owned by a form or store, bind `loading` explicitly. A normal Vue `click`
listener does not automatically expose its returned promise to the button. There
are no artificial delays in production components; the playground simulates a
request solely to demonstrate visible pending and result states.

Action outcomes and duration use `@opentelemetry/api` counters/histograms with
bounded labels. The host configures its OTLP provider; the package installs no
exporter, captures no payloads and emits no per-render telemetry.

## Accessibility

Tooltips open on keyboard focus and pointer hover, remain available while hovered,
and dismiss on Escape. An open tooltip consumes Escape before a containing dialog.
They use `aria-describedby` and preserve existing descriptions. Important help
belongs in visible field text; tooltips do not replace labels or explain errors.
Use localized labels and messages from the consuming application. `tooltip=false`
explicitly disables a tooltip.

Floating UI keeps the arrow aligned with the trigger center during scrolling,
resizing and layout changes. Tooltips prefer the top edge and flip below when
there is insufficient room. Text scales from 12 to 14 px, wraps within the
viewport and leaves an 8 px margin. Position observers run only while open.

Select popups share the semantic palette, show a check beside the selected
option and support arrows, Home/End, typeahead and Escape with focus restoration.
Reka UI supplies the headless keyboard and focus behavior; the package owns the
visual styling. A portal stays inside a containing native dialog so it remains
interactive in the modal top layer. The hidden native control preserves named
form values and required/disabled semantics.

Dialogs use native `showModal()` for an inert background and modal semantics,
contain the Tab cycle and restore the opener after closing. Use native `autofocus`
on the intended initial field. `dismissible=false` requires an explicit accessible
completion/exit action from the consumer. Inputs and selects associate labels,
validation and help; status colors are paired with words and icons.

Animations respect reduced motion. Automated accessibility checks complement
keyboard and visual checks; they do not certify screen-reader compatibility.

## Development and verification

From the repository root:

```sh
pnpm --dir front install --frozen-lockfile
pnpm --dir front/ui dev
```

The standalone example runs at `http://127.0.0.1:3101`. It contains local fixture
data and a legacy-adapter route; it does not bypass dashboard authentication or
connect to production services. `playground/app/components/DataSources.vue` and
`WorkspaceView.vue` separate source filtering from workspace orchestration.

The playground uses Galadril amber by default. Open `/?theme=carbon` or
`/?theme=galadril` to compare the same controls in both accents, including
an official Carbon Web Component with styles inside its shadow root.

Install Playwright Chromium for the execution host, then pass its cache explicitly
because Bazel gives tests an isolated HOME:

```sh
pnpm --dir front/ui exec playwright install chromium
bazel test //front/ui:browser_test --test_env=PLAYWRIGHT_BROWSERS_PATH=/path/to/browser-cache
bazel test //front/ui:typecheck_test //front/ui:lint_test //front/ui:format_test
bazel test //front/ui:production_test //front/ui:staging_test //build/private:nuxt_staging_test
```

CI provisions the same browser through `//front/ui:install_browser -- --with-deps`
and passes its cache to both test and coverage jobs. No browser is downloaded by
the test itself.

The browser test reserves an available loopback port and starts its own Nuxt
fixture. `GALADRIL_UI_TEST_ORIGIN` optionally selects an already-running local
fixture for interactive development. Tests cover real browser behavior, disabled
and duplicate activation, failure recovery, legacy adapters, focus, tooltips,
validation, styled selection, modal portals, alignment, narrow layouts, reduced motion and axe
WCAG checks. The production test compiles a Nuxt consumer, checks its types and
verifies emitted semantic CSS. The OCI staging tests check materialized sibling
sources and the dashboard build directory; they do not prove a published image.

## Dashboard migration

`Utils/Button.vue` and `Utils/Modal.vue` are temporary delegating adapters. They
preserve existing caller events, attributes and slots without separate styling.
New consumers use `Ui*` directly. Existing feature-specific dialogs, menus and
page-specific styles remain incremental migration work; do not duplicate them
in this package without establishing a reusable, tested contract.

The Bazel `pkg` target exposes the workspace package. Dashboard OCI builds stage
`front/` as their source root, install the frontend workspace and build from
`dashboard/`. Keep source targets, manifests and the shared lockfile synchronized.

`UiFileDrop` wraps an existing upload destination and emits a `File[]` only after
a file drop. Its label and optional description describe the destination in the
drag overlay. Nested drag events, cancellation, disabled state and KeepAlive
cleanup are handled by the pattern; consumers own validation, permissions,
network requests and success/error feedback. It never starts an upload itself.

## Static outage page

`@galadril/ui/static/service-unavailable.html` is the English, script-free proxy
fallback. Its tokens and branding are embedded at build time so it does not need
Vue, Nuxt, fonts, or image upstreams during an outage. Regenerate its committed
Envoy and Kubernetes filters after changing the template, tokens, logo, or Lua:

```sh
node infrastructure/envoy/build-error-page.ts
```

The proxy keeps HTTP status codes and API responses unchanged. Browser HTML
navigations receive escaped diagnostics and a request reference matching
`x-request-id` and the OTLP `request.id` field. An actual trace ID is also shown
when Envoy exposes one; an absent span is never replaced by a fabricated ID.
The generated copies are checked by `//infrastructure/envoy/tests:error_page_test`.

## Carbon integration

The Nuxt module loads IBM Plex and a selective Carbon Sass entry point alongside
the semantic Tailwind preset. Studio consumes `studio-theme.css` and the Carbon theme together. The static
error page consumes its standalone `tokens.css` contract. Carbon Core supplies the Gray 10 theme and styles for `UiCard` and
`UiTable`. Pass native caption, header and body markup to `UiTable`. Add a
named scroll region around wide tables. The Vue wrappers preserve the native button, form and dialog contracts
and Reka's menu and select behavior. The select uses the official Carbon
chevron. `UiInspector` adapts the IBM Products Web Components side panel
and loads its registration on mount.

Use the `studio-extension-surface` class for marketplace and extension roots.
The scope resolves the semantic tokens against Carbon Gray 100 when the browser
prefers a dark color scheme. Select and menu popovers inherit the nearest
surface or dialog. Apply the class to teleported `UiDialog` and `UiCarbonModal`
components rendered for the same surface.

The shared adapters load Core web components selectively. `UiCarbonModal`
uses `cds-modal` and sends its confirmation through native form validation.
Mark the first editable control with `data-modal-primary-focus`.
`UiTabs` synchronizes `cds-tabs-selected` with its Vue model, and
`UiSearch` uses `cds-search-input`. Tiles, tags and inline notifications
use their respective Carbon custom elements. Native table markup, command
palette behavior and existing compound controls keep their shared contracts.

| Package | Version | License and integration |
| --- | --- | --- |
| `@carbon/styles` | 1.121.0 | Apache-2.0. Selective theme, tile and table Sass. |
| `@carbon/web-components` | 2.66.0 | Apache-2.0. Matches the IBM Products Web Components dependency. |
| `@carbon/ibm-products-web-components` | 0.53.0 | Apache-2.0. Imports only the side panel entry point. |
| `@carbon/icons` | 11.93.0 | Apache-2.0. Imports individual Carbon icons for shared controls and Studio workflows. |
| `@ibm/plex-sans`, `@ibm/plex-mono` | 2.0.0, 2.5.0 | OFL-1.1. Self-hosted CSS and fonts. |
| `@carbon/charts` | 1.27.27 | Apache-2.0. Optional chart entry point. |

The Carbon and Plex distributions declare an IBM telemetry postinstall hook.
The workspace build allowlist and Bazel exclusions keep those hooks disabled.
The pinned packages ship their distributable CSS, JavaScript and font assets. The
workspace declares the published SidePanel’s icon and motion imports and the
Resizer’s `tslib` import so Bazel can resolve them without relying on hoisting.

`@galadril/ui/charts` exposes `UiCarbonChart` for line, grouped bar, pie and
donut charts. `UiLineChart` preserves the dashboard builder's line chart API.
The dashboard loads chart modules and their stylesheet when a widget or
Pengolo response displays a chart. The adapter destroys the renderer on
KeepAlive deactivation and recreates it with the current props on activation.
Pass new arrays and options objects when updating. Keep an accessible data
alternative and handle `render-error` in the view that owns the data.

Pengolo uses Carbon's PNG export and keeps the existing Excel and table actions.
ECharts remains available for saved chart specifications with repeated labels
or circular data outside Carbon's single-distribution model, and for maps with
route and point overlays.

Measure the CSS downloaded by the production dashboard's browser scenarios with
the following command. The report lists each downloaded asset, its raw byte
count and its gzip estimate, and identifies stylesheets attached to the document.

```sh
bazel test //front/dashboard:ui_browser_test \
  --test_env=GALADRIL_UI_CSS_REPORT=1 \
  --test_env=PLAYWRIGHT_BROWSERS_PATH=/path/to/browser-cache \
  --test_arg=--grep '--test_arg=Measure the production CSS loaded by Studio pages'
```
