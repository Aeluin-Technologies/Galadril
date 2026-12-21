---
name: galadril-code-review
description: >-
  Use for independent semantic review of Galadril diffs, PRs or commits, regressions, contract violations and test gaps; optional Alibaba OCR delegation.
metadata:
  version: "2.0.0"
---

# Code Review

Follow the closest `AGENTS.md` and the [contract map](../../references/GALADRIL_CONTRACTS.md). Use this as a conditional workflow, not an override of repository policy. Verify the current checkout; distinguish existing contracts from target architecture. Do not install dependencies, configure external tools, publish or send private data without authorization.

1. Establish exact review base/head or workspace scope including staged, unstaged and untracked changes. Inspect applicable rules, callers and tests; do not modify work or merge. If approved pinned OCR CLI exists, use its delegate preview/rules (see reference); otherwise use Git diff and local rules. Review exclusions and generated contracts explicitly.
2. Reconstruct intent; trace changed behavior through boundaries, errors, concurrency and tests. Search for real defects, not style preferences. Check invariants of GOL/Registry, ESKG, Gateway authorization, Vision lineage, plugin isolation, frontend Carbon and analytical access where affected.
3. For each candidate verify changed lines, reachable precondition, consequence, and contrary evidence. Distinguish introduced regression from pre-existing defect, uncertainty and intentional change. Reproduce safely when possible. Avoid unsupported findings, repeated symptoms or ungrounded severity.
4. Review assertions and negative tests; verify that a failing test would detect the claimed defect. Compare current documented quality gates; do not assume OCR or passing lint proves correctness.
5. Report confirmed findings first ordered by impact, with file/line, trigger, consequence and minimal fix/test. List unresolved risks separately, tests actually run and coverage limits. If no findings say so without claiming defect-free code. Fix only on request.

For [Intake](../../../services/intake/AGENTS.md), trace the acknowledged send through Gateway completion and manual commit. Check fencing, channel cleanup, unchecked interop, KDoc and independent tests for shared Rust defects. Reject dual publication, downgrade paths and unexplained authorization differences. Trace Vision denials to the exact authority, rule and GOL context.

For [acquisition](../../../services/intake/ACQUISITION.md), check the exact reader operation and runtime evidence behind each Studio capability. Trace stale leases and revoked owner grants through capture, promotion and permits.

## Load on demand

- [CODE_REVIEW.md](../../references/engineering/CODE_REVIEW.md)
- [VERIFICATION.md](../../references/engineering/VERIFICATION.md)
