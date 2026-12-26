# Certified knowledge in plugin applications

A proof answers a question about an authenticated model. A read decision
controls who may see its answer. An execution permit controls which code
may run. Keep all three decisions separate, including after recovery.

## From publication to a corrected conclusion

1. Package the complete GOL sources in the approved plugin. Declare a
   finite input vocabulary, output predicates and positive rules on a
   locally owned entity. Give the entity an explicit read route and
   authorize the observation field, purpose and destination. The
   [network fixture](../../../tests/e2e/fixtures/paths/galadril_plugins/paths/graph.gol)
   derives reachability through a chain and represents contrary evidence
   explicitly. The source defines the meaning of the opposing assertion.
2. Follow the [authority upgrade](gol-runtime-effects.md#registry-upgrade).
   Registry binds the immutable source and archive generation. The
   operator separately approves the plugin capability, version, artifact,
   frontend roots and installation. A tenant cannot change a rule by
   attaching it to a query.
3. Reserve the instance in its authorized installation and workspace.
   Commit a complete set of observations using the [SDK](../../../platform/plugin_sdk/README.md#certified-knowledge-on-a-plugin-instance).
   If a worker proposes them, the [Vision host](../../../platform/vision/README.md#approved-observations-and-certified-knowledge)
   compares the proposal with an independently reviewed command before
   the write. A subsequent proof failure does not roll the write back.
   Reconcile the original request ID and revision before resubmitting.
4. Query the exact program and tuple through the authenticated
   [Gateway](../../../services/gateway/KNOWLEDGE.md). The host reads
   the complete authorized partition, seals the checked certificate with
   its dependency history and rechecks access. Studio retains the locator
   only in memory. An authorized verifier needs both the GOLE certificate
   and an independently authenticated snapshot.
5. For a correction, replace the observations at the expected revision.
   Supply the immediate predecessor locator to revise the same question.
   To replay an unchanged revision, supply the current locator instead.
   Never fall back to a full query after a denied replay or correction.
   The host admits at most 16 contiguous revisions in a chain. A new
   independent calculation has its own security history and cannot be
   used to relabel an earlier execution.

| Positive evidence | Opposing evidence | Result on an authorized complete snapshot |
|---|---|---|
| Present | Absent | `supported` |
| Absent | Present | `refuted` |
| Present | Present | `conflicting` |
| Absent | Absent | `unknown` |

An inaccessible relation, incomplete history, invalid field or unavailable
authority yields no logical result. Revoking a grant never retracts a fact.
A retraction changes the next logical snapshot while preserving historical
evidence. The revision sequence of an instance is separate from application
valid time and the production time of an observation. This adapter does
not infer either timestamp from the ledger.

## Composed execution

[Registry](../../../platform/registry/KNOWLEDGE.md) links the active
action plans, checks property writers and versions, and binds executable
steps to approved publications. [Vision](../../../platform/vision/rust/GOL_PROJECTIONS.md)
validates actual inputs and proposed outputs against the committed type
profile. [Gateway](../../../services/gateway/README.md#typed-gol-worker-admission)
requires the same active publication digest for a typed lease, checkpoint or
effect. Roll out Registry, Gateway and Vision in that order. A pre-v2
Registry must leave the serving pool before typed publications are enabled.

An accepted logical recursion has no authority to schedule
another action. Mutual plugin references are safe only when the expanded
operational graph remains acyclic and every installation constraint is
satisfied. The executable profile supports single-parent algorithms.
General joins and transformation bridges require further host support.

## Reproduction and limits

Run `//tests/e2e:knowledge_lifecycle_test` in the disposable integration
stack. It exercises publication, proposal review, contradictory evidence,
a Gateway restart, recovery, loss of a grant, correction and removal of the
last supporting premise. A signed-in Chromium session recovers the
conflicting conclusion after restart and compares the certificate with
the one returned through the SDK. The proposal and host adapter run in the test
process. This scenario does not qualify a distributed Vision deployment.
The separate `//platform/registry:gol_linkage_test` uses published
artifacts and a synthetic installation catalog. It checks version negotiation,
digest agreement and discovery of unrelated pipelines across revocation.
The Vision composition test exercises the PostgreSQL ledger with simulated
admission and algorithm implementations. It distinguishes a control edge
from consuming the transformed parent value. The manual GitHub Actions
workload `knowledge` runs all three scenarios and the Python coverage gate
on Linux through BuildBuddy without reusing test results.

Retain the exact source
identity and test invocation with each qualification. Do not retain
session cookies, locators, raw evidence or keys in public diagnostics.
