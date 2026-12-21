//! Deployment grants for the acquisition catalog. No transport coordinates,
//! credentials or executable templates belong to this projection.

use std::collections::BTreeSet;

use anyhow::{Context, Result, ensure};
use galadril_registry::domain::acquisition::SourceSpec;
use galadril_registry::domain::identity::valid_tenant;
use galadril_registry::domain::source_plugin::contributions;
use serde::Deserialize;
use sha2::{Digest, Sha256};

const CATALOG: &[u8] =
    include_bytes!("../../../../platform/ingestion/catalog/catalog.json");

/// Maximum encoded size of the complete operator policy, including whitespace.
pub(crate) const POLICY_LIMIT: usize = 2 * 1024 * 1024;

/// Catalog metadata describes discovery. Only the compiled reader set
/// below has an execution path. A projected feed is never a device client.
const READERS: &[(&str, &[&str])] = &[
    (
        "infrastructure",
        &[
            "http",
            "rest",
            "openapi",
            "websocket",
            "kafka",
            "aws2-s3",
            "sql",
            "sftp",
            "mail",
        ],
    ),
    (
        "industrial",
        &[
            "paho-mqtt5",
            "opcua",
            "plc4x",
            "modbus",
            "coap",
            "tcp",
            "udp",
        ],
    ),
    ("edge", &["camera", "rtsp", "mediamtx", "ringil"]),
    (
        "earth",
        &["copernicus", "stac", "firms", "eumetsat", "geojson"],
    ),
    (
        "transport",
        &["gtfs", "gtfs-rt", "siri", "datex2", "rte", "ais"],
    ),
    (
        "finance",
        &[
            "open-banking",
            "powens",
            "fix",
            "rss",
            "atom",
            "press",
            "institutional",
        ],
    ),
];

#[derive(Default)]
pub(crate) struct SourcePolicy {
    pub catalog: Vec<Connector>,
    pub connections: Vec<Connection>,
}

#[derive(Default)]
pub(crate) struct Connector {
    pub id: String,
    pub title: String,
    pub description: String,
    pub version: String,
    pub installed: bool,
    pub jvm: bool,
    pub native: bool,
    pub qualified: bool,
    pub parameters: Vec<Parameter>,
    pub family: &'static str,
}

#[derive(Clone, Deserialize)]
pub(crate) struct Parameter {
    pub name: String,
    pub kind: String,
    pub required: bool,
    secret: bool,
}

/// Opaque choices exposed to tenant administrators and fixed deployment
/// ceilings. Every worker belongs to a single tenant and sensitivity tier.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Connection {
    pub tenant: String,
    pub id: String,
    pub connector: String,
    pub worker: String,
    pub classification: String,
    pub group: String,
    pub selections: Vec<String>,
    pub max_bytes: u32,
    pub purpose: String,
    pub retention_days: u32,
    pub min_interval_seconds: u32,
}

#[derive(Deserialize)]
struct Catalog {
    version: String,
    components: Vec<Definition>,
    kamelets: Vec<Definition>,
}

#[derive(Deserialize)]
struct Definition {
    id: String,
    title: String,
    description: String,
    parameters: Vec<Parameter>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Deployment {
    version: u8,
    connections: Vec<Connection>,
    plugins: Vec<Approval>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Approval {
    manifest: String,
    manifest_sha256: String,
    source: String,
    adapter: String,
    digest: String,
}

fn slug(value: &str) -> bool {
    value.len() <= 63 &&
        value.as_bytes().first().is_some_and(u8::is_ascii_lowercase) &&
        value.bytes().all(|c| {
            c.is_ascii_lowercase() ||
                c.is_ascii_digit() ||
                matches!(c, b'_' | b'-')
        })
}

fn feed_description(driver: &str) -> &'static str {
    match driver {
        "opcua" | "plc4x" | "modbus" | "coap" => {
            "Read a collector snapshot over HTTPS. Requires an isolated protocol adapter."
        },
        "camera" | "ringil" => {
            "Read a committed metadata snapshot. Artifacts remain in object storage."
        },
        "rtsp" | "mediamtx" => "Read MediaMTX path metadata only.",
        "tcp" | "udp" => {
            "Receive one bounded frame from a pinned loopback sidecar."
        },
        "openapi" | "rest" | "http" => {
            "Read one operator-approved GET response."
        },
        "aws2-s3" => "Read one public object over HTTPS.",
        "mail" => "Read one mail snapshot from an operator-approved relay.",
        "kafka" => {
            "Read a bounded committed snapshot from a fixed partition without advancing offsets."
        },
        "paho-mqtt5" => "Receive one MQTT 5 message on an exact topic.",
        "websocket" => "Read one WebSocket message.",
        "sftp" => "Read one fixed file with a pinned host key.",
        "sql" => "Read one parameterized PostgreSQL view.",
        "fix" => "Read a FIXML closing price snapshot only.",
        _ => "Read one bounded snapshot of the approved feed over HTTPS.",
    }
}

impl Definition {
    fn project(self, version: &str) -> Connector {
        Connector {
            id: self.id,
            title: self.title,
            description: self.description,
            version: version.to_owned(),
            parameters: self
                .parameters
                .into_iter()
                .filter(|p| !p.secret)
                .collect(),
            ..Connector::default()
        }
    }
}

impl Connection {
    fn valid(&self) -> bool {
        valid_tenant(&self.tenant) &&
            valid_tenant(&self.group) &&
            slug(&self.worker) &&
            slug(&self.id) &&
            slug(&self.purpose) &&
            matches!(
                self.classification.as_str(),
                "public" | "internal" | "restricted"
            ) &&
            (1..=8_388_608).contains(&self.max_bytes) &&
            (1..=3650).contains(&self.retention_days) &&
            (1..=86400).contains(&self.min_interval_seconds) &&
            (1..=32).contains(&self.selections.len()) &&
            self.selections.iter().all(|s| slug(s)) &&
            self.selections.iter().collect::<BTreeSet<_>>().len() ==
                self.selections.len()
    }

    fn accepts(&self, tenant: &str, spec: &SourceSpec) -> bool {
        self.tenant == tenant &&
            self.id == spec.connection &&
            self.connector == spec.connector &&
            self.group == spec.group &&
            self.classification == spec.classification &&
            self.selections.contains(&spec.selection) &&
            self.purpose == spec.purpose &&
            self.retention_days >= spec.retention_days &&
            self.min_interval_seconds <= spec.interval_seconds
    }
}

impl SourcePolicy {
    /// Validate one bounded operator document before installing any grants.
    ///
    /// # Errors
    /// Invalid compiled metadata or ambiguous operator bindings prevent
    /// startup.
    pub(crate) fn parse(bytes: &[u8]) -> Result<Self> {
        ensure!(bytes.len() <= POLICY_LIMIT, "Oversize acquisition policy");
        let invalid = || anyhow::anyhow!("Invalid acquisition policy");
        let text = std::str::from_utf8(bytes).map_err(|_| invalid())?;
        // Serde also accepts positional arrays for structs. Operator grants
        // require named fields and a single complete JSON document.
        ensure!(
            text.trim_ascii_start().starts_with('{'),
            "Expected acquisition policy object"
        );
        let mut decoder = serde_json::Deserializer::from_str(text);
        let config =
            Deployment::deserialize(&mut decoder).map_err(|_| invalid())?;
        decoder.end().map_err(|_| invalid())?;
        ensure!(
            config.version == 1 &&
                config.connections.len() <= 1024 &&
                config.plugins.len() <= 64,
            "Invalid acquisition limits"
        );
        let catalog: Catalog = serde_json::from_slice(CATALOG)?;
        let mut policy = Self::default();
        for plugin in config.plugins {
            policy.install(&catalog, &plugin)?;
        }
        let version = &catalog.version;
        for definition in
            catalog.components.into_iter().chain(catalog.kamelets)
        {
            policy.catalog.push(definition.project(version));
        }
        for &(family, names) in READERS {
            for &name in names {
                policy.enable(name, family, version)?;
            }
        }
        let mut unique = BTreeSet::new();
        ensure!(
            policy.catalog.iter().all(|item| unique.insert(&item.id)),
            "Duplicate source definition"
        );
        for grant in config.connections {
            policy.grant(grant)?;
        }
        Ok(policy)
    }

    fn enable(
        &mut self,
        name: &str,
        family: &'static str,
        version: &str,
    ) -> Result<()> {
        let index = self.catalog.iter().position(|item| item.id == name);
        let item = if let Some(position) = index {
            self.catalog.get_mut(position).context("Unknown source")?
        } else {
            self.catalog.push(Connector {
                id: name.to_owned(),
                title: name.to_uppercase(),
                version: version.to_owned(),
                ..Connector::default()
            });
            self.catalog.last_mut().context("Missing reader")?
        };
        ensure!(!item.installed, "Duplicate reader");
        item.installed = true;
        item.jvm = true;
        // The packaged worker exercises this exact operation with a signed
        // loopback peer on both images. Adapter tests alone cannot promote a
        // reader.
        item.native = matches!(
            name,
            "http" | "opcua" | "camera" | "geojson" | "rte" | "press"
        );
        item.qualified = item.native;
        item.family = family;
        item.description = feed_description(name).to_owned();
        Ok(())
    }

    fn install(
        &mut self,
        catalog: &Catalog,
        approval: &Approval,
    ) -> Result<()> {
        let raw = approval.manifest.as_bytes();
        let digest = format!("{:x}", Sha256::digest(raw));
        ensure!(
            digest == approval.manifest_sha256,
            "Unreviewed source manifest"
        );
        let source = contributions(raw)?
            .into_iter()
            .find(|item| item.id == approval.source)
            .context("Missing plugin source")?;
        ensure!(
            source.adapter == approval.adapter &&
                source.digest == approval.digest,
            "Unreviewed source adapter"
        );
        let component = catalog
            .components
            .iter()
            .find(|c| c.id == source.component)
            .context("Unknown plugin component")?;
        let schema = if let Some(kamelet) = &source.kamelet {
            catalog
                .kamelets
                .iter()
                .find(|k| &k.id == kamelet)
                .context("Unknown plugin Kamelet")?
        } else {
            component
        };
        let version = format!(
            "{:x}",
            Sha256::digest(format!("{}:{digest}", catalog.version))
        );
        self.catalog.push(Connector {
            id: source.id,
            title: source.title,
            description: "Read a reviewed adapter snapshot over HTTPS.".into(),
            version,
            installed: true,
            jvm: true,
            // Both images can read snapshots. This cannot qualify a plugin.
            native: true,
            family: "plugin",
            parameters: schema
                .parameters
                .iter()
                .filter(|p| !p.secret)
                .cloned()
                .collect(),
            ..Connector::default()
        });
        Ok(())
    }

    fn grant(&mut self, grant: Connection) -> Result<()> {
        ensure!(grant.valid(), "Invalid acquisition connection");
        self.reader(&grant.connector)?;
        let mut profiles = grant.selections.len();
        let mut tenant_connections = 1;
        for previous in &self.connections {
            if previous.tenant == grant.tenant {
                tenant_connections += 1;
            }
            ensure!(
                previous.tenant != grant.tenant || previous.id != grant.id,
                "Duplicate connection"
            );
            if previous.worker == grant.worker {
                ensure!(
                    previous.tenant == grant.tenant &&
                        previous.classification == grant.classification &&
                        previous.group == grant.group &&
                        grant.classification != "restricted",
                    "Worker isolation required"
                );
                profiles += previous.selections.len();
            }
        }
        ensure!(
            profiles <= 32 && tenant_connections <= 32,
            "Connection quota exceeded"
        );
        self.connections.push(grant);
        Ok(())
    }

    /// # Errors
    /// Discovery-only components have no approved reader.
    pub(crate) fn reader(&self, id: &str) -> Result<&Connector> {
        self.catalog
            .iter()
            .find(|c| c.id == id && c.installed)
            .context("Unavailable acquisition reader")
    }

    /// # Errors
    /// Rejects unbound handles, stale catalogs and any attempted escalation.
    pub(crate) fn approve(
        &self,
        tenant: &str,
        spec: &SourceSpec,
    ) -> Result<&Connection> {
        spec.validate()?;
        ensure!(
            self.reader(&spec.connector)?.version == spec.catalog_version,
            "Stale source catalog"
        );
        self.connections
            .iter()
            .find(|c| c.accepts(tenant, spec))
            .context("Acquisition not authorized")
    }
}
