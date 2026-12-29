# Private PostgreSQL publication adapter

This library implements the bounded durable boundary in the
[ESKG plan](../../../docs/src/architecture/eskg-research/plan.md).
It does not run migrations at startup, start a service, alter a consumer
or publish to an external system. It cannot confer authorization.

## Trust boundary

The [application port](src/application.rs) accepts a trusted host authority
and a private publication store. Call `transact` with a canonical command
and one action. It checks bounds before admission and creates the only
ticket the store accepts. The host must authenticate every scope field,
the epoch, independently anchored predecessor and input cut, business key,
definition and authority commitments and canonical bytes. Verify all
semantics, origin signatures, permissions and completeness with the owning
systems, including GOL where required. A matching SHA-256 digest alone
proves none of these. No default approving authority exists.

The permit must serialize policy changes through commit. Each checkpoint
requires both historical and current obligations, including control flow,
negative membership, losers and the effect on prior visible state. The
guard must refuse cancellation or incomplete evidence. Immediately before
commit the guard sees the exact pending state or complete receipt. A host
without an authoritative revocation fence must restrict use to private
evaluation. Never send a receipt, private frontier or outbox intent as a
user response. Reauthorize through actual delivery under a fresh permit.

[Framing](src/binding.rs) uses length-prefixed UTF-8 keys and big-endian
integers with a versioned domain separator. Scope includes tenant,
visibility domain, actor, workload, grant, owner, installation, workspace,
collection, purpose, destination and operation. An indexed scope digest
locates a retry. The full stored envelope must agree byte for byte,
including request ID, independent business identity, expected head and
digest, epoch, all manifest pins and payload. The business identity is
unique across grants within its tenant and publication domain. The host
must route a business operation to one stable domain. A changed grant
cannot claim the previous effect. This implementation refuses automatic
regrant recovery or replay across epochs. Reconciliation requires the
exact original identity and independent current access.

## GOL maintenance bridge

For a GOL operation use [Maintenance](src/maintenance.rs) around the trusted
owner for every action. Supply an independently rebuilt or verified state
for the exact generation. Its tenant, publication domain, next revision,
archive identity, complete cut commitment and byte-exact input manifest
must match the command. The owner additionally authenticates the preceding
anchor, all claims, original occurrences and publication scope. A structural
GOL state cannot authenticate its own provenance.

Record the admitted input first. Verify the proposed computation over that
recorded cut, binding the actual production time. Use
`Candidate::from_maintenance` with that generation and independently admitted
delivery intent. Both activation and replay require the exact certificate,
output, ordered contributor postings and intent. The adapter does not invent
a solver, serialize a second GOL schema or assign hypothetical claims to a
logical base. The integration test reconstructs the checked closure from
an independently supplied cut and the recovered GOL certificate.

## Atomicity and clocks

Use a dedicated restricted SQLx connection outside any transaction.
The [adapter](src/postgres.rs) checks the role, durable settings and
logged forced-RLS tables. It scopes tenant and domain locally and locks
one domain frontier. The host must also isolate admission queues, worker
capacity and retry budgets per authorized domain.

1. `Record` accepts only the expected predecessor at the locked epoch.
   Genesis has position zero and an all-zero anchor. Insert canonical
   input and one pending obligation together. The server assigns a signed
   UTC microsecond recording instant no earlier than the previous
   publication. A separate immutable recording commitment binds this clock
   to the command digest. Retry and activation recompute it before use.
   Every non-genesis operation loads its immediate predecessor under the
   domain lock, rechecks its envelope, indexed identity and business keys,
   clocks, proof, output, contiguous postings and outbox, then compares
   the complete receipt with the independently admitted predecessor digest.
   Only one batch can be pending per domain. Before recording, retrying
   a pending input or activating it, require READ COMMITTED and inspect
   the journal after locking the frontier. The sole allowed obligation
   is the one at the requested next position. A later journal entry
   blocks the append even if its pending marker is absent. This prevents
   publishing into a gap after incomplete restoration. Reconciliation
   remains an operator decision. An exact retry
   can recover pending state or an already published result. The host
   must retain the original command for retry.
2. `Activate` requires the exact recorded envelope, live epoch, position
   and pending obligation. [Activation](src/receipt.rs) writes output,
   proof, ordered reverse postings preserving multiplicity, delivery
   intent, activation commitment and the new head, and consumes the
   obligation in one transaction. A compare-and-swap checks predecessor
   and epoch again. Activation cannot skip work. The server orders input
   recording, trusted production, proof recording and activation in that
   order, allowing ties. A clock regression refuses the operation.
   The logical activation timestamp is sampled inside the transaction.
   Visibility begins at commit. Use the exact committed position to
   disambiguate equal timestamps. The host retains phenomenon and
   observation clocks in the authenticated input.
3. `Read` recovers an exact historical or current outcome only after
   checking the operation and current fence. Missing, damaged or
   noncontiguous postings, a changed retry, unpublished work or a
   mismatched chain anchor cause an opaque refusal. The host must
   authenticate the complete prefix independently. Local integrity
   checks cannot detect a coherent rollback of all storage and custody.
   A failed commit response is ambiguous. Re-admit and retry the exact
   command. Never repeat an external effect on that signal.

Payload, proof, output and delivery objects each have a 1 MiB cap. Limit
postings to 1,024 ordered uses. There is no implicit paging, truncation,
compaction, archival, delivery loop or dead-letter mechanism here.
PostgreSQL limits lock waits to five seconds, statements to ten seconds
and the transaction to twenty seconds on the supported image. The host
must bound connection acquisition, network waits, callbacks and shutdown.

## Current write retries

Use `PgCurrentWrite` for a fresh computation that can return a current
answer. It accepts only `Record` and `Activate` under the same authorization
contract. If the command is already active, its position must equal the
locked frontier. Require a settled journal as for a current read before
returning the exact result. The host still verifies the independently
computed cut, certificate, postings and delivery intent. Never turn a
digest obtained from a write retry into an independent read pin.

`PgJournal` preserves historical retries for explicitly authorized internal
use. Verify a pinned predecessor through historical access. Recover a
current proof using the signed current checkpoint.

## Current revision contract

For the [scientific revision contract](../../../docs/src/science/amarth/README.md#semantics-storage-and-revisions),
`ReadCurrent(h)` requires a head authenticated independently by the host.
Within the admitted tenant, domain and epoch, let F be the locked frontier,
R the receipt reconstructed by the ordinary historical read and J the
journal. Return R privately only if all historical and current obligations
hold through commit and all of the following hold together.

- `h = F = R.head` including the activation digest.
- `h.position = command.expected.position + 1 > 0`.
- There is no pending obligation anywhere in this domain and no entry in
  J above `h.position`, even if a pending row is missing.

Require READ COMMITTED. Inspect successors in a separate statement after
acquiring the frontier row lock, so a recorder that committed while the
reader waited is visible even when the frontier itself did not advance.
All writers and revokers must take that same lock. Refuse on uncertainty.
Never retry as `Read`, which remains an explicit historical operation.

On an ordinary pre-commit refusal the adapter waits for rollback before
returning. Dropping the SQLx transaction alone can keep the row lock until
the connection is polled again. If the future is cancelled, rollback fails
or a commit reply is lost, discard the uncertain connection and reconcile
under fresh admission. The application cannot infer a successful rollback
from an opaque refusal.

The `revocation_test` schedule observes a recorder holding the frontier
and a current reader waiting for it via PostgreSQL blocking PIDs. It also
checks the refusing session's locks from a third connection. The 100
histories cross ten tenants and ten domains with a synthetic authority.
The `science_test` exercises the same distinction between historical and
current reads across a real paired study and a simulated correction.

This check covers the current domain publication at private commit only.
The owner still resolves retirements, applies the valid-time interval to
that revision alone and reauthorizes delivery. A failed interval check
cannot revive an earlier revision. No cross-domain snapshot is implied.

## Installation and verification

[The operator schema](schema.sql) is a one-time transaction for an empty
namespace. Review and apply separately under an authorized migration
owner. Use a distinct non-owner application role without superuser or
RLS bypass. The service must not expose arbitrary SQL or caller-controlled
session settings. Row policies complement the authenticated host.
Revocation owners must serialize epoch changes on the same frontier
row with privileged, separately reviewed access. Pending work under an
obsolete epoch fails closed until an independently authorized recovery
is provided. An absent production integration keeps release unavailable.

The tests use only the [disposable fixture](../../../benchmarks/eskg/storage/README.md).
The custody test installs the schema with a separate disposable operator
connection and verifies the non-owner application cannot update the epoch.
It rotates that epoch after recording and checks that stale activation and
retries refuse without advancing or discarding pending work. Other fixtures
use an application-owned test schema with forced RLS. Run with
the authorized remote Linux workflow.

```sh
bazel test --config=ci --nocache_test_results --spawn_strategy=remote \
  --strategy=TestRunner=remote --noremote_local_fallback \
  //platform/eskg/postgres:{protocol_test,deaths_test,maintenance_test}
```

The protocol test exercises exact retry, old and new decisions, denial
at commit, stale fences, business-key collision after regrant, historical
access and corruption. The death test runs ten interruption points each
in ten tenants. Stop after the recording lock, input, pending row,
activation lock, result, postings, intent and staged head. For the last
two schedules allow commit and either withhold all database replies
through an isolated loopback connection or receive the acknowledgement
before killing the writer. Require three blocked contenders, two exact
recoveries, refusal of a changed completion, unchanged repeatable-read
state, complete fresh state and a final cross-case reread. Only the child
process is killed. The test doubles do not establish production custody,
permission service behavior, database crash safety, distributed revocation,
external delivery or end-to-end solver correctness.
