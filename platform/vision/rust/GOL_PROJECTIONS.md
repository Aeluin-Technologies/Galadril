# Enforcing GOL projections at the Vision host

## Upgrade a composed algorithm

1. Publish and activate a [Registry composition](../../registry/KNOWLEDGE.md) with a native types block. Keep `projection_version` equal to 1 for existing physical input paths or use catalog version 2 and GOL port version `2.0.0` for direct result transfers. Registry owns the runtime representation. It verifies the complete active plan before adding `gol_projection_sha256` and setting the runtime binding version to 2. Clients cannot provide those fields as an authoring override.
2. Select the exact tenant, pipeline, revision and step in the trusted Vision host deployment. Add the field below to its `publications` entry alongside `plugin_artifact`. The schema is the complete body of the reviewed types block. The four names come from the source port, action read, action write and destination port in that order. Keep this deployment private and inside the existing 65,536-byte configuration budget.

```json
{
  "gol_projection": {
    "schema": "module fixture.linkage version \"1.0.0\"; refine Percent = i64[0..100] @label(Public) @requires(transfer);",
    "input_port": "Percent",
    "read": "Percent",
    "write": "Percent",
    "output_port": "Percent"
  }
}
```

3. Reissue the independent execution permit for the SHA-256 of the exact Registry runtime definition and approved artifact under the correct tenant. Provision this permit on the host. A change to the typed projection changes the publication digest. A permit for an earlier publication cannot authorize dispatch. Migrate hosts before activating the new definition. Old Python runtime loaders only supporting version 1 must reject typed publications.

## Direct result transfers

For a consumer of `algorithm_results.first`, add `"parent_output": "first"` to its private `gol_projection` object. Omit the field for external inputs. Null, an empty key or any subpath is invalid. The host checks both version 2 runtime bindings, the exact output name of the single published producer, the transfer symbol and the consumer input path. Never put this selection in business parameters. Reissue permits for the changed definition.

An entry command cannot seed the reserved results namespace. For a successor Vision first performs a live Gateway lookup. It loads the checkpointed parent under the exact tenant, publication and producer command, then checks the causal IDs and the entire forwarded payload against the committed output before replay or execution. A successful ledger check still requires a valid handoff and Gateway authorization. The child receives only the selected typed value in `data`, alongside its existing binding and empty parameters. A control-only successor continues to read the original external projection.

## Invariants

The commitment is SHA-256 over the ASCII domain `galadril.gol.projection.v2`, a zero byte, the raw SHA-256 of canonical GOLT bytes and the four UTF-8 identifiers each followed by a zero byte. For a parent read only, append the ASCII bytes of `parent_output`, a zero byte, the approved key and another zero byte before finalizing SHA-256. This preserves the existing pin for external inputs. It is an integrity check and reveals equality between identical profiles. The execution permit binds it indirectly through the entire runtime definition, including executable identity, graph, input path, output key and transfer selector. The host checks the publication against operator coordinates and its independently compiled schema. The profile alone grants no permission. Version 2 requires both the commitment and private deployment profile. Version 1 accepts neither. Removing just one field cannot opt out.

After Gateway admission and input attestation, the host calls GOL's value validator on the projected input for both the source port and the action read type. The isolated executable receives only the admitted projection, its existing public binding coordinates and empty business parameters. It receives no GOLT bytes, type names, constraint diagnostics or private profile. The host checks each proposed value against the action write type and destination port before inserting it under the approved output key. The same opaque invalid-result diagnostic covers malformed values at either boundary. A failed projection produces no successful result, checkpoint or successor. Existing authorization checks still govern failure publication.

This contract validates canonical JSON values after transport decoding. It does not attest raw JSON lexical forms, infer data lineage, or verify the behavior of arbitrary binaries. Authorizations and IFC obligations remain the responsibility of the live Gateway and execution path. The current profile supports direct single-parent actions with no scheduler, retries, extra model, external resolver or transformation bridge.

Use BuildBuddy targets `//platform/registry:registry_test`, `//platform/registry:gol_linkage_test`, `//platform/vision/rust:vision_test` and `//platform/vision/rust:worker_config_test`. The Vision service test uses a simulated Gateway, ledger and isolated plugin runtime. The Registry test uses RustFS. Neither alone qualifies the live deployment or execution permit issuer.

The BuildBuddy integration target `//platform/vision/rust:gol_composition_test` compares a shared source yielding `42 × 2 = 84` with a direct read yielding `(42 + 1) × 2 = 86`. It uses RustFS, PostgreSQL, sealed credentials, a loopback gRPC endpoint and actual request authentication. During admission, checkpoint lookup and restore, the Gateway fixture compares Vision's serialized resource and publication digest to the authenticated Registry binding for that block. It uses the real Registry handler in process and simulates IAM and handoff decisions. The production Gateway additionally verifies the historical publication digest in the signed v2 checkpoint. Follow the [rollout order](../../../services/gateway/README.md#typed-gol-worker-admission) before activating typed releases. The broker and plugin computations are simulated. The test does not qualify process confinement or the production controller revocation journal.
