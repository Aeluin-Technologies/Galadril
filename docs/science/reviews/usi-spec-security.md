# D · Component security specification decisions

Static review of the in-progress drafts in usi-b255-{gol,li,eskg,amarth} against Galadril docs/science/Contracts.md draft 2:181–224. All four can start isolated development on synthetic admitted inputs. No blocking security contradiction found for that scope. No builds, runtime tests or implementation approval. Deployment remains unqualified.

Use one independent oracle for paired histories. At externally aligned boundaries compare permitted inputs and decisions on the requested operation only. An internal deny lookup, private epoch or cache miss cannot change the comparison premise. Assert that the hidden mutation actually happened, A remained equal and full visible T matched, including refusals, effects, work exhaustion and continuations. Compare cold, warm and restarted execution. Separately test revocation changing A, with both orders of the acceptance gate. Never infer host isolation from feeding identical prefiltered data into a pure function.

## GOL · GO

docs/v3.1/GOL-v3.1-Semantics.md:42–62,105–124 and GOL-Proof-System.md:12–22,65–68,91–114 require complete premises, independent expected scope, custody, hidden-step stuttering, matched logical charges and progress. GOL-Composition.md:27–29,72–73 forbids interpreting denial as optional absence.

* First-slice test. Insert a private shorter equality path and a private conflicting premise outside the approved projection. Require unchanged permitted forest, witness, transcript and charges. Withhold a mandatory premise inside the expected partition. Require uniform unavailability with no truth pair. Substitute a proof over a smaller partition and reject. Keep control obligations from a losing branch even when an independent shorter witness exists.
* Block promotion where the requester at GOL-Proof-System.md:12 is an unverified external caller. Expected pins and claim scope must arrive from trusted host admission independently of the proof. A successful replay supplies no release permit.

## LI-ESKG · GO

docs/v2/LI-ESKG-v2-Architecture.md:21,29–32,39–43,63–67 explicitly permits isolated single-owner fixtures. LI-ESKG-v2-Inference.md:31–42,209–228 and LI-ESKG-v2-Ledger.md:30–32,65,73 cover sealed inputs, replay and effect fencing.

* First-slice test. Reopen a tenant history under narrower authority after a broad calculation. Rebuild the authorized view before provider access. A hidden identity merge must not change priors, provider groups, random tape, labels or posterior. Reject foreign checkpoints and scope substitutions. Retry a committed operation after revocation and check that no historical payload or private existence signal escapes.
* Align draft 1 references at Architecture.md:3,59 to draft 2. At Ledger.md:30, “prior authorized outcome” requires fresh authority over every dependency on retry. Do not let a caller namespace substitute for authenticated principal/delegation binding. Keep multi-principal and shared durable paths disabled pending actual writer fencing, durability and host reconciliation.

## ESKG · GO

docs/science/eskg/ESKG-Security.md:47–79,84–113,117–141 mandates approved complete tuples, pre-admission, control joins, serialized release and isolated progress. ESKG-Retrieval.md:161–164 gives a concrete forbidden-edge counterexample.

* First-slice test. Build paired raw histories with a denied hub, repeated confidential terms, denied chronological prefix and broader cache. Compare admitted arrays, scores, PPR mass, quota outcomes and pages. Separately test inaccessible replacement of a previously visible revision. The line policy must prevent stale resurrection. A visible membership change is a different A.
* Withhold host approval. ESKG-Security.md:136–141 flags neighbor limiting before permission checks. See usi-review-security.md for separate Gateway evidence scan, custody, pagination and final release gaps. A private reconciliation scan must not consume visible quotas.

## Amarth · GO

docs/science/amarth/Amarth-Architecture.md:37–47,56–72,90–99,103–142 requires admitted studies, private worker staging, disjoint evidence accounting, transitive obligations and no automatic effects. Amarth-Discovery.md:82–98 separates protected membership from latent scientific variables.

* First-slice test. Add a protected confounder connecting visible nodes in the private graph. No projected edge, changed separator, mask, sampling normalization or new sufficiency claim may result. Alter a protected identity and compare the admitted cohort, search diagnostics, abstention and seeds. Vary downstream outcomes alone in cut mode and compare the upstream law. Reject revoked warm starts before fitting.
* Block real worker transfer until admission and release cover exact worker, artifact, destination, credentials, source dependencies and cancellation settlement. Treat Architecture.md:130–132 cache dimensions as a minimum, including full draft 2 context and model pins. Coupled modes remain disabled without qualification.
