# Semantic review and optional OCR
Review only requested range. Determine merge base and worktree/staged/untracked scope. Do not equate branch range with dirty worktree. If installed and approved, inspect `ocr --version` and `ocr delegate --help`; Alibaba delegation at reviewed revision documents `ocr delegate preview --format json`, `ocr delegate preview --from main --to feature`, and `ocr delegate preview --commit <hash>`. Use the matching delegate rule subcommand only after inspecting its exact help. Do not use native review with separate provider or install CLI automatically. Review `.opencodereview/rule.json` schema from pinned upstream before adding it. If unavailable, use git and the checks below; report exclusions and fallback.

| Domain | Review checks |
|---|---|
| Rust/Python | Inward imports, fallible APIs, ownership, unchecked narrowing, async blocking, bounded concurrency |
| GOL/Registry | No parallel ontology, exact pins, CAS, compiler/authority separation, active manifest |
| Security | Admission, revocation, RLS, cross-tenant scope, no metadata leaks |
| Vision | Replay, signed handoffs, real effect boundary, cancellation and provenance |
| Plugins | Host ports, discovery vs execution, no core domain residues |
| UI | Shared primitives, scoped Carbon migration, real events, cleanup, no stale protected state |
| Analytics | Authorization before aggregation, correct grain/units/totals, stale epochs |
| Tests | Independent oracle, meaningful negative checks, no suppression or weakened fixtures |

Finding format: severity justified by impact; path:line; introduced condition; reproduction or causal trace; impact; minimum repair and regression test. Avoid speculative findings, duplicates, generic design style complaints and unsupported certainty. Preserve review independence; remediation is a separate requested step.
