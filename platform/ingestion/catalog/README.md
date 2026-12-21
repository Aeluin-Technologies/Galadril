# Apache connector discovery

`catalog.json` is a generated adaptation of the Apache Camel and Camel
Kamelets distributions under [Apache 2.0](LICENSE-APACHE-2.0.txt). Retain
the [Camel](CAMEL-NOTICE.txt) and [Kamelets](KAMELETS-NOTICE.txt) notices
alongside the license when redistributing the embedded projection.

## Scope

The version `camel-4.18.5-kamelets-4.18.3-v1` identifies both input
releases and the projection revision. Entry versions identify their
respective upstream releases. The Gateway can embed this checked-in file
without Python, Maven downloads or live discovery at startup.

- The 393 Camel component schemes include consumer, producer and combined
  endpoints. A producer can support a read such as an HTTP GET. Discovery
  keeps the complete endpoint schema for review. A scheme alone grants no
  ability to perform a read or a write.
- The 94 [Kamelet sources](https://camel.apache.org/camel-kamelets/4.18.x/index.html)
  come from definitions explicitly labelled `source`. Templates, actions,
  sinks, icons, defaults, examples and endpoint values are omitted.
- Entries are sorted by upstream ID within each family. Parameter hints
  preserve name, type and requiredness. Kamelet `long` maps to `integer`.
  The secret flag combines explicit upstream markers, password and binary
  fields, credential descriptors and conservative name matching. Consumers
  must exclude sensitive fields from forms. Unflagged hints do not authorize
  accepting arbitrary values, URI options or route expressions.
- Only a separately approved installation can map a source to a connection
  and selection. Validate the runtime, version, tenant and authorization at
  the enforcement boundary. Catalog inclusion provides no JVM or native
  qualification. Schemes with `+` need a distinct approved deployment ID
  where the source identifier grammar excludes them.

## Reproduce

From the repository root, fetch the two upstream artifacts on the build
runner. The generator verifies each SHA-256 in [projection.py](projection.py)
before reading ZIP members. It never extracts files or executes JARs.

```sh
set -eu
d=$(mktemp -d)
base=https://repo.maven.apache.org/maven2/org/apache/camel
curl -fsSL "$base/camel-catalog/4.18.5/camel-catalog-4.18.5.jar" -o "$d/catalog.jar"
curl -fsSL "$base/kamelets/camel-kamelets/4.18.3/camel-kamelets-4.18.3.jar" -o "$d/kamelets.jar"
bazel run --config=ci //platform/ingestion/catalog:generate -- \
  "$d/catalog.jar" "$d/kamelets.jar" "$d/actual"
cmp "$d/actual" platform/ingestion/catalog/catalog.json
bazel test --config=ci --config=ci-test //platform/ingestion/catalog:catalog_test
```

For an upgrade, verify the upstream release provenance, hashes and license
terms, then review the per-entry diff. Update version pins, generated data,
the expected counts and digest in the regression test and any affected
deployment pins together. Increase the projection revision when the output
changes independently of the Apache releases.
