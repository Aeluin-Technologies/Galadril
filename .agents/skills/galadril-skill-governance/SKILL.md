---
name: galadril-skill-governance
description: >-
  Use to author, update, audit, evaluate or consolidate Galadril developer skills and approved design preferences; never silently rewrite rules.
metadata:
  version: "2.0.0"
---

# Skill Governance

Follow the closest `AGENTS.md` and the [contract map](../../references/GALADRIL_CONTRACTS.md). Use this as a conditional workflow, not an override of repository policy. Verify the current checkout; distinguish existing contracts from target architecture. Do not install dependencies, configure external tools, publish or send private data without authorization.

1. Inventory scoped `.agents/skills`, root/scoped AGENTS, references, upstream versions and activation overlap. Distinguish developer skills from product MCP capabilities. Check names, descriptions, links and normative sources; verify actual tool/CLI contracts.
2. Compare changed skills by content digest and dependency/source changes, not merely timestamps. Identify obsolete assumptions, contradictory instructions, duplicated authority, excessive context and untested tools. Prefer one lead workflow and at most one specialist when sufficient.
3. For learning taste, collect explicit user corrections with scope and rationale. Mark inferred rationale and ambiguous generalization; propose rule, home and objective test when appropriate. Do not write rules beyond approved preferences. Design preferences belong in the charter, machine-checkable invariants in gates, workflows in skills.
4. Propose keep/merge/rewrite/retire actions; preserve user changes. Record source URLs, revision, license and whether independently authored or copied. Do not install external skill hooks, scripts or self-updating mechanisms.
5. Evaluate with `.agents/evaluations/`: same task, repo, model/settings, allowed tools and budget; randomized repetitions, blinded review where possible. Measure correctness, routing, tool fidelity, token/time, regressions and false positives. Distinguish unexecuted scenarios from evidence. Re-evaluate changed skills and their consumers.
6. Deliver catalog delta, authority conflicts, evaluation plan/results and proposed changes. Require approval for normative preference changes and new external tooling.

## Load on demand

- [SKILL_EVALUATION.md](../../references/engineering/SKILL_EVALUATION.md)
- [UPSTREAM_SOURCES.md](../../references/UPSTREAM_SOURCES.md)
