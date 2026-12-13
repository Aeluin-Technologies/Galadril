# GOL canonical model

`galadril-ontology` is the Cargo library for the Galadril Ontology Language
(GOL). It lives in `platform/ontology/rust` alongside the Python ontology
client and builds under `//platform/ontology/rust:ontology`. The public Rust API is
re-exported from `galadril_ontology`. It uses portable metadata and the
workspace's existing `semver` and `tracing` dependencies.

## API and dependency direction

| Internal modules | Public model |
| --- | --- |
| `identity`, `named`, `ontology` | `Ontology`, `ModuleVersion`, `OntologyId`, `OntologyVersion`, `Name`, `QualifiedName`, `SymbolKey`, `SymbolRef`, `SymbolId`, `SymbolKind`, `Named<T>`, `Import`, `ImportSelection` |
| `declaration`, `value_type` | `Declaration`, `Entity`, `Relation`, `Role`, `Field`, `FieldKind`, `Attribute`, `Cardinality`, `Primitive`, `TypeRef`, `TypeAlias`, `StructType`, `EnumType` |
| `external_type` | `ExternalTypeId`, `ExternalTypeRegistry`, `ExternalTypeDescriptor`, `ExternalSchema`, `TypeCapability`, `AdapterContract` |
| `expression` | `Reference`, `FieldRef`, `Expression`, `TypedExpression`, `Predicate`, `Invariant`, `Derivation`, `View`, `Action`, `Effect`, `Idempotence` |
| `security` | `SecurityContract`, `AccessBinding`, `RelationshipPermission`, `ContextPolicy`, `IfcLabel`, `Classification`, `FlowContract`, `TransferConstraint` |
| `instance` | `DefinitionPin`, `Instance`, `InstanceBody`, `Assertion`, `InstanceReference`, `Validated`, `transition`, `validate`, `validate_with_definitions` |
| `error` | `ModelError` |

Compiler, security validation, artifact format and storage components will
consume the canonical model. The model's references point to declarations or
external contracts by logical identity. The default Cargo feature
`parser` enables the separate [source grammar](gol_grammar.md).
Consumers of the canonical model can disable default features.

## Identity and composition

- `SymbolKey` combines the logical ontology ID and the local declaration name.
  It is stable across reorderings and versions. Renaming or moving a declaration
  changes the key. The compiler will decide how to diagnose replacement by an
  incompatible declaration under the same key.
- `SymbolRef` pairs that key with an exact semantic version. The version pin
  includes prerelease and build metadata. `resolve_local` checks the ontology
  and version before looking up the declaration. Consumers can inspect the
  declaration's `SymbolKind` to check suitability for the reference site.
- `SymbolId` is a dense index scoped to a future compilation table. Declarations
  use logical keys and version pins. Hashing, ID allocation, and physical
  locator formats remain open.
- Canonical names currently use case-sensitive ASCII identifier segments with
  dots for qualification. Phase 2 owns source spelling, Unicode and escape
  rules. The module has one namespace across declaration kinds. Within a
  relation, roles and fields have separate named scopes.
- An import pins one exact version per target ontology and records the selected
  names. A future linker can consolidate source imports, check the selection,
  and resolve references against a pinned module universe. The source of any
  lock and its representation remain open.

Maps and sets order independent declarations, imports, named members, and
contract sets by their keys. Two otherwise equal models compare equal across
input permutations. Stable byte encoding is a separate format decision.
`Named<T>`, import assembly and external registration reject duplicate keys
without replacing entries. Constructors check simple names, qualified names
and cardinality bounds. The model can describe forward and cyclic business
references. Validation of target kinds, field legality, and recursive value
types belongs to semantic analysis.

Registry still owns tenant context, immutable revisions, and publication.
An `OntologyVersion` is the version declared by GOL, while Registry and ESKG
pin server-owned immutable revisions in the existing tenant-scoped contract.
See [Registry publication](gol-registry.md) and the [ESKG contract](eskg.md).

## Concrete instances

The [instance module](../../../platform/ontology/rust/src/instance/mod.rs)
uses the `archive` feature for wire records and lifecycle checks. The `export`
feature enables value validation against a complete, authorized description.
Neither operation requires the parser. Updating an instance leaves the
published ontology unchanged.

A record carries its tenant, workspace, installation, actor, instance UUID,
revision, lifecycle state, definition pin and body. The host resolves the
scope and actor. The pin identifies one entity or relation by module, exact
semantic version, local name, category, source commit, generation and SHA-256
of the GOLC header. `DefinitionPin::check` checks the logical symbol and
pin syntax. The host compares all seven values with the active publication
before interpreting a body. See [instance authorization](gol-instance-authorization.md)
for admission, migration and disclosure rules.

The following illustrative replacement asserts the field `count` using one
attached document. The actual field names and types come from the release.

```json
{
  "fields": {"count": "42", "enabled": true},
  "roles": {},
  "documents": ["0123456789abcdef0123456789abcdef"],
  "assertions": [{"field": "count", "document": "0123456789abcdef0123456789abcdef"}]
}
```

| Member | Admitted representation |
| --- | --- |
| `fields` | Up to 64 declared values. Integers use canonical decimal strings at their exact Rust width. Booleans and floats use JSON booleans and numbers. A character is one Unicode scalar. Optional fields allow omission or null. Lists and owned attributes use arrays within the declared bounds. |
| `roles` | Up to 32 declared relation roles. Each maps to distinct participant UUIDs within its cardinality. A `Ref<T>` field also uses a UUID. The definition supplies the expected entity type. The combined reference limit is 128. |
| `documents` | Up to 32 distinct Library IDs of 32 lowercase hexadecimal digits. |
| `assertions` | Up to 64 distinct pairs of a supplied field and an attached document. The actor and revision identify who recorded the assertion and when in the revision history. |

Omitted collections default to empty. Compact serialized bodies have a
64 KiB limit. Instance IDs use nonzero lowercase hyphenated UUIDs.
`validate_with_definitions` resolves named enums, aliases and owned attributes
from authorized definitions. Structured and external values and unsupported
invariant operations fail closed. For an entity or relation, the host uses
`describe_instance_checked` to reject a partial field or role projection.
The [validator](../../../platform/ontology/rust/src/instance/check.rs)
checks the complete shape and the owner-pinned invariant contract. It
returns typed endpoint obligations and a SHA-256 digest of the composite
key, encoded as compact JSON with sorted member names. Floating-point,
optional and list keys are rejected.

The store checks endpoint existence, scope, type, generation and business
key uniqueness transactionally. `transition` checks the locked predecessor.
Creation starts at active revision one. Each replacement advances exactly
one revision within the same scope. Ordinary writes preserve the business
key and definition. Explicit migration requires a different generation
of the same logical symbol. Retirement preserves the final body and is
terminal. An archive or snapshot cannot authorize a transition.

The [instance tests](../../../platform/ontology/rust/tests/support/instances/mod.rs)
cover state changes, identity substitutions, exact numeric ranges, Unicode,
cardinalities, evidence links and predicate failures. The
[export tests](../../../platform/ontology/rust/tests/export.rs) exercise
incomplete field and role disclosure against compiled archives.

## External types and security

The host explicitly registers an `ExternalTypeDescriptor` keyed by an exact
`ExternalTypeId`. A descriptor can carry a schema and fingerprint, a canonical
value encoding, size and depth limits, and an adapter implementation identity
and version with a host ABI requirement. Capabilities start empty. Validation,
projection, equality, ordering, and indexing are explicit and independent
declarations. Schema metadata and codec support confer none of them.
The core stores these values and checks registry uniqueness. Adapter trust,
compatibility checking, encoding and resource limits require later host
integration. Chrono, chrono-tz and Jiff can be supplied through future adapters.

A type or field can retain a versioned `SecurityContract`. Each protected
operation binds a relationship permission and a contextual policy action.
The relationship contract pins the schema and resource bridge. The contextual
contract pins the policy bundle. An IFC label reference and sink/purpose
restrictions can be attached independently. A field's requirements and its
type's requirements are both retained. A future validator checks that all
required obligations are present, and the runtime needs to enforce them
together. An absent contract and a public IFC classification carry no grant.

IAM supplies authenticated subjects, accounts and groups. SpiceDB owns
relationship tuples and grants. Cedar evaluates predicates over resource
attributes and trusted request context. IFC governs classification and flows,
including release after a successful read. A business `Person` is a domain
type. A GOL `Ref<Person>` refers to that domain type and provides no way to
construct a principal, grant or authorization decision. The core performs no
policy linking or evaluation, label propagation, or transfer enforcement.

The library reports local construction rejections as bounded reason codes in
the host's `tracing` subscriber. Galadril binaries can export them through the
existing OTLP bridge. The library does not install a subscriber or initiate
network I/O. Logs contain no input name, schema text or policy details.

## Handoff to parsing and semantic analysis

`Expression` carries a definition identity and declared data and control
dependencies. `TypedExpression` and `Predicate` specify the expected result
type. They carry no expression body. An action describes parameters, result,
preconditions, postconditions, effects and retry guarantees. These are
declarations the host must validate. The model has no evaluator, callback,
adapter loader, or way to execute an action.

The parser produces an ordered AST with source spans. [Semantic analysis](gol_semantics.md)
collects symbols, resolves imports and checks types before lowering declarations
into this model. The checked project retains expression bodies and local
security linkage alongside the canonical modules. Source locations stay in the
diagnostics. Validation against external authorities belongs to the next phase.

For publication, the mission specifies source history in lakeFS and active
`.golc` artifacts and operational manifests in RustFS. Older compiled
generations can coexist temporarily for reader consistency during publication.
The future container will use indexed, independent FlatBuffers blocks.
Block placement, dependency indexes and range locations belong to the format
and storage components.

Run the library tests and executable Rustdoc example with
`cargo test -p galadril-ontology` or
`bazel test //platform/ontology/rust:all`.
