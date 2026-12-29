# Cross-repository compatibility

The normal host inventory is empty. The deployment rules never select an
application. The versioned test inputs in
[the compatibility module](../../build/modules/compatibility.MODULE.bazel)
are development dependencies. Each download is pinned to a Git commit and
a SHA-256 digest. The repository rules only extract data. No package setup
script runs. Keep deployment decisions and tenant grants out of this module.

Registry, Gateway and Bronze test the passive archive. It contains eleven GOL
sources, an Avro contract and four JSON examples. The approval digests are
deliberately synthetic. The original security, publication, object admission
and attachment assertions apply unchanged. Run the tests through Bazel so
each Rust test receives exactly its declared inputs.

Only explicit cross-product journeys and their type checking can load
the recorded test wheels. These exercise the correspondence, document,
mail and benchmark contracts across independently built products.
`//tests/e2e:packaged_application_test` checks that the Scribe volume contains
only requested applications, even with other wheels on the test import path.
`//tests/architecture:core_inventory_test` separately requires a missing
distribution namespace. Never add the compatibility libraries to the host's
Python workspace, worker images or production dependency graph.

When updating this baseline, review the fixture generator, compare the
published schemas and approval records, verify each wheel and rerun the
contract tests and application journeys. Update the reviewed commit and
checksums together. A test input update grants no deployment authority.
