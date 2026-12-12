# Prism qualification

Prism is a test-only package. The `galadril_plugins/prism` directory contains
its complete manifest, GOL source and proposal implementation. The sibling
`prism_host.py` is the test operator. It builds the approved catalog from the
reviewed descriptor and fingerprints the four packaged files. This digest
identifies the local test distribution. A deployed worker needs a verified
image and the publication binding issued by Registry.

Use the BuildBuddy target `//tests/e2e/fixtures/prism:prism_test` for package discovery,
typed proposal validation and invalid input rejection. The worker receives
the code, title and document identifier. Only the host chooses a write target,
expected revision, immutable definition and idempotency key.

Run `//tests/e2e:plugin_instances_test` on a BuildBuddy Docker E2E runner to
exercise the Gateway, Registry, PostgreSQL, SpiceDB and object storage with
ephemeral identities and keys. The test publishes the packaged source once,
runs the proposal worker locally, maps its result to the Vision envelope and
submits an independently specified command through the SDK. It tests a
concurrent update, duplicate business key, dangling role, two links to one
Library file, exact lookup and traversal. The vault checks exercise separate
owner disclosure and keyed pseudonymization. The test checks that an entity
can supply compiled ESKG provenance while a business relation cannot. The
fixture operator checks four distinct verified GOLC pins and an empty
publication queue for the three identities, including both revisions of the
first sample. The operator reads only receipt counts. The worker has no
access to this database connection. The scenario also checks denial
after endpoint revocation, cross-workspace and cross-tenant access, release
revocation and fresh installation isolation. It does not launch a Vision
cluster or qualify a deployed OCI worker.

## Authority fixture

An activation, metadata access and a business link grant no instance rights.
The test requires the first write to fail before the fixture operator
provisions the new identity. For each authorized candidate, the operator
creates four existing SpiceDB relations on the exact `gol_resource` object.

| Relation | Subject |
| --- | --- |
| `scope` | Authenticated tenant |
| `ontology` | Tenant-qualified published `prism.samples` |
| `source` | Raw object promoted through the authenticated upload flow |
| `owner` | Test uploader |

The object identifier is the hyphen-joined lowercase hexadecimal UTF-8
encoding of tenant, ontology, symbol and instance key. The key is
`instance:` followed by lowercase SHA-256 of a compact JSON array of owner,
activation revision, workspace UUID and instance UUID. The existing test
client applies the SpiceDB subject encoding. Only the isolated test
operator writes these tuples. No credential or grant operation reaches
the algorithm. Production deployments need an authorized provisioner for
these grants before creating an instance.

The test removes the second sample's owner grant after a successful traversal
and requires explicit GraphQL denials on both the context and the edge. The
first sample remains readable independently. It restores the exact owner
grant to exercise the other boundaries.
