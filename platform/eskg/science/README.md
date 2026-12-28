# Private admission of a finite scientific estimate

The owner authenticates the study and its scientific replay. GOL checks
three independent result contracts. ESKG accepts one complete revision or
refuses it. The adapter has no endpoint, production grant or external
delivery implementation. Enabling one requires a real owner, live rights,
a durable revocation fence and a separate release decision.

## Profile 1

* The owner authenticates the definition closure, route, storage restrictions,
  precise roster, source revision, protocol, ordered selection, execution,
  model, assumptions, evidence and interpretation. The owner resolves the
  original lineage and independently verifies any identification claim.
  Authenticate the tenant before resolving or inspecting a local roster.
* Bind each guard with `Obligation::new` and use its exact handle in the host
  manifest. `Slot::review` checks the same interned handles, at read and
  release, with the existing study receipt verifier. Each result has a
  separate seal. A seal cannot replace a query control or a root dependency.
* `Dossier::checked` expects **Mechanism**, **Identification**, **Estimate**
  in this order. The three roles must share a subject, issuer, execution key,
  partition, route, effective label, control, ordered root guards and receipt.
  The mechanism is proposed, identification is conditional and the estimate
  remains tied to that specification. The presence of three roles does not
  validate a statistical assumption or issue a logical fact.
* The tenant commitment in this profile is SHA-256 of the UTF-8 tenant
  identifier. The snapshot is the independently authenticated cut. Use a
  stable domain per issuer and investigation, the original run ID as business
  key, and `study.estimate.v1` as operation. Set the request, predecessor,
  active fence, authority and definition from the authenticated host.
  Use the exact manifest as the command payload.
* Wrap the host authority with `Verified` **for every operation**. Record the
  input, verify the completion and its production clock under host custody,
  then activate the candidate through `transact`. The guard verifies the
  recovered result at commit as well. The owner is responsible for both
  historical and current rights over the entire scope, production time,
  issued seals and storage labels. A previously held dossier cannot serve as
  a grant. A read of an old revision requires its original request and fresh
  checks. The same domain head orders storage, while scientific supersession
  and applicability require the owner's separate revision policy.

## Private bytes and limits

The three versioned frames start with a literal domain string. Each field
then has a big-endian unsigned 32-bit byte length followed by the exact bytes.

| Frame | Ordered fields |
|---|---|
| `study.input.v1` | source, plan, roster, ordered selection, SHA-256 of proof |
| `study.proof.v1` | canonical GOLT receipt, then each role name followed by its audit record |
| `study.private.v1` | SHA-256 of proof, for an internal intent only |

Each roster or selection element occupies 32 bytes. The immutable output
is the complete replay archive. Each role records its pinned contracts,
subject, payload, issuer, local ID, partition, purpose, destination, effective
label, obligation set, control, root bindings and seal. The role-specific
bindings preserve their order and original flows. Their serialization uses
the pinned GOL and JSON libraries. A format change requires a new profile.

Index every occurrence and then the sorted union of authorization pins,
including the inputs omitted from the estimate. An occurrence used as its
own obligation therefore has two postings with distinct ordinals. All
postings point to the proof digest. Enforce the private journal limits
before recording. More than 1,024 postings or any frame above 1 MiB is
refused in full. Corrections of this TSV renew all occurrence IDs because
the roster commits to the source file digest. The test re-estimates the
entire study. No partial statistical update is claimed.

## Reproduction

The BuildBuddy-only integration target
`//platform/eskg/postgres:science_test` invokes Amarth's pinned DoWhy and
SciPy providers and feeds their actual two replay records into the GOL
consumer. It exercises private publication in a disposable PostgreSQL
database, a rollback, substitution, correction, reconnection, exact replay
and both historical and current denial. The public trial and its simulated
correction have separate archive pins. The authority is a controlled test
fixture. The test does not exercise Gateway, Registry, Vision, SpiceDB,
distributed revocation or external delivery. The profile remains private.
`//platform/amarth/tests:paired_fixture_test` exercises cross-role
substitutions without a database.
