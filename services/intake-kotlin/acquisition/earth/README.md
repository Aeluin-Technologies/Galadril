# Earth observation snapshots

The five drivers read one bounded HTTP response from a fixed operator profile
using [Web](../web). The worker passes only a validated, byte-preserving
snapshot and its SHA-256 identity to Gateway. Reordering or repackaging a
snapshot changes that identity. An empty feature collection or a valid CSV
header with no detections yields `Absent`. Any malformed entry rejects the
whole snapshot. The Gateway and pinned GOL publication still decide admission
and delivery. Provision a matching JSON or CSV destination for each profile.

| Driver | Accepted profile and source |
| --- | --- |
| `geojson` | [RFC 7946](https://www.rfc-editor.org/rfc/rfc7946) Feature or FeatureCollection with object properties and geolocated Point, LineString, Polygon or their Multi variants. Longitude then latitude, optional finite elevation. No alternate CRS, null geometry or GeometryCollection. |
| `stac` | [STAC Items](https://github.com/radiantearth/stac-spec/blob/v1.1.0/item-spec/item-spec.md) in versions 1.0.0 or 1.1.0, single or in a FeatureCollection. Requires string ID, bounding box, links, assets, UTC timestamp or an ordered interval with null datetime. |
| `copernicus` | [Copernicus Data Space STAC](https://documentation.dataspace.copernicus.eu/APIs/STAC.html) profile above with a mandatory collection. No OData, imagery download or processing requests. |
| `eumetsat` | A fixed GeoJSON snapshot of [Data Store](https://user.eumetsat.int/resources/user-guides/frequently-asked-questions-for-data-store) metadata with string ID, properties.identifier and properties.date (UTC instant or slash-separated interval). This projection must be supplied by the operator. Direct OpenSearch query construction, OAuth renewal, licensed downloads and EUMDAC are outside this profile. |
| `firms` | [NASA FIRMS](https://firms.modaps.eosdis.nasa.gov/download/Readme.pdf) active fire CSV, unquoted ASCII. Requires latitude, longitude, acq_date, acq_time in UTC HHMM, satellite, instrument (MODIS or VIIRS), confidence and nonnegative frp. See [VIIRS fields](https://firms.modaps.eosdis.nasa.gov/content/descriptions/FIRMS_VIIRS_Firehotspots.html). Use an open export or approved mirror. Never put a MAP_KEY in an endpoint path. |

## Boundaries

* Apply the lease byte limit and a 2 MiB document ceiling. [Document](../document)
  additionally bounds JSON tokens and depth and rejects duplicate keys.
  At most 4,096 features, or 50,000 rows of 32 fields and 1,024 characters per
  CSV line. CSV values must be simple tokens or decimals. These are structural
  profiles. They do not prove spatial topology, bounding-box containment,
  radiometric validity, freshness, product authenticity, or full schema conformance.
* Keep satellite assets in object storage. STAC asset and link references
  must be absolute HTTPS or S3 without userinfo, queries or fragments. They
  are inert metadata. There is no recursive download or page traversal.
  Supply sanitized snapshots when provider responses contain signed links,
  credentials, pagination parameters or private URLs. Free-form properties
  remain untrusted. Do not bind them to network operations or telemetry.
* Operators must pin egress, restrict credentials to read-only access and
  verify licensing, attribution, redistribution rights, polling limits and
  retention for the selected collection. The simulator makes no assertion
  about current provider availability or production account permission.

## Verification

Run `bazel test --config=ci --config=ci-test --nocache_test_results //services/intake-kotlin/acquisition/earth:earth_test`
on BuildBuddy. The Java 21 test uses synthetic snapshots on numeric loopback
with the real HTTP client. It checks all five profiles, exact response bytes,
replay identity, quota failures, malformed sibling entries, bounds, and
generated positions (seed 7801). It does not qualify TLS to external services,
native image reachability, Kafka delivery or a Vision deployment.
