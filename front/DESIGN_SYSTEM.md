# Galadril visual and interaction charter

Carbon Design System is the visual foundation of `@galadril/ui`. Existing dashboard screens adopt it through shared primitives and migrate screen-specific styling incrementally.

## Product character

Use Carbon's Gray 10 canvas, alternating Gray 10 and white layers, and rectangular
controls. Studio uses Galadril amber for primary actions and accent ink on the
Carbon neutrals. Its global shell uses Gray 100. Organize depth with tonal
layers and borders, and use elevation for floating surfaces.

The marketplace and plugin extension surfaces follow the user's system color
preference. They use Gray 10 in light mode and Gray 100 in dark mode. Apply
`studio-extension-surface` to the host-owned surface and its teleported dialogs
so both modes share the same component, focus and contrast rules. Plugin
descriptors select presentation primitives through the extension contract.
Studio owns their appearance.

Prioritize understanding and task completion. Organize screens around user goals,
reveal advanced settings progressively and keep related actions near their data.
Use explicit names instead of exposing infrastructure terminology by default.

Authentication keeps one visible task per step: a compact white panel on the
neutral canvas, a clear title, the required fields and one primary action.
Keep the organization sign-in explanation and the notice that credentials and
access are managed by the user's organization; this context matters in a
multi-tenant product.
Preserve visible panel boundaries and balanced spacing; removing secondary
content must not leave an unstructured form floating in an empty page. Avoid
promotional sections, feature lists and repeated access headings.

## Semantic color tokens

The [Carbon theme](ui/src/carbon.scss) uses the official Gray 10 theme,
component button tokens, and Carbon status colors. The
[Studio aliases](ui/src/studio-theme.css) expose those roles to Vue and
Tailwind with support for opacity modifiers.

| Role | Use |
| --- | --- |
| `canvas`, `layer`, `layer-border` | Page background, contextual surfaces and their separators |
| `field`, `border-control` | Form field background and visible control boundary |
| `foreground`, `muted` | Primary and secondary text |
| `shell`, `shell-text`, `shell-hover` | High-contrast global navigation |
| `primary`, `primary-hover`, `primary-active` | Primary action states |
| `primary-subtle`, `primary-foreground`, `focus` | Selection, accent ink and visible keyboard focus |
| `on-primary`, `on-primary-active` | Text and icons on primary action surfaces |
| `info`, `success`, `warning`, `danger` | Semantic status and feedback |

Use Carbon layer classes where a surface nests inside another surface. Use the
dedicated status and chart palettes for data. Changing the accent leaves
status meanings and the default categorical chart palette intact.
Canvas charts resolve the current layer, typography and color tokens before
drawing. Pengolo uses the IBM Design Language categorical sequence from the
shared theme and retains explicit series colors supplied with a chart.
Geographic maps reserve the accent for interaction and use separate status
colors for their markers.

The [Galadril accent](ui/src/_galadril-theme.scss) extends Carbon's light and
shell themes in Studio and the playground. The playground can load the unmodified
Carbon accent for comparison. Project presets derive from the accent and the
categorical palette, and saved project colors remain part of the project data.
Apply the accent's label and icon colors to primary actions only so other
actions keep their Carbon text-on-color tokens. Test rendered contrast for
states, opacity and overlays. Use `border-control` where a boundary
identifies a control. Charts use Carbon's categorical palettes and offer a
non-color interpretation.

## Typography, spacing and material

- Use self-hosted IBM Plex Sans for UI and IBM Plex Mono for code and technical
  identifiers. Use tabular numerals for comparable numeric columns.
- Default UI text is 14/20 px. Supporting metadata is 12/16 px, body text
  is 16/24 px, and page titles are 24/32 px.
- Use Carbon’s 2x Grid with 8 px rhythm for composition. Use 4 px increments for
  local alignment and content spacing. Prefer 16 or 24 px panel padding.
- Controls, tiles, menus and dialogs are rectangular. Status badges may use pill
  geometry. Routine separation uses layers and borders.
- Control heights are 32, 40 and 48 px. Give icon-only actions accessible
  names and use a comfortable touch target where space permits.
- Prefer the official Carbon icons in shared primitives. Existing dashboard
  feature icons retain their current API and migrate by control group.
- Apply selection and focus feedback immediately. Use productive easing for
  70 ms color feedback, 110 ms lightweight overlays and 150 ms modal entrances.
  Reserve longer motion for real loading that benefits from visible progress.
  Respect reduced motion, including inside component shadow roots.
- Layer tokens: base 0, sticky 10, dropdown 20, modal-backdrop 30, modal 40,
  toast 50. Overlays inside dialogs need a dialog-aware portal/layer strategy;
  do not fix stacking problems with arbitrary z-index values.

## Component and page contracts

Navigation aligns icon and label columns to the start edge. Center short action
labels within their buttons, not whole navigation entries. Selects use a decorative
Carbon chevron with consistent end padding and vertical centering. Inputs,
selects and default buttons share a 40 px control height.

Buttons use Carbon styles with primary, secondary, ghost and danger variants.
The shared secondary and danger variants use Carbon's outlined tertiary styles.
The shared implementation owns size, loading, disabled, focus, hover and
pressed states.
Use at most one dominant primary action per task region. Destructive actions use
explicit verbs, with confirmation or undo according to their impact.

Fields have persistent labels, optional help and associated validation messages.
Placeholders never replace labels. Use consistent required/optional conventions.
Prefer inline validation without deleting or resetting valid input.

The global shell owns product and workspace navigation, search and account
actions. Start content on the Carbon grid below the shell. Page headers carry
the page title, task context and primary action. Group related measures on a
shared surface. Keep table filters and bulk actions adjacent to their data.
Use continuous workspace regions and draw boundaries where the user needs them.

Center global search in the shell on wider layouts and use an icon trigger on
narrow screens. Pengolo uses a Carbon selection surface and a bottom rule when
its drawer is open. The drawer overlays the page and preserves the workspace
geometry. Keep the keyboard focus indicator distinct from selection.
The command palette uses a native dialog, grouped options, a visible active
result, and keyboard hints. Escape restores the opener. Keep search filters
available on demand.

Studio home uses the Carbon progress indicator for first-time setup. Each
completed operation unlocks the next action. A full-width pipeline table and
documentation tiles are available during setup and after it. Use the same
authorized pipeline list for loading, empty, unavailable and populated states.

Use Carbon tags for labels and classifications. Use the icon-and-text status
pattern in tables and lists when an item reports health or lifecycle state.
Use Carbon inline notifications for information that needs attention in context.
Keep the message legible in the standard text color and distinguish severity
with the icon and treatment. Keep checkbox interaction in the native control.


The Registry catalog toolbar spans the workspace grid. It pairs a result count
with a compact search field on wider screens and stacks them on mobile.
Contextual panels appear when they contain authorized packages. The empty catalog
links to Registry documentation. Decorative illustrations use semantic layer and
accent colors and stay out of the accessibility tree.
Registry editing keeps the source, validation and revision context visible.
Pipeline editing keeps the canvas, selection and inspector usable independently.
Use a tearsheet for a substantial focused workflow when it needs more space
than an inline form or side panel. Registry source comparison uses the wide
IBM Products pattern on the shared native dialog. Its title and actions stay
visible while the source panes scroll. At narrow widths the panes stack.
Mark added and removed lines with semantic backgrounds, signs and accessible
text. Show line numbers in highlighted files and preserve the source text when
line highlighting is unavailable.
Keep navigation, data access and mutation rules in the consuming workspace.


Every remote-data view defines initial loading, background refresh, empty,
filtered-empty, error, success and permission-denied behavior where applicable.
Skeletons reserve space; refresh keeps valid content visible. Empty states explain
the next action. Errors offer a safe retry without leaking internal exceptions.
Announce important results accessibly without repeatedly interrupting users.

Tooltips point to the horizontal center of their trigger, preferably above it.
Keep the bubble inside the viewport, moving its arrow independently near edges;
flip below only when the top lacks space. Scale text and padding responsively,
retain at least 12 px text, and wrap long labels. Tooltips must not intercept
activation of their trigger or inherit spacing from the surrounding page.

Select menus use the shared white surface, rectangular geometry, subtle elevation,
the contextual selection background and a selected-item check. Preserve labels, keyboard navigation,
typeahead, disabled options and focus restoration. Escape closes only the active
menu before its containing dialog; portals inside modals remain interactive.

Dialogs own accessible naming, initial focus, focus containment, inert background,
Escape dismissal and focus restoration. Unsaved changes and mandatory enrollment
need an explicit, accessible exit policy. Use `UiCarbonModal` for compatible
transactional forms. It wraps Carbon's `cds-modal` and connects its footer
buttons to the native form. `UiDialog` covers the command palette and existing
workflows that require its native dialog contract. Use `UiTabs` for switching
views with Carbon's `cds-tabs` and ordinary links for navigation to distinct
pages. Use the IBM Products side panel through `UiInspector` for contextual
inspection. Avoid stacking dialogs when an in-place step or replacement panel
would be clearer.

## Accessibility and responsive behavior

Target WCAG 2.2 AA. Normal text needs at least 4.5:1 contrast; qualifying large
text needs 3:1. Necessary control boundaries and visual state indicators need
3:1 against adjacent colors. Check actual rendered combinations.

All actions must work with a keyboard and visible focus. Use native semantics,
accessible names and correct state attributes. Never communicate status through
color alone. Aim for 44 px touch targets; at minimum satisfy WCAG 2.2 target-size
requirements and applicable spacing rules. Verify zoom and content reflow.

At narrow widths, preserve the main task, move secondary tools into accessible
drawers and stack appropriate forms. Wide analytical tables may scroll within
a clearly identified region; the entire page must not accidentally overflow.

## Stylesheet and chart integration

The shared Nuxt module loads IBM Plex, Studio token aliases and selective Carbon
Sass. Tailwind consumes the same semantic variables and supports opacity modifiers.
Keep shared component styles with their owning primitives and load the Carbon
Charts stylesheet through the lazy chart adapter. Compare production browser
downloads when changing that boundary.

The chart adapter destroys its renderer on KeepAlive deactivation and unmount.
Activation recreates it with current data and options. Carbon Charts 1.27.27
uses a temporary HTML document and a base element to resolve relative CSS asset
URLs during PNG export. Studio blocks that base element with `base-uri 'none'`.
The production browser fixture generated a valid PNG with the current policy.
PNG fidelity for exports that depend on relative assets remains unverified.

## Evidence and change control

Maintain an internal gallery of approved components and states when implementing
the package. Include long text, keyboard focus, validation, loading and narrow
layouts. Shared style changes require review of affected consumers and gallery
states, plus stable visual regression coverage where available.

Establish production performance baselines for representative routes and datasets:
initial transferred JS/CSS, route chunk size, main-thread work, interaction latency,
request counts and retained memory across repeated navigation. Separate initial
load, route transitions and sustained use. Set CI budgets from these baselines;
do not claim improvement from smaller source files alone.

See [Carbon color and layering](https://carbondesignsystem.com/building-blocks/foundations/color/overview/), [Carbon motion](https://carbondesignsystem.com/building-blocks/foundations/motion/overview/#productive-motion), [WCAG contrast](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html),
[non-text contrast](https://www.w3.org/WAI/WCAG22/Understanding/non-text-contrast.html),
[target size](https://www.w3.org/WAI/WCAG22/Understanding/target-size-minimum.html),
[dialog behavior](https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/).
