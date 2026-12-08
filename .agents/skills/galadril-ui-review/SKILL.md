---
name: galadril-ui-review
description: >-
  Use for independent UI critique, browser QA, accessibility, responsive behavior, adversarial fixtures, motion review and visual regressions.
metadata:
  version: "2.0.0"
---

# Ui Review

Follow the closest `AGENTS.md` and the [contract map](../../references/GALADRIL_CONTRACTS.md). Use this as a conditional workflow, not an override of repository policy. Verify the current checkout; distinguish existing contracts from target architecture. Do not install dependencies, configure external tools, publish or send private data without authorization.

1. Fix target, revision, viewport, state, locale, motion preference and fixture provenance; identify current charter or approved Carbon migration. Review before changing code. Inspect browser when available; distinguish actual screenshots from source inference.
2. Run two passes: task/design assessment (hierarchy, density, affordance, clarity, continuity, Carbon fidelity); engineering evidence (accessibility scanner, keyboard, focus, layout stability, performance, existing deterministic checks). Independent reviewers when available; otherwise disclose single-context review.
3. Stress real contracts with max-length names, Unicode, missing/empty values, huge numbers, dense graphs, slow/partial network, stale/revoked access, fast repeated actions and responsive layouts. Use synthetic fixtures, never protected tenant data. Compare normal and worst cases in same viewport; verify no content leak or stale response.
4. Audit motion: unnecessary animation, delay, focus changes, origin, interrupted reversal, layout jumps, reduced motion and resource cleanup. Use browser traces when claiming performance; CLS alone misses some interaction shifts.
5. Check native and Shadow DOM accessible names, labels, keyboard/focus, contrast, status announcements and pointer alternatives to drag. Use existing local axe or Equal Access if approved/available; scanners are not full WCAG proof. Carbon MCP code_audit only covers a subset of design conventions; do not send private code.
6. Produce findings with reproduction, screenshot/trace or path, impact, fix and test. Rank by demonstrated user impact. Report skipped checks and design judgment separately. Re-run same conditions after requested fixes; no unsolicited redesign.
7. Prefer screenshots for aesthetic review and behavioral assertions for browser gates. Keep geometry assertions for reachable content, overflow, overlap and unintended workspace movement. Verify Carbon integration through roles, labels, focus and workflow outcomes. Keep normative theme checks in the shared UI suite and resolve active tokens through the shared test helpers.

## Load on demand

- [UI_REVIEW.md](../../references/design/UI_REVIEW.md)
- [INTERACTIONS.md](../../references/design/INTERACTIONS.md)
- [CARBON_MCP.md](../../references/design/CARBON_MCP.md)
