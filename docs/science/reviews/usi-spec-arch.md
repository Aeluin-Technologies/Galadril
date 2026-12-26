# Wave D · Architecture decisions for isolated first slices

Reviewed the in-progress GOL docs/v3.1, LI docs/v2 and Galadril docs/science/{eskg,amarth} drafts against docs/science/Contracts.md draft 2. Static scope and source snapshots are as in usi-review-arch.md. The decisions cover the listed slices only. No builds, scientific qualification, CI review, service integration, publication or migration.

## GOL · GO D1–D4

- D1 extends the 569d7b2 sparse audit. GOL-Reasoning.md:13–29,46–77 distinguishes occurrences, tuple membership, enabled origins and ranks. Test two distinct inputs of one tuple then retract one. Keep both support changes and unchanged truth. Rebuild on changed dictionaries. Check independently before accepting the successor.
- D2 can implement finite nominal checks and head-before-time selection under GOL-Type-System.md:16–41 and GOL-Temporal.md:14–41. Keep the time profile explicit. Do not mix local shifted ranks and global cold ranks (GOL-Temporal.md:91–100).
- D3 can check the authenticated union of execution and effect edges under GOL-Composition.md:43–61. Test a subscriber edge that closes a cycle only in the union. Rank alone cannot establish complete routing.
- D4 can add independent checker and refusal fixtures under GOL-Proof-System.md:43–79 and GOL-Migration.md:13–37. Static GOLD v2 mask 7 remains separate from dynamic capabilities. Preserve rust/src/authorization/compiler.rs:207–214. No sparse publication or P2 instance route until the mandatory profile, actual readers and independent verification qualify.

## LI-ESKG · GO D1–D3, amend common bindings before freezing them

- D1 can enumerate bounded coherent worlds and common births. LI-ESKG-v2-Identity.md:42–71 and LI-ESKG-v2-Inference.md:85–112,177–184 prohibit reconstructing a partition from legacy New or marginal estimates. Include Outside, Noise and a common birth.
- D2 can address issuance immediately under LI-ESKG-v2-Ledger.md:24–34,61–65. Exercise explicit reuse as well as automatic issuance after reversal and reopen. Keep ambiguous delivery unresolved. An L/2 frame still needs frozen codec vectors before durable enablement (line 13).
- D3 can implement sealed scheduling, checked bijections and cancellation without modifying Vision (LI-ESKG-v2-Architecture.md:35–43,49–53). **Block freezing cross-owner records** until lines 3,27–28,57,59 adopt draft 2. Bind issuer injectively to installation, workspace, collection and owner, and include full tenant, ontology ID/version, kind/key, generation, deployment, independent profile and archive pin. Same source revision under two approvals is the rejecting case. Limit alternative OR groups to logical supports. A dropped losing candidate remains a mandatory influence.

## ESKG · GO D1–D3

- D1 scoped model, stable occurrences, typed role ordinals, simultaneous change sets and line head before phenomenon filter match ESKG-Data-Model.md:10–27,49–56,112–115,154–159. Derive a record end without modifying its predecessor. Test a disjoint replacement and repeated role.
- D2 deterministic sparse walk over an admitted projection under ESKG-Retrieval.md:115–153. Compare against a small independent reference. The residual test returns the checked iterate. Label floating-point tolerance empirical absent a verified error bound. No cold-to-warm ranking shortcut or production index.
- D3 implement invalidation and replay against sealed deltas under ESKG-Architecture.md:89–106 and Contracts.md:98–113. Test a formerly empty selector, removed dependency and new membership. Include old reachability and selector postings at both cuts. Compare canonical results and obligations, excluding newly allocated receipts. Keep one owner of core Ref and selector types. D2/D3 may prepare fixtures in parallel while D1 stabilizes imports.

## Amarth · GO D1 now, GO D2–D5 on independent inputs with a shared dependency

- D1 owns the sole native graph vocabulary. Amarth-Graph-Model.md:16–31,49–54,80–99 requires retaining endpoint marks through permutation, an ADMG bow, declared lag and graph family. Test the two-node unrestricted PAG and reject a purported compelled orientation. Bound class enumeration before allocation.
- D2 can prepare oracle and column permutation fixtures (Amarth-Discovery.md:53–66). D3 can test competing latent explanations and measurement assumptions (Amarth-Latent-Factors.md:40–44). D4 can prepare identification and obstruction fixtures (Amarth-Identification.md:33–45,79–103). D5 can test held-out challenges, abstention and refuters (Amarth-Architecture.md:49–64). **Block dependent graph implementations until D1 exposes the typed crate** per Amarth-Architecture.md:27–35. Share an immutable local interface commit. Avoid separate graph enums in each worktree or a public release.
- **Block legacy conversion** unless explicit. Amarth-Architecture.md:20–23 appropriately forbids graph repair for verified study runs. Add the window row there as well. platform/amarth/src/amarth/observations.py:68–86,133–138 accepts an endpoint at e and creates its row. Require tagged closed selection, shared endpoint ownership and a maximum-instant test per Contracts.md:40–47 before touching that route. Legacy singleton summaries cannot carry general PAG evidence.

No component GO authorizes host integration. Preserve dependency gates and the reader-first sequence in usi-review-arch.md. Additional draft files and implementation diffs require review at their actual revisions.
