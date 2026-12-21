# Edge metadata acquisition

The worker reads exactly one snapshot from a fixed operator endpoint with
[Web](../web/Web.java). Bound the server role to one tenant and one selection.
Configure a read-only proxy and egress policy before use. A MediaMTX API
credential with unrestricted administration rights is unsuitable. HTTPS is
required outside the isolated numeric loopback fixture. Redirects, credentials
in paths and dynamic endpoint construction are prohibited.

The selection slug must match the JSON `name`. The response and output limits
are each the lesser of 64 KiB and the job quota. The source must accept JSON.
The output contains the name, driver and only the validated fields below.
SHA-256 of those exact projected bytes identifies the sample. Gateway scopes
replay by source and generation, rechecks authority and stages the object.
A digest or a device claim never grants access.

| Driver | Expected input | Published fields and limits |
| --- | --- | --- |
| `mediamtx` | [MediaMTX Path](https://github.com/bluenviron/mediamtx/blob/main/api/openapi.yaml) from [GET /v3/paths/get/{name}](https://mediamtx.org/docs/references/control-api) with boolean `online` | Online streams emit the normalized UTC `onlineTime` and nonnegative `inboundBytes`. Offline is absence. Readers, query, source ID and configuration are discarded. Older ready-only servers are unsupported. |
| `rtsp` | Same path, restricted to MediaMTX source types `rtspSource`, `rtspSession` or `rtspsSession` | Same fields. MediaMTX terminates RTSP. Intake performs no session negotiation, frame decoding or stream recording. |
| `camera` | Operator snapshot index with exactly `name`, `captured` (positive Unix seconds), `sha256`, `bytes` (positive length), `media_type` (JPEG, PNG or WebP MIME) | Capture metadata and a content-addressed image reference. The camera exporter owns the object and its integrity. No ONVIF control, image download or byte verification. |
| `ringil` | Operator projection of an accepted director commit with exactly `name`, `report`, `assignment`, `captured`, `timestamp_ns`, `observation`, `score` and `event` | Two digest references, positive capture seconds and source clock, signed 32-bit measurement and score and boolean event. No raw sensor export, commands, signing keys or control-plane access. |

References use 64 lowercase hexadecimal SHA-256 characters. Lengths, counters
and times must fit signed 64-bit integers. Unknown fields in camera and Ringil
exports are rejected. Camera and Ringil use **local projection contracts**.
An operator must supply the export index and enforce authorization, object
retention and isolation there. For Ringil publish only after the
[director](../../../../platform/vision/orchestration/src/adapters/deployment.rs)
verifies the assignment and report and commits the
[record](../../../../platform/vision/orchestration/src/domain/deployment.rs)
under the [disconnected deployment contract](../../../../platform/vision/orchestration/DEPLOYMENT.md).
The driver cannot verify signatures from these metadata alone. Neither
exporter is provisioned here.

## Qualification

Run `bazel test --config=ci --config=ci-test --nocache_test_results //services/intake-kotlin/acquisition/edge:edge_test`
on BuildBuddy. The JVM test uses isolated HTTP peers for the four profiles and
checks the method, exact path, scoped bearer, stable output and private field
removal. It exercises duplicate keys, type and integer bounds, off-line
streams, foreign selections, digest mutations and inappropriate extra fields.
This test does not qualify TLS deployment, hardware, a real MediaMTX process,
a live Ringil director, Native Image or end-to-end admission to Vision. Source
owners must approve capture, media rights and retention separately.
