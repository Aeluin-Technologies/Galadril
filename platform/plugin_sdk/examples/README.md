# A linked analytical template

Run `bazel test --config=remote //platform/plugin_sdk/examples:linked_test --test_output=all`.
The example prints a pivot counting synthetic events by entity, then verifies
that an event cannot be its own dimension. Each event references one entity
and entity keys are assumed unique. Validation checks the declaration only.
Registry admission and authorized source binding still precede any row access.

## An authorized file source

Run `bazel test --config=remote //platform/plugin_sdk/examples:ingestion_test --test_output=all`
to check the typed manifest requirement and its source declaration without
accessing a deployment. The example prints the JSON for both contracts.
Add the first object to the approved plugin manifest's
`ingestion_requirements` and the second to the `research` pipeline's sources.
Bind the consuming block `describe` to `example.notes::Note`, declare its
`notes.describe` generation requirement, and publish through Registry.
Authorize the user to ingest in group `research` and execute the deployment.
The tenant must have an effective model binding before the step can run.

For an explicitly authorized test deployment, build the binary without
credentials. Run it on a trusted client with the following environment.
Keep the session credential in a protected file outside the repository.
Never pass the credential to Bazel, a remote worker or the command line.

| Variable | Value |
| --- | --- |
| `GALADRIL_STUDIO_ORIGIN` | Exact HTTPS origin serving GraphQL and the staging bucket |
| `GALADRIL_TENANT`, `GALADRIL_SUBJECT` | Authenticated tenant and subject |
| `GALADRIL_PUBLISHED_REVISION` | Published revision from `uploadDestinations` |
| `GALADRIL_SESSION_FILE` | Local path to the short-lived bearer credential |
| `GALADRIL_REQUEST_ID` | A new UUID for this note, reused for its retries |

```sh
bazel build --config=remote //platform/plugin_sdk/examples:ingestion
bazel-bin/platform/plugin_sdk/examples/ingestion --deliver
```

Delivery sends only the example's fixed synthetic text and its declared
title. It creates a real admission and can trigger the bound model. Use a
test tenant with a local binding to avoid provider charges. The success
message confirms admission. Check the pipeline result separately before
claiming a processing outcome. Reuse the request UUID only for the same
content, tenant and revision. The SDK rejects a changed storage origin,
unsafe headers and ambiguous upload tickets.
