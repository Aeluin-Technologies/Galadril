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

## Runtime inventory and qualification

The [reader matrix](readers.tsv) lists all 38 built-in operations and the
generic plugin snapshot adapter. Interpret each column independently.

| Field | Meaning |
| --- | --- |
| `catalog_id_match` | `scheme` means an identical Camel scheme exists in the pinned catalog. A dash means no exact name match. Neither identifies the transport implementation. |
| `jvm`, `native` | The packaged worker allows this reader in its local profile. See [reader boundaries](../../../services/intake/ACQUISITION.md#reader-boundaries) for the actual operation. |
| `simulator` | `both` denotes the specific loopback snapshot exercised in the two [worker fixtures](../../../services/intake/runtime/acquisition/README.md). A plugin snapshot exercises only the generic adapter. |
| `real` | No source has a recorded qualification against a real provider or device. A protocol unit test or a successful one-shot read does not change this field. |

Authorization varies by tenant, operator grant, current owner, selection
and published destination. The matrix cannot grant access. A plugin needs
an approved manifest and adapter, with its own qualification evidence.
Registry membership and discovery alone do not install it.

The [JVM](jvm.txt) and [Native](native.txt) manifests list the exact Camel
components expected to resolve from the catalog in each packaged image.
An isolated command asks the running Camel context about every scheme
without starting new source clients. The command also installs the private
acquisition templates and rejects any of the 94 catalog source templates
already registered in that model. It never loads an upstream route.
For example, the worker can read an HTTP snapshot using a Java transport
even when the Camel HTTP component is absent. Conversely, resolving the
SFTP component in an image does not admit a Native SFTP profile.

Run these focused targets together on BuildBuddy after changing a reader,
catalog, augmentation dependency or image. Keep the two manifests separate
even when their contents agree. Investigate every difference before updating
a pin. Image inspection verifies availability only. Run the signed worker
fixtures separately to renew simulator evidence.

```sh
bazel test --config=ci --config=ci-test --nocache_test_results \
  //platform/ingestion/catalog:catalog_test \
  //platform/ingestion/catalog:matrix_test \
  //services/gateway:source_policy_test \
  //services/intake:foundation_test \
  //services/intake/runtime/acquisition:simulator_test \
  //services/intake/runtime/acquisition:jvm_catalog_test \
  //services/intake/runtime/acquisition:native_catalog_test
```

### Recorded image inspection

[BuildBuddy run 65ddb06a](https://app.buildbuddy.io/invocation/65ddb06a-e339-42f2-98a9-0821bc13d43b)
passed both offline OCI inventory targets, the matrix, profile, Gateway
policy and foundation tests. Its separate Kotlin lint target failed on
test complexity in `KafkaLaneTest.kt`. This receipt covers these image
checks only.

| OCI image | Camel | Resolved schemes out of 393 | Registered upstream sources out of 94 | Accepted profiles |
| --- | --- | --- | --- | --- |
| JVM | 4.18.5 | 8 | 0 | 38 built-ins plus the plugin adapter |
| Native | 4.18.5 | 8 | 0 | 6 built-ins plus the plugin adapter |

Both resolved `direct`, `file`, `ftp`, `ftps`, `kafka`, `kamelet`,
`paho-mqtt5` and `sftp`. Both installed the private reader Kamelet and
slot route template. The Native profile gate remains narrower than the
set of transport components present in that image.

The [fixture consistency follow-up](https://app.buildbuddy.io/invocation/dcbe9340-2f4d-409e-b59f-afe601eeebe0)
passed the expanded matrix test and the simulator contract test. The latter
compares the signed schedule's seven driver and family pairs with the
simulator column. It does not rerun the worker workload.

After the package move, [both image inventories and OCI checks](https://app.buildbuddy.io/invocation/28bc4874-9034-4a19-851c-a9a58bf3aaa3)
and [Kotlin quality gates](https://app.buildbuddy.io/invocation/aeebabc3-07d4-4d23-a093-d5f1a9c2694e)
passed. The [packaged acquisition tests](https://app.buildbuddy.io/invocation/48e8ba35-145e-4c11-a261-82f10b4f43e5)
used signed local assignments and simulated observations. The real-provider
column remains empty of qualifications.
