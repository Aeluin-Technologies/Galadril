# Certified plugin observations

The existing authenticated GraphQL query `pluginContext` accepts a
`knowledge` request for one entity of an approved frontend installation.
Its instance must be active and pinned to the current compilation. Configure
the Gateway effect signing key and private GOL evidence volume. No browser
or plugin can select a storage path, submit rules, or supply facts in the
query.

## Write through the existing instance lifecycle

Publish an ontology with an entity and an anchored rule block. The ordinary
host mappings must admit metadata, instance reads, the entire observation
partition, the browser destination and private evidence retention.

```gol
ontology fixture.network version "1.0.0" {
    entity Graph { field observations: String; }
    rules Paths on Graph {
        domain Node = A | B | C;
        input Edge(Node, Node);
        output Reach(Node, Node);
        rule seed: Reach(?x, ?y) :- Edge(?x, ?y);
        rule step: Reach(?x, ?z) :- Reach(?x, ?y), Edge(?y, ?z);
        rule negative: !Reach(?x, ?y) :- !Edge(?x, ?y);
    }
}
```

This fragment illustrates the rule and field contracts. Supply the actual
deployment access and classification declarations and the plugin's root
selection before activating it. Reserve and commit an instance using
the installation and workspace selected by the authenticated application.
The value of the `observations` string is the UTF-8 JSON serialization of
the **complete** array of input assertions, for example

```json
[
  {"predicate":"Edge","arguments":["A","B"],"refuted":false},
  {"predicate":"Edge","arguments":["B","C"],"refuted":false}
]
```

The observation adapter accepts at most 65,536 bytes, 4,096 distinct
signed input tuples and arity 1 through 8. The active instance limits
still apply. Every argument is a named member of a declared finite domain.
The host checks the complete instance through GOL. A reference, participant,
document or documentary assertion requires additional authority beyond
this single-anchor profile and rejects the whole query. Program-specific
tuple validation occurs on query, so an otherwise valid instance containing
invalid observations cannot yield a certificate.

## Query and correct

Use a normal `pluginContext(capabilityId, version, revision, workspaceId,
request)` selection. Its outer revision identifies the current activation.
The following JSON is the request value with the reserved UUID substituted.

```json
{"operation":"knowledge","instance_id":"d0000000-0000-4000-8000-000000000001","program":"Paths","predicate":"Reach","arguments":["A","C"]}
```

The reply carries `status`, the decimal instance `revision`, an opaque
`proof` locator and the independent GOL `certificate`. Both binary
fields use unpadded base64url. The initial result is `supported`. A separate
explicit negative witness may give `refuted` or `conflicting`. Only a
complete authorized partition with neither witness can give `unknown`.
Transport, storage, type, scope and permission errors never give a status.
A logical proof establishes a result in this model only. It never grants
permission or makes empirical observations true.

- Add `proof` to repeat the identical selection on the same live revision
  after a restart. Gateway validates the signed GOLP root, all pages, the
  ledger interval and the certificate before returning the same locator.
- To correct, commit a replacement with the exact current revision. For
  example, remove the second edge. Ask the same question with the old
  locator in `previous_proof` only. Gateway authenticates the immediately
  preceding closure, asks GOL to revise it and independently verifies the
  result. Without another witness, this example returns `unknown`.
- A token binds the actor, tenant, workspace, installation, release, anchor,
  generation, block and requested tuple. Both token fields together, a
  gap, a retired head, a changed generation or a denied historical input
  reject the request. There is no implicit fallback to a fresh calculation.
  A new request omitting both fields computes solely from the current head.
  A chain holds at most 16 contiguous revisions.

## Trust and limits

PostgreSQL provides immutable, RLS-scoped revisions. The signed custody
record binds the exact dependencies, flow, certificate, prior execution
and current activation. Keep protected records, pages and signing keys
together for recovery. Retaining a proof without its authorized inputs
does not suffice. The full closure is sensitive, including alternatives,
rejections and witnesses unrelated to the selected atom.

Each admission checks all revisions and properties through one SpiceDB
snapshot and one calculation context. The release decision repeats the
checks with a fresh snapshot and reopens the current artifact. A correction
also rechecks recovery of its predecessor. After a durable publication,
Gateway repeats admission on the entire history and program to catch
revocations or replacements during the volume lock and synchronization.
A denial can leave private pages without a returned locator.
Gateway checks the active head
and installation again before responding. Storage and browser delivery
must each admit the joined label and actual purpose. These checks do not
provide one distributed transaction across IAM, Registry, PostgreSQL and
storage. Operators must provision the evidence volume for private retention
under the registry persistence policy. Eight requests may be in flight per
process. A capacity denial, cancellation or partial storage failure never
mints a usable read grant.

### Capacity of the shared evidence volume

Both ordinary GOLP and knowledge publications share the first quarter of
the 32,768-page tenant limit. Adding knowledge pages must leave at least
24,576 free slots after the batch. All existing pages count toward the
8,192-page shared threshold, including those for ordinary receipts.
Ordinary publications can fill the reserved space up to the tenant limit.
The check runs under the same directory lock on each replica. Existing
identical pages may be reused and read even at saturation. This logical
reserve does not isolate filesystem capacity, inode exhaustion or I/O
latency. Operators must provision physical quotas and retain all pages
needed for recovery.

## Independent verification of GOLE v1

An authorized verifier needs the trusted active GOLC header pin, exact
installation, canonical GOL instance and the independently admitted program.
The locator is opaque and neither supplies nor authenticates those inputs
to an external verifier. Decode the certificate as unpadded base64url and
use `galadril_ontology::certification::verify` without invoking the generator.

For this profile, `H(tag, value)` hashes the ASCII tag, a single zero byte
and the exact compact UTF-8 bytes from Rust `serde_json::to_vec(value)` with
SHA-256. Preserve declared struct field order, sorted instance maps and
the original observation string including whitespace.

1. Construct `deduction::Scope` from `H("galadril.knowledge.tenant.v1", tenant_id)`,
   `Program::digest()` and the ledger revision. Map every observation through
   `Program::atom` with its explicit polarity and call `Program::snapshot`.
2. Compute the collection as `H("galadril.knowledge.collection.v1", tuple)`.
   The ordered tuple contains the tenant ID, instance namespace actor ID,
   installation ID, canonical workspace UUID, instance ID, installation
   selection, definition pin and program name. The selection fields in order
   are `capability_id`, `version`, `revision` and `workspace_id`, retaining
   any project prefix on that last selector.
3. Build `certification::Pin` from this collection, the 32-byte archive pin
   and `H("galadril.knowledge.revision.v1", instance)` over the full typed
   record. After successful verification, query both polarities of the
   requested atom in the returned model. The same canonical bytes apply to
   the same closure after full or incremental maintenance. The historical
   obligations of those executions can still differ.
