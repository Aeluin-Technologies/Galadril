# Transport and energy snapshots

`Transport.read` performs one bounded GET using the shared [web adapter](../web/Web.java).
The lease selects a fixed operator profile. A missing token, a driver mismatch,
a redirect or an oversized response prevents capture. Never pass an exchange
header, a public URL or a provider query supplied by a user into a profile.
Use only feeds with authorized access, retention and redistribution. Apply
tenant-specific egress restrictions and dedicated credentials at deployment.
No source URL or internal endpoint grants access to the observations.

Each adapter checks the envelope, retains the exact original bytes, then uses
[Samples](../profile/Samples.java) for the item digest. Equivalent content with
different serialization can have different digests. No adapter unpacks a file
to disk, follows a link, signs a delivery or writes a Kafka record. For ZIP,
protobuf and XML snapshots use a compatible admitted object-reference route.
The Gateway must independently accept the media type, published source and
object. A successful read alone proves none of those conditions.

| Profile | Accepted snapshot and reference | Boundaries |
| --- | --- | --- |
| `gtfs` | [GTFS Schedule](https://gtfs.org/documentation/schedule/reference/) ZIP containing nonempty agency, stops, routes, trips, stop times and at least one calendar table | Single-disk ZIP32 without comments, at most 64 lowercase flat TXT names and 32 MiB expanded total. Requires exact central/local agreement on names, offsets, flags, methods, CRC and sizes. Streaming entries require a ZIP32 descriptor with the optional PK marker present and zero local placeholders. No extraction, full ZIP audit, CSV integrity or cross-table validation. Flexible-stop-only datasets are outside this profile. |
| `gtfs-rt` | [GTFS Realtime protobuf](https://gtfs.org/documentation/realtime/proto/) 2.0 full snapshots using the locked protobuf-java reader | Up to 50,000 unique entity IDs. Each has one trip update, vehicle or alert field. Inner messages are opaque. Differential updates, deletion flags, extensions and experimental entities are outside this profile. |
| `siri` | [SIRI](https://normes.transport.data.gouv.fr/normes/siri/profil-france/) XML with one service delivery and one vehicle monitoring delivery | Direct XML with offset timestamps. False status or an error condition rejects the snapshot. No SOAP, subscription, XSD validation or vehicle projection. |
| `datex2` | [DATEX II 2.0](https://docs.datex2.eu/_static/data/v2.0/DATEXIIv2.0-DevGuide.pdf) logical model with exchange and payload publication | XML namespace 2/2_0 and publication time with offset. No DATEX II v3 model, subscription, XSD validation or situation decoding. |
| `rte` | [RTE national éCO2mix](https://odre.opendatasoft.com/explore/dataset/eco2mix-national-tr/information/) JSON array or `results` page with offset-aware `date_heure` and integral nonnegative `consommation` in MW | Operator supplies a bounded export. No pagination or refresh-token flow. Missing measurements reject the entire page. Preserve RTE attribution and the terms of the dataset license. |
| `ais` | [NOAA Marine Cadastre](https://coast.noaa.gov/data/marinecadastre/ais/data-dictionary.pdf) four-column ASCII projection `MMSI,BaseDateTime,LAT,LON` | Up to 50,000 unquoted rows, nine-digit identity, UTC expressed as a local datetime and decimal degrees. Use only approved maritime datasets. No radio receiver, raw NMEA decoding, identity lookup or access to live positions. |

[Document](../document/Document.java) applies the shared structured document
budget and XML resource policy to XML and JSON. Large provider archives must
be partitioned upstream into approved bounded snapshots. Workloads must
reserve memory for the response, parse state and immutable sample.

## Verification

Run the following on BuildBuddy.

```sh
bazel test --config=ci --config=ci-test --nocache_test_results \
  //services/intake-kotlin/acquisition/transport:all
```

`transit_test` constructs stored and deflated ZIPs, contradictory central directory records, truncated streams and independent protobuf
vectors. `transport_test` uses an isolated loopback HTTP simulator, exercises
all six reads twice, checks payload and digest stability and rejects malformed
samples. Fixtures establish the restricted envelopes only. The targets cover
the JVM adapter, without provider credentials, external TLS, native-image
packaging or end-to-end admission into Vision.
