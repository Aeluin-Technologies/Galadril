---
name: galadril-design-engineering
description: >-
  Use to design or refine Studio interactions, product UX, micro-details, motion, prototypes and productivity; follow the active charter.
metadata:
  version: "2.0.0"
---

# Design Engineering

Follow the closest `AGENTS.md` and the [contract map](../../references/GALADRIL_CONTRACTS.md). Use this as a conditional workflow, not an override of repository policy. Verify the current checkout; distinguish existing contracts from target architecture. Do not install dependencies, configure external tools, publish or send private data without authorization.

1. Identify user task, context, frequency, risk, data state and existing primitives. Measure friction (time, clicks, errors, recovery) where feasible. Use Carbon patterns; Zed/Graphite for Registry workspaces, n8n/Kestra for workflow, Palantir for semantic navigation. Do not import their visual themes.
2. Define state and interaction contract: empty/loading/partial/error/denied/disabled/success; focus, keyboard, touch and pointer alternatives; preserve selection, scroll, zoom, tabs and drafts subject to current authority. No decorative badges, cards or motion competing with work.
3. Choose workflow: design (task flow and states); refine (alignments, typography, hover/press/focus, menu origin and tooltip delay); motion (remove unnecessary transitions, use CSS/Vue before WAAPI/GSAP); prototype (compare genuinely different functioning options in existing playground); productivity (discoverable commands, batch actions, shortcuts, context restoration). Consult interaction reference for specifics.
4. For regular actions aim for zero or short productive motion; immediate feedback and interruptibility. Longer transitions only when they help explain a complex spatial change or accompany real heavy loading; never delay ready data. No false progress or masked error. Respect reduced motion, accessibility and lifecycle.
5. Build against active charter or scoped Carbon migration; use actual data contracts. Inspect real browser, keyboard, small/large screens and rapid changes. Request UI-review for independent critique. Report task improvement, decisions, comparison and untested assumptions; do not declare UX perfect without user evidence.

## Load on demand

- [CARBON.md](../../references/design/CARBON.md)
- [INTERACTIONS.md](../../references/design/INTERACTIONS.md)
- [PROTOTYPING.md](../../references/design/PROTOTYPING.md)
- [UI_REVIEW.md](../../references/design/UI_REVIEW.md)
