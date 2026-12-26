//! Authenticate durable IFC provenance without persisting authorization
//! decisions.

use std::borrow::Borrow;
use std::collections::btree_map::Entry;
use std::collections::{BTreeMap, BTreeSet};
use std::io::{self, Write};
use std::sync::Arc;

use anyhow::{Context, Result, ensure};
use base64::Engine as _;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use galadril_ontology::Reference;
use galadril_ontology::archive::remote::Generation;
use galadril_ontology::authorization::{Flow, Operation};
use galadril_ontology::provenance::{Manifest, Scope};
use ring::hmac;
use serde::{Deserialize, Deserializer, Serialize, Serializer};
use serde_json::Value;
use sha2::{Digest, Sha256};
use uuid::Uuid;

const MAX_VALUE_BYTES: usize = 128 * 1024;
const MAX_RECEIPT_TOKEN_BYTES: usize = 64 * 1024;
// SHA-256 adds a 43-byte unpadded tag and a separator.
const RECEIPT_TAG_SUFFIX_BYTES: usize = 44;
const MAX_RECEIPT_BYTES: usize =
    (MAX_RECEIPT_TOKEN_BYTES - RECEIPT_TAG_SUFFIX_BYTES) / 4 * 3;
const LEGACY_MAX_DEPENDENCIES: usize = 1024;
pub(super) const MAX_DEPENDENCIES: usize = 4096;

/// Persisted provenance retains revocable obligations, rather than decisions.
#[derive(Clone, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Dependency {
    pub ontology: String,
    pub target: String,
    pub instance_id: String,
    pub revision: String,
    pub operation: Operation,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct IndexedDependencies<T> {
    strings: Vec<T>,
    rows: Vec<(u16, u16, u16, u16, Operation)>,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct GroupedDependencies<T> {
    strings: Vec<T>,
    groups: Vec<([u16; 3], Operation, Vec<u16>)>,
}

#[derive(Deserialize)]
#[serde(untagged)]
enum DependenciesWire {
    Grouped(GroupedDependencies<String>),
    Indexed(IndexedDependencies<String>),
    Legacy(BTreeSet<Dependency>),
    Factored(FactoredDependencies<String>),
    Extended(ExtendedGraph<String>),
}

/// A distinct envelope preserves the graph budget of historical readers.
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct ExtendedGraph<T> {
    paged: FactoredDependencies<T>,
}

/// A signed two-level DAG. One edge binds an exact target vector to one
/// (ontology, instance, revision, operation). No permission is memoized.
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct FactoredDependencies<T> {
    strings: Vec<T>,
    routes: Vec<Vec<u16>>,
    bindings: Vec<([u16; 3], Operation, u16)>,
}

// Bound verification work and cloned string storage independently from
// dictionary size. Legacy flat receipts retain their original limits.
pub(super) const MAX_LIVE_CHECKS: usize = 4 * MAX_DEPENDENCIES;
pub(super) const MAX_LIVE_BYTES: usize = 8 * 1024 * 1024;

impl<T> GroupedDependencies<T> {
    fn factor(self, budget: usize) -> Result<FactoredDependencies<T>> {
        let mut routes = Vec::new();
        let mut bindings = Vec::new();
        let mut ids = BTreeMap::new();
        let mut nodes = self.groups.len();
        for (scope, operation, targets) in self.groups {
            let id = match ids.entry(targets) {
                Entry::Occupied(entry) => *entry.get(),
                Entry::Vacant(entry) => {
                    nodes += entry.key().len();
                    ensure!(nodes <= budget, "GOL provenance capacity");
                    let id = u16::try_from(routes.len())?;
                    routes.push(entry.key().clone());
                    *entry.insert(id)
                },
            };
            bindings.push((scope, operation, id));
        }
        Ok(FactoredDependencies {
            strings: self.strings,
            routes,
            bindings,
        })
    }
}

impl<T> FactoredDependencies<T> {
    fn inline(&self) -> bool {
        self.bindings.len() + self.routes.iter().map(Vec::len).sum::<usize>() <=
            MAX_DEPENDENCIES &&
            self.strings.len() <= 4 * MAX_DEPENDENCIES
    }
}

impl FactoredDependencies<String> {
    fn expand(self) -> Result<BTreeSet<Dependency>> {
        ensure!(
            self.bindings.len() <= MAX_LIVE_CHECKS &&
                self.routes.iter().map(Vec::len).sum::<usize>() <=
                    MAX_LIVE_CHECKS &&
                self.strings.len() <= 4 * MAX_LIVE_CHECKS &&
                self.routes.iter().all(|route| !route.is_empty()),
            "Invalid GOL dependency graph"
        );
        let read = |key: u16| {
            self.strings
                .get(usize::from(key))
                .context("Invalid GOL reference")
        };
        let mut dependencies = BTreeSet::new();
        let mut remaining = MAX_LIVE_BYTES;
        for ([ontology, instance, revision], operation, id) in self.bindings {
            let targets = self
                .routes
                .get(usize::from(id))
                .context("Invalid GOL route")?;
            ensure!(
                dependencies.len() + targets.len() <= MAX_LIVE_CHECKS,
                "GOL verification capacity"
            );
            let ontology = read(ontology)?;
            let instance_id = read(instance)?;
            let revision = read(revision)?;
            for target in targets {
                let target = read(*target)?;
                remaining = remaining
                    .checked_sub(
                        ontology.len() +
                            instance_id.len() +
                            revision.len() +
                            target.len(),
                    )
                    .context("GOL dependency storage capacity")?;
                ensure!(
                    dependencies.insert(Dependency {
                        ontology: ontology.clone(),
                        target: target.clone(),
                        instance_id: instance_id.clone(),
                        revision: revision.clone(),
                        operation,
                    }),
                    "Duplicate GOL dependency"
                );
            }
        }
        ensure!(
            dependencies.len() > MAX_DEPENDENCIES,
            "Noncanonical GOL graph"
        );
        Ok(dependencies)
    }
}

/// Check the same graph budget at retention and at every attestation boundary.
pub(super) fn within_budget(
    history: &BTreeSet<Dependency>,
    additions: &BTreeSet<Dependency>,
) -> bool {
    if history.len() + additions.len() <= MAX_DEPENDENCIES {
        return true;
    }
    let union = history.union(additions);
    let count = union.clone().take(MAX_LIVE_CHECKS + 1).count();
    count <= MAX_DEPENDENCIES ||
        group(union, count)
            .and_then(|groups| groups.factor(MAX_DEPENDENCIES))
            .is_ok()
}

impl Dependency {
    pub(super) fn size(&self) -> usize {
        self.ontology.len() +
            self.target.len() +
            self.instance_id.len() +
            self.revision.len()
    }
}

pub(super) fn detached_budget(
    history: &BTreeSet<Dependency>,
    additions: &BTreeSet<Dependency>,
) -> bool {
    let mut remaining = MAX_LIVE_BYTES;
    for (index, dependency) in history.union(additions).enumerate() {
        let Some(next) = remaining.checked_sub(dependency.size()) else {
            return false;
        };
        if index >= MAX_LIVE_CHECKS {
            return false;
        }
        remaining = next;
    }
    true
}

fn group<'a>(
    dependencies: impl Iterator<Item = &'a Dependency>,
    count: usize,
) -> Result<GroupedDependencies<&'a str>> {
    ensure!(count <= MAX_LIVE_CHECKS, "GOL verification capacity");
    let mut remaining = MAX_LIVE_BYTES;
    let mut keys = BTreeMap::new();
    let mut strings = Vec::new();
    let mut groups = BTreeMap::<([u16; 3], Operation), Vec<u16>>::new();
    let mut index = |value| -> Result<u16> {
        match keys.entry(value) {
            Entry::Occupied(entry) => Ok(*entry.get()),
            Entry::Vacant(entry) => {
                let id = u16::try_from(strings.len())?;
                strings.push(value);
                Ok(*entry.insert(id))
            },
        }
    };
    for dependency in dependencies {
        if count > MAX_DEPENDENCIES {
            remaining = remaining
                .checked_sub(
                    dependency.ontology.len() +
                        dependency.target.len() +
                        dependency.instance_id.len() +
                        dependency.revision.len(),
                )
                .context("GOL dependency storage capacity")?;
        }
        let scope = [
            index(dependency.ontology.as_str())?,
            index(dependency.instance_id.as_str())?,
            index(dependency.revision.as_str())?,
        ];
        groups
            .entry((scope, dependency.operation))
            .or_default()
            .push(index(dependency.target.as_str())?);
    }
    Ok(GroupedDependencies {
        strings,
        groups: groups
            .into_iter()
            .map(|((scope, operation), targets)| (scope, operation, targets))
            .collect(),
    })
}

/// Interns repeated fields without dropping the individual live obligations.
fn serialize_dependencies<S: Serializer, T: Borrow<BTreeSet<Dependency>>>(
    dependencies: &T,
    serializer: S,
) -> Result<S::Ok, S::Error> {
    let dependencies = dependencies.borrow();
    let grouped = group(dependencies.iter(), dependencies.len())
        .map_err(serde::ser::Error::custom)?;
    if dependencies.len() <= MAX_DEPENDENCIES {
        grouped.serialize(serializer)
    } else {
        let graph = grouped
            .factor(2 * MAX_LIVE_CHECKS)
            .map_err(serde::ser::Error::custom)?;
        if graph.inline() {
            graph.serialize(serializer)
        } else {
            ExtendedGraph { paged: graph }.serialize(serializer)
        }
    }
}

fn deserialize_dependencies<
    'de,
    D: Deserializer<'de>,
    T: From<BTreeSet<Dependency>>,
>(
    deserializer: D,
) -> Result<T, D::Error> {
    let dependency = |strings: &[String],
                      ontology,
                      target,
                      instance,
                      revision,
                      operation| {
        let read = |key| {
            strings.get(usize::from(key)).cloned().ok_or_else(|| {
                serde::de::Error::custom("Invalid GOL dependency reference")
            })
        };
        Ok(Dependency {
            ontology: read(ontology)?,
            target: read(target)?,
            instance_id: read(instance)?,
            revision: read(revision)?,
            operation,
        })
    };
    let dependencies: Result<BTreeSet<Dependency>, D::Error> =
        match DependenciesWire::deserialize(deserializer)? {
            DependenciesWire::Factored(graph) if graph.inline() => {
                graph.expand().map_err(serde::de::Error::custom)
            },
            DependenciesWire::Extended(graph) if !graph.paged.inline() => {
                graph.paged.expand().map_err(serde::de::Error::custom)
            },
            DependenciesWire::Grouped(grouped)
                if grouped.groups.len() <= MAX_DEPENDENCIES &&
                    grouped
                        .groups
                        .iter()
                        .all(|(_, _, targets)| !targets.is_empty()) &&
                    grouped
                        .groups
                        .iter()
                        .map(|(_, _, targets)| targets.len())
                        .sum::<usize>() <=
                        MAX_DEPENDENCIES &&
                    grouped.strings.len() <= 4 * MAX_DEPENDENCIES =>
            {
                let mut dependencies = BTreeSet::new();
                for ([ontology, instance, revision], operation, targets) in
                    grouped.groups
                {
                    for target in targets {
                        dependencies.insert(dependency(
                            &grouped.strings,
                            ontology,
                            target,
                            instance,
                            revision,
                            operation,
                        )?);
                    }
                }
                Ok(dependencies)
            },
            DependenciesWire::Legacy(dependencies)
                if dependencies.len() <= LEGACY_MAX_DEPENDENCIES =>
            {
                Ok(dependencies)
            },
            DependenciesWire::Indexed(indexed)
                if indexed.rows.len() <= LEGACY_MAX_DEPENDENCIES &&
                    indexed.strings.len() <= 4 * indexed.rows.len() =>
            {
                indexed
                    .rows
                    .into_iter()
                    .map(
                        |(ontology, target, instance, revision, operation)| {
                            dependency(
                                &indexed.strings,
                                ontology,
                                target,
                                instance,
                                revision,
                                operation,
                            )
                        },
                    )
                    .collect()
            },
            _ => Err(serde::de::Error::custom(
                "GOL provenance exceeds dependency limit",
            )),
        };
    Ok(dependencies?.into())
}

pub(super) struct ReceiptScope<'a> {
    pub tenant: &'a str,
    pub target: &'a Reference,
    pub instance_id: &'a str,
    pub generation: &'a str,
    pub source_revision: &'a str,
    pub dependencies: &'a BTreeSet<Dependency>,
    pub lineage: Option<&'a LineageOrigin>,
}

/// The versioned SHA-256 digest of a recipient business input.
#[derive(Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(try_from = "CommandInputDigestWire")]
pub(super) struct CommandInputDigest([u8; 32]);

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct CommandInputDigestWire {
    version: u8,
    sha256: String,
}

impl TryFrom<CommandInputDigestWire> for CommandInputDigest {
    type Error = anyhow::Error;

    fn try_from(value: CommandInputDigestWire) -> Result<Self> {
        ensure!(value.version == 1, "Unsupported GOL command digest version");
        let bytes: &[u8; 64] = value
            .sha256
            .as_bytes()
            .try_into()
            .map_err(|_| anyhow::anyhow!("Invalid GOL command digest"))?;
        let (pairs, _) = bytes.as_chunks::<2>();
        let mut digest = [0; 32];
        for (byte, [high, low]) in digest.iter_mut().zip(pairs) {
            let high = canonical_nibble(*high)
                .context("Invalid GOL command digest")?;
            let low = canonical_nibble(*low)
                .context("Invalid GOL command digest")?;
            *byte = (high << 4) | low;
        }

        Ok(Self(digest))
    }
}

impl Serialize for CommandInputDigest {
    fn serialize<S: Serializer>(
        &self,
        serializer: S,
    ) -> Result<S::Ok, S::Error> {
        use std::fmt::Write as _;

        let mut sha256 = String::with_capacity(64);
        for byte in self.0 {
            write!(&mut sha256, "{byte:02x}")
                .map_err(serde::ser::Error::custom)?;
        }
        CommandInputDigestWire { version: 1, sha256 }.serialize(serializer)
    }
}

impl std::fmt::Debug for CommandInputDigest {
    fn fmt(
        &self,
        formatter: &mut std::fmt::Formatter<'_>,
    ) -> std::fmt::Result {
        formatter.write_str("CommandInputDigest")
    }
}

fn canonical_nibble(byte: u8) -> Option<u8> {
    match byte {
        b'0'..=b'9' => Some(byte - b'0'),
        b'a'..=b'f' => Some(byte - b'a' + 10),
        _ => None,
    }
}

/// Binds a broker lineage proof to one already-routed command.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(super) struct CommandHandoff {
    pub block_id: String,
    pub command_id: Uuid,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub input_digest: Option<CommandInputDigest>,
}

/// Authenticates the origin needed to request a new calculation after restart.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct LineageOrigin {
    pub issuer: String,
    pub subject_id: String,
    pub source_object_id: String,
    pub source_revision: String,
    pub source_marker: [u8; 32],
    pub pipeline_id: String,
    pub pipeline_revision_id: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub producer_block: Option<String>,
    pub pins: BTreeMap<String, String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub handoff: Option<CommandHandoff>,
}

impl LineageOrigin {
    /// Scope native identity evidence to its signed producer, independently
    /// of the destination of a broker handoff.
    pub fn produced_by(
        &self,
        pipeline: &str,
        revision: &str,
        block: &str,
    ) -> bool {
        self.handoff.is_none() &&
            self.pipeline_id == pipeline &&
            self.pipeline_revision_id == revision &&
            self.producer_block.as_deref() == Some(block)
    }
}

/// The signature authenticates a label and value binding, never an Allow.
/// Issuance borrows dependencies; verification owns them for later rechecks.
#[derive(Serialize, Deserialize)]
#[serde(
    deny_unknown_fields,
    bound(
        serialize = "Dependencies: Borrow<BTreeSet<Dependency>>",
        deserialize = "Dependencies: From<BTreeSet<Dependency>>",
    )
)]
pub(super) struct LabelReceipt<Dependencies = BTreeSet<Dependency>> {
    format: u8,
    pub tenant: String,
    pub target: Reference,
    pub instance_id: String,
    pub generation: String,
    pub source_revision: String,
    pub flow: Flow,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub lineage: Option<LineageOrigin>,
    #[serde(
        serialize_with = "serialize_dependencies",
        deserialize_with = "deserialize_dependencies"
    )]
    pub dependencies: Dependencies,
    value_sha256: [u8; 32],
}

impl LabelReceipt {
    /// Broker proofs preserve the recipient selected at their original
    /// release.
    pub fn verify_command(&self, block: &str, command_id: Uuid) -> Result<()> {
        if let Some(handoff) = self
            .lineage
            .as_ref()
            .and_then(|origin| origin.handoff.as_ref())
        {
            ensure!(
                handoff.block_id == block && handoff.command_id == command_id,
                "GOL lineage scope rejected"
            );
        }
        Ok(())
    }

    /// Legacy lineage supplies no exact-input authority.
    /// A signed digest must be verified before an upgraded lookup proceeds.
    pub fn verify_lookup_input(
        &self,
        block: &str,
        command_id: Uuid,
        presented: Option<CommandInputDigest>,
    ) -> Result<bool> {
        self.verify_command(block, command_id)?;
        let signed = self
            .lineage
            .as_ref()
            .and_then(|origin| origin.handoff.as_ref())
            .and_then(|handoff| handoff.input_digest);
        if let Some(signed) = signed {
            ensure!(
                presented == Some(signed),
                "GOL exact command input unavailable"
            );
            return Ok(true);
        }

        Ok(false)
    }
}

/// Binds private stage provenance to the exact durable command and result.
#[derive(Clone, Copy)]
pub(super) struct StageCheckpointBinding<'a> {
    /// Present only on an admitted typed publication.
    pub projection_publication_sha256: Option<&'a str>,
    pub tenant: &'a str,
    pub source: &'a str,
    pub pipeline: &'a str,
    pub revision: &'a str,
    pub command: &'a CommandHandoff,
    pub command_proof_hash: [u8; 32],
    pub result_hash: [u8; 32],
    pub transfer_target: &'a str,
}

impl<'a> StageCheckpointBinding<'a> {
    /// Select the version solely from the required publication. Never
    /// retry verification under a legacy key after a v2 failure.
    fn format(&self) -> Result<u8> {
        let Some(pin) = self.projection_publication_sha256 else {
            return Ok(1);
        };
        ensure!(
            pin.len() == 64 &&
                pin.bytes().all(|byte| canonical_nibble(byte).is_some()),
            "Invalid GOL checkpoint publication"
        );
        Ok(2)
    }

    fn scope(&self) -> CheckpointScope<'a> {
        CheckpointScope {
            tenant: self.tenant,
            source: self.source,
            pipeline: self.pipeline,
            revision: self.revision,
            command: self.command,
            transfer_target: self.transfer_target,
        }
    }
}

/// The exact built-in calculation that may resume without scientific I/O.
#[derive(Clone, Copy, PartialEq, Eq, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub(super) enum NativeCapability {
    Forward,
    Filter,
    Metadata,
}

/// Authenticated broker input and exact attempt of a Native calculation.
#[derive(Clone, Copy)]
pub(super) struct NativeAuthorizationBinding<'a> {
    pub tenant: &'a str,
    pub source: &'a str,
    pub pipeline: &'a str,
    pub revision: &'a str,
    pub command: &'a CommandHandoff,
    pub command_proof_hash: [u8; 32],
    pub attempt: u32,
    pub capability: NativeCapability,
    pub transfer_target: &'a str,
}

impl NativeAuthorizationBinding<'_> {
    fn check_origin(&self, origin: &LineageOrigin) -> Result<()> {
        ensure!(
            self.command.input_digest.is_some(),
            "Exact Native command input unavailable"
        );
        CheckpointScope {
            tenant: self.tenant,
            source: self.source,
            pipeline: self.pipeline,
            revision: self.revision,
            command: self.command,
            transfer_target: self.transfer_target,
        }
        .check_origin(origin)
    }
}

struct CheckpointScope<'a> {
    tenant: &'a str,
    source: &'a str,
    pipeline: &'a str,
    revision: &'a str,
    command: &'a CommandHandoff,
    transfer_target: &'a str,
}

impl CheckpointScope<'_> {
    fn check_origin(&self, origin: &LineageOrigin) -> Result<()> {
        ensure!(
            !self.tenant.is_empty() &&
                self.tenant.len() <= 128 &&
                self.source.len() <= 1024 &&
                self.source.starts_with(&format!("raw:{}/", self.tenant)) &&
                !self.pipeline.is_empty() &&
                self.pipeline.len() <= 128 &&
                !self.revision.is_empty() &&
                self.revision.len() <= 128 &&
                !self.command.block_id.is_empty() &&
                self.command.block_id.len() <= 128 &&
                !self.command.command_id.is_nil() &&
                !self.transfer_target.is_empty() &&
                self.transfer_target.len() <= 512,
            "Invalid GOL checkpoint scope"
        );
        ensure!(
            origin.source_object_id == self.source &&
                origin.pipeline_id == self.pipeline &&
                origin.pipeline_revision_id == self.revision &&
                origin.handoff.as_ref() == Some(self.command),
            "GOL checkpoint origin unavailable"
        );

        Ok(())
    }
}

/// Stage state captured under the live Gateway calculation boundary.
pub(super) struct StageCheckpointEvidence<'a> {
    pub origin: &'a LineageOrigin,
    pub flow: &'a Flow,
    pub dependencies: &'a BTreeSet<Dependency>,
}

/// Authenticated provenance must be rechecked before a new permit is issued.
#[derive(Serialize, Deserialize)]
#[serde(
    deny_unknown_fields,
    bound(
        serialize = "Dependencies: Borrow<BTreeSet<Dependency>>",
        deserialize = "Dependencies: From<BTreeSet<Dependency>>"
    )
)]
pub(super) struct StageCheckpoint<Dependencies = BTreeSet<Dependency>> {
    format: u8,
    #[serde(
        default,
        skip_serializing_if = "Option::is_none",
        deserialize_with = "checkpoint_projection"
    )]
    projection_publication_sha256: Option<String>,
    tenant: String,
    command_proof_hash: [u8; 32],
    result_hash: [u8; 32],
    transfer_target: String,
    pub origin: LineageOrigin,
    pub flow: Flow,
    #[serde(
        serialize_with = "serialize_dependencies",
        deserialize_with = "deserialize_dependencies"
    )]
    pub dependencies: Dependencies,
}

/// Omission is the only valid v1 representation. Reject explicit null.
fn checkpoint_projection<'de, D: Deserializer<'de>>(
    input: D,
) -> Result<Option<String>, D::Error> {
    String::deserialize(input).map(Some)
}

/// Complete authorization history captured before a Native result is prepared.
#[derive(Serialize, Deserialize)]
#[serde(
    deny_unknown_fields,
    bound(
        serialize = "Dependencies: Borrow<BTreeSet<Dependency>>",
        deserialize = "Dependencies: From<BTreeSet<Dependency>>"
    )
)]
pub(super) struct NativeAuthorization<Dependencies = BTreeSet<Dependency>> {
    format: u8,
    tenant: String,
    command_proof_hash: [u8; 32],
    attempt: u32,
    capability: NativeCapability,
    transfer_target: String,
    pub origin: LineageOrigin,
    pub flow: Flow,
    #[serde(
        serialize_with = "serialize_dependencies",
        deserialize_with = "deserialize_dependencies"
    )]
    pub dependencies: Dependencies,
}

pub(super) const MAX_ATTACHMENT_GRANT_BYTES: usize = 4096;

/// The exact input received by the independently authenticated Scribe host.
#[derive(Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(super) struct AttachmentClaim {
    pub tenant_id: String,
    pub source_key: String,
    pub sha256: String,
    pub mime: String,
    pub request_id: String,
    pub deadline_ms: i64,
}

impl AttachmentClaim {
    fn validate(&self) -> Result<()> {
        ensure!(
            (1..=128).contains(&self.tenant_id.len()) &&
                self.source_key.len() <= 1024 &&
                self.source_key
                    .strip_prefix(&format!("{}/raw/", self.tenant_id))
                    .and_then(|suffix| suffix.split_once('/'))
                    .is_some_and(|(group, key)| !group.is_empty() &&
                        !key.is_empty() &&
                        group
                            .bytes()
                            .all(|b| b.is_ascii_alphanumeric() ||
                                matches!(b, b'_' | b'-')) &&
                        key.split('/').all(|part| !matches!(
                            part,
                            "" | "." | ".."
                        ))) &&
                self.sha256.len() == 64 &&
                self.sha256
                    .bytes()
                    .all(|byte| canonical_nibble(byte).is_some()) &&
                (1..=128).contains(&self.mime.len()) &&
                self.mime.bytes().all(|byte| byte.is_ascii_graphic()) &&
                valid_attachment_request_id(&self.request_id) &&
                (1_000_000_000_000..=9_999_999_999_999)
                    .contains(&self.deadline_ms),
            "GOL attachment claim unavailable"
        );
        Ok(())
    }
}

pub(super) fn valid_attachment_request_id(request: &str) -> bool {
    request.len() == 32 &&
        request.bytes().all(|byte| canonical_nibble(byte).is_some()) &&
        Uuid::parse_str(request).is_ok_and(|id| !id.is_nil())
}

/// Issuance binds the permit and authenticated command as well as receiver
/// input.
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct AttachmentGrant {
    version: u8,
    permit_id: Uuid,
    command_id: Uuid,
    claim: AttachmentClaim,
}

impl AttachmentGrant {
    pub fn new(
        permit_id: Uuid,
        command_id: Uuid,
        claim: AttachmentClaim,
    ) -> Self {
        Self {
            version: 1,
            permit_id,
            command_id,
            claim,
        }
    }
}

/// Deployment-owned immutable page storage. Never memoize permissions.
pub(crate) trait EvidencePages: Send + Sync {
    /// Reserve tenant capacity and durably publish one immutable manifest.
    ///
    /// # Errors
    ///
    /// Refuse conflicting contents, quota exhaustion and storage failures.
    fn insert(&self, tenant: &str, pages: &[([u8; 32], &[u8])]) -> Result<()>;
    /// Publish knowledge pages without consuming operational reserves.
    ///
    /// # Errors
    ///
    /// Reject new pages above the shared budget. Existing identical pages
    /// remain admissible while other uses consume their reserve.
    fn insert_knowledge(
        &self,
        tenant: &str,
        pages: &[([u8; 32], &[u8])],
    ) -> Result<()>;

    /// Read a single bounded page. The caller verifies its content.
    ///
    /// # Errors
    ///
    /// Reject missing, oversized or inaccessible pages.
    fn fetch(&self, tenant: &str, id: [u8; 32]) -> Result<Vec<u8>>;
}

const KNOWLEDGE_DOMAIN: &[u8] = b"knowledge";
const DETACHED: &[u8] = b"\0GOLR\x01";

pub(super) struct ReceiptSigner {
    pages: Option<Arc<dyn EvidencePages>>,
    key: hmac::Key,
}

/// Shared by every read in one effect request, including a selection replay.
#[derive(Default)]
pub(super) struct ReadBudget {
    used: usize,
}

impl ReadBudget {
    fn charge(&mut self, length: usize) -> Result<()> {
        self.used = self.used.saturating_add(length);
        // Keep room for a second pass after the calculation label changes.
        ensure!(
            self.used <= 2 * MAX_LIVE_BYTES,
            "GOL evidence read capacity"
        );
        Ok(())
    }
}

struct Envelope {
    bytes: Vec<u8>,
    detached: bool,
}

/// Charge the complete batch before the first durable page is created.
pub(super) struct ReceiptBatch<'a> {
    signer: &'a ReceiptSigner,
    remaining: usize,
}

pub(super) struct PendingReceipt<'a> {
    signer: &'a ReceiptSigner,
    tenant: String,
    envelope: Envelope,
}

impl PendingReceipt<'_> {
    pub fn publish(self) -> Result<String> {
        self.signer.publish(
            &self.signer.key,
            &self.tenant,
            b"value",
            &self.envelope,
        )
    }
}

impl<'a> ReceiptBatch<'a> {
    /// Binds the complete proposed value after live GOL checks have succeeded.
    /// The caller must preserve the label on errors and incomplete effects
    /// too.
    pub fn prepare(
        &mut self,
        scope: &ReceiptScope<'_>,
        flow: &Flow,
        value: &Value,
    ) -> Result<PendingReceipt<'a>> {
        ensure!(
            !scope.tenant.is_empty() &&
                scope.tenant.len() <= 128 &&
                !scope.instance_id.is_empty() &&
                scope.instance_id.len() <= 1024 &&
                !scope.source_revision.is_empty() &&
                scope.source_revision.len() <= 128 &&
                (scope.lineage.is_some() ||
                    scope.dependencies.len() <= MAX_DEPENDENCIES),
            "Invalid GOL provenance scope"
        );
        scope.generation.parse::<Generation>()?;
        let receipt = LabelReceipt {
            format: 4,
            tenant: scope.tenant.to_owned(),
            target: scope.target.clone(),
            instance_id: scope.instance_id.to_owned(),
            generation: scope.generation.to_owned(),
            source_revision: scope.source_revision.to_owned(),
            flow: flow.clone(),
            lineage: scope.lineage.cloned(),
            dependencies: scope.dependencies,
            value_sha256: value_hash(value)?,
        };
        let envelope = self.signer.encode(scope.dependencies, &receipt)?;
        self.remaining = self
            .remaining
            .checked_sub(envelope.bytes.len())
            .context("GOL batch evidence capacity")?;
        Ok(PendingReceipt {
            signer: self.signer,
            tenant: receipt.tenant,
            envelope,
        })
    }
}

impl ReceiptSigner {
    /// A deployment-owned key is required; no key is derived from public pins.
    pub fn new(key: &[u8]) -> Result<Self> {
        ensure!((32..=64).contains(&key.len()), "Invalid GOL provenance key");
        Ok(Self {
            key: hmac::Key::new(hmac::HMAC_SHA256, key),
            pages: None,
        })
    }

    pub fn with_pages(mut self, pages: Arc<dyn EvidencePages>) -> Self {
        self.pages = Some(pages);
        self
    }

    pub fn detached(&self) -> bool {
        self.pages.is_some()
    }

    /// Knowledge certificates always use durable GOLP custody. A separate
    /// signing key prevents replay as an effect, checkpoint or grant.
    pub(super) fn seal_knowledge(
        &self,
        tenant: &str,
        bytes: Vec<u8>,
    ) -> Result<String> {
        ensure!(
            bytes.len() <= MAX_RECEIPT_BYTES,
            "Knowledge evidence capacity"
        );
        let token = self.publish(
            &self.knowledge_key(),
            tenant,
            KNOWLEDGE_DOMAIN,
            &Envelope {
                bytes,
                detached: true,
            },
        )?;
        let encoded = URL_SAFE_NO_PAD.encode(token);
        ensure!(encoded.len() <= 1024, "Knowledge evidence capacity");
        Ok(encoded)
    }

    /// Authenticate the detached root before using any recovery metadata.
    pub(super) fn open_knowledge(
        &self,
        tenant: &str,
        token: &str,
    ) -> Result<Vec<u8>> {
        ensure!((1..=1024).contains(&token.len()), "Invalid knowledge proof");
        let encoded = URL_SAFE_NO_PAD.decode(token)?;
        self.open(
            &self.knowledge_key(),
            tenant,
            KNOWLEDGE_DOMAIN,
            std::str::from_utf8(&encoded)?,
            &mut ReadBudget::default(),
        )
    }

    fn knowledge_key(&self) -> hmac::Key {
        let domain = hmac::sign(&self.key, b"galadril.gol.knowledge.v1");
        hmac::Key::new(hmac::HMAC_SHA256, domain.as_ref())
    }

    fn seal(
        &self,
        key: &hmac::Key,
        tenant: &str,
        domain: &[u8],
        dependencies: &BTreeSet<Dependency>,
        value: &impl Serialize,
    ) -> Result<String> {
        let encoded = self.encode(dependencies, value)?;
        self.publish(key, tenant, domain, &encoded)
    }

    fn encode(
        &self,
        dependencies: &BTreeSet<Dependency>,
        value: &impl Serialize,
    ) -> Result<Envelope> {
        let empty = BTreeSet::new();
        let allowed = if self.detached() {
            detached_budget(&empty, dependencies)
        } else {
            within_budget(&empty, dependencies)
        };
        ensure!(allowed, "GOL provenance capacity");
        if !self.detached() {
            let bytes = encode_provenance(value)?;
            ensure!(
                bytes.len() <= MAX_RECEIPT_BYTES,
                "GOL provenance capacity"
            );
            return Ok(Envelope {
                bytes,
                detached: false,
            });
        }
        let bytes = serde_json::to_vec(value)?;
        let detached = bytes.len() > MAX_RECEIPT_BYTES ||
            dependencies.len() > MAX_DEPENDENCIES;
        ensure!(bytes.len() <= MAX_LIVE_BYTES, "GOL provenance capacity");
        Ok(Envelope { bytes, detached })
    }

    fn publish(
        &self,
        key: &hmac::Key,
        tenant: &str,
        domain: &[u8],
        encoded: &Envelope,
    ) -> Result<String> {
        let bytes = encoded.bytes.as_slice();
        if !encoded.detached {
            return sign_bytes(key, bytes);
        }
        let store =
            self.pages.as_ref().context("GOL provenance unavailable")?;
        // The complete envelope digest commits to every revision and binding.
        let revision = Sha256::digest(bytes);
        let scope = Scope::new(tenant.as_bytes(), &revision, domain)?;
        let manifest = Manifest::build(scope, bytes)?;
        let pages = manifest.pages(bytes)?.collect::<Vec<_>>();
        if domain == KNOWLEDGE_DOMAIN {
            store.insert_knowledge(tenant, &pages)?;
        } else {
            store.insert(tenant, &pages)?;
        }
        let mut root = DETACHED.to_vec();
        root.extend_from_slice(&revision);
        root.extend(manifest.encode());
        sign_bytes(key, &root)
    }

    fn open(
        &self,
        key: &hmac::Key,
        tenant: &str,
        domain: &[u8],
        token: &str,
        budget: &mut ReadBudget,
    ) -> Result<Vec<u8>> {
        let bytes = authenticate(key, token)?;
        let Some(root) = bytes.strip_prefix(DETACHED) else {
            budget.charge(bytes.len())?;
            return Ok(bytes);
        };
        let store =
            self.pages.as_ref().context("GOL provenance unavailable")?;
        let (revision, wire) = root
            .split_first_chunk::<32>()
            .context("GOL provenance unavailable")?;
        let scope = Scope::new(tenant.as_bytes(), revision, domain)?;
        let manifest = Manifest::parse(scope, wire)?;
        let mut reader = manifest.reader();
        while let Some(id) = reader.next_id() {
            let page = store.fetch(tenant, id)?;
            budget.charge(page.len())?;
            reader.push(&page)?;
        }
        let recovered = reader.finish()?;
        ensure!(
            <[u8; 32]>::from(Sha256::digest(&recovered)) == *revision,
            "GOL provenance unavailable"
        );
        Ok(recovered)
    }

    pub fn batch(&self) -> ReceiptBatch<'_> {
        ReceiptBatch {
            signer: self,
            remaining: MAX_LIVE_BYTES,
        }
    }

    /// The caller attests that the completed stage has no pending effects.
    /// The authenticated workload has to supply hashes of the signed original
    /// command proof and exact stored result.
    pub fn issue_stage_checkpoint(
        &self,
        binding: &StageCheckpointBinding<'_>,
        evidence: &StageCheckpointEvidence<'_>,
    ) -> Result<String> {
        binding.scope().check_origin(evidence.origin)?;
        let checkpoint = StageCheckpoint {
            format: binding.format()?,
            projection_publication_sha256: binding
                .projection_publication_sha256
                .map(str::to_owned),
            tenant: binding.tenant.to_owned(),
            command_proof_hash: binding.command_proof_hash,
            result_hash: binding.result_hash,
            transfer_target: binding.transfer_target.to_owned(),
            origin: evidence.origin.clone(),
            flow: evidence.flow.clone(),
            dependencies: evidence.dependencies,
        };
        self.seal(
            &self.stage_checkpoint_key(binding),
            binding.tenant,
            b"checkpoint",
            evidence.dependencies,
            &checkpoint,
        )
    }

    /// Verifies an isolated token that cannot authorize a value or a handoff.
    pub fn verify_stage_checkpoint(
        &self,
        token: &str,
        binding: &StageCheckpointBinding<'_>,
    ) -> Result<StageCheckpoint> {
        let checkpoint: StageCheckpoint = serde_json::from_slice(&self.open(
            &self.stage_checkpoint_key(binding),
            binding.tenant,
            b"checkpoint",
            token,
            &mut ReadBudget::default(),
        )?)
        .context("GOL checkpoint unavailable")?;
        binding.scope().check_origin(&checkpoint.origin)?;
        ensure!(
            checkpoint.format == binding.format()? &&
                checkpoint.projection_publication_sha256.as_deref() ==
                    binding.projection_publication_sha256 &&
                checkpoint.tenant == binding.tenant &&
                checkpoint.command_proof_hash == binding.command_proof_hash &&
                checkpoint.result_hash == binding.result_hash &&
                checkpoint.transfer_target == binding.transfer_target,
            "GOL checkpoint binding unavailable"
        );

        Ok(checkpoint)
    }

    /// Signs context for a confirmed Native running notification, with no
    /// permission to execute a handler, perform effects or release results.
    pub fn issue_native_authorization(
        &self,
        binding: &NativeAuthorizationBinding<'_>,
        evidence: &StageCheckpointEvidence<'_>,
    ) -> Result<String> {
        binding.check_origin(evidence.origin)?;
        let authorization = NativeAuthorization {
            format: 1,
            tenant: binding.tenant.to_owned(),
            command_proof_hash: binding.command_proof_hash,
            attempt: binding.attempt,
            capability: binding.capability,
            transfer_target: binding.transfer_target.to_owned(),
            origin: evidence.origin.clone(),
            flow: evidence.flow.clone(),
            dependencies: evidence.dependencies,
        };
        self.seal(
            &self.native_authorization_key(),
            binding.tenant,
            b"native",
            evidence.dependencies,
            &authorization,
        )
    }

    /// Verifies the immutable input binding. The complete recovered context
    /// still requires live authorization before it can seal a result.
    pub fn verify_native_authorization(
        &self,
        token: &str,
        binding: &NativeAuthorizationBinding<'_>,
    ) -> Result<NativeAuthorization> {
        let authorization: NativeAuthorization =
            serde_json::from_slice(&self.open(
                &self.native_authorization_key(),
                binding.tenant,
                b"native",
                token,
                &mut ReadBudget::default(),
            )?)
            .context("GOL Native authorization unavailable")?;
        binding.check_origin(&authorization.origin)?;
        ensure!(
            authorization.format == 1 &&
                authorization.tenant == binding.tenant &&
                authorization.command_proof_hash ==
                    binding.command_proof_hash &&
                authorization.attempt == binding.attempt &&
                authorization.capability == binding.capability &&
                authorization.transfer_target == binding.transfer_target,
            "GOL Native authorization binding unavailable"
        );
        Ok(authorization)
    }

    fn native_authorization_key(&self) -> hmac::Key {
        let domain = hmac::sign(&self.key, b"galadril.gol.native-auth.v1");
        hmac::Key::new(hmac::HMAC_SHA256, domain.as_ref())
    }

    /// Signs an attachment claim for the Scribe receiver audience only.
    pub fn issue_attachment_grant(
        &self,
        grant: &AttachmentGrant,
    ) -> Result<String> {
        grant.claim.validate()?;
        ensure!(
            !grant.permit_id.is_nil() && !grant.command_id.is_nil(),
            "GOL attachment grant unavailable"
        );
        let token = sign(&self.attachment_grant_key(), grant)?;
        ensure!(
            token.len() <= MAX_ATTACHMENT_GRANT_BYTES,
            "GOL attachment grant unavailable"
        );
        Ok(token)
    }

    /// Validates receiver data before consulting the live one-use permit.
    pub fn verify_attachment_grant(
        &self,
        token: &str,
        claim: &AttachmentClaim,
    ) -> Result<Uuid> {
        ensure!(
            token.len() <= MAX_ATTACHMENT_GRANT_BYTES,
            "GOL attachment grant unavailable"
        );
        claim.validate()?;
        let grant: AttachmentGrant = serde_json::from_slice(&authenticate(
            &self.attachment_grant_key(),
            token,
        )?)?;
        ensure!(
            grant.version == 1 &&
                grant.claim == *claim &&
                !grant.permit_id.is_nil() &&
                !grant.command_id.is_nil(),
            "GOL attachment grant unavailable"
        );
        Ok(grant.permit_id)
    }

    fn attachment_grant_key(&self) -> hmac::Key {
        let domain =
            hmac::sign(&self.key, b"galadril.gol.scribe-attachment.v1");
        hmac::Key::new(hmac::HMAC_SHA256, domain.as_ref())
    }

    /// Stable, domain-separated journal locator for all retries of one file.
    /// The host still checks the journal and current rights before admission.
    pub fn ingress_locator(
        &self,
        tenant: &str,
        source: &str,
        delegation: &str,
    ) -> Result<String> {
        let domain = hmac::sign(&self.key, b"galadril.gol.ingress-locator.v1");
        let key = hmac::Key::new(hmac::HMAC_SHA256, domain.as_ref());
        let tag = hmac::sign(
            &key,
            &serde_json::to_vec(&(tenant, source, delegation))?,
        );
        let prefix: &[u8; 16] = tag
            .as_ref()
            .first_chunk()
            .context("Missing delivery locator")?;
        Ok(Uuid::from_bytes(*prefix).simple().to_string())
    }

    fn stage_checkpoint_key(
        &self,
        binding: &StageCheckpointBinding<'_>,
    ) -> hmac::Key {
        let label = if binding.projection_publication_sha256.is_some() {
            b"galadril.gol.stage-checkpoint.v2"
        } else {
            b"galadril.gol.stage-checkpoint.v1"
        };
        let domain = hmac::sign(&self.key, label);
        hmac::Key::new(hmac::HMAC_SHA256, domain.as_ref())
    }

    /// A valid receipt only supplies a floor. The reader must still resolve
    /// the active contract and check current permissions, context and
    /// destination.
    pub fn verify(
        &self,
        token: &str,
        tenant: &str,
        instance_id: &str,
        value: &Value,
    ) -> Result<LabelReceipt> {
        self.verify_in_batch(
            token,
            tenant,
            instance_id,
            value,
            &mut ReadBudget::default(),
        )
    }

    /// Shares the expanded-byte limit across the request's verified inputs.
    pub fn verify_in_batch(
        &self,
        token: &str,
        tenant: &str,
        instance_id: &str,
        value: &Value,
        budget: &mut ReadBudget,
    ) -> Result<LabelReceipt> {
        let receipt = self.authenticate(token, tenant, budget)?;
        ensure!(
            receipt
                .lineage
                .as_ref()
                .is_none_or(|origin| origin.handoff.is_none()) &&
                receipt.instance_id == instance_id &&
                receipt.value_sha256 == value_hash(value)?,
            "GOL provenance unavailable"
        );
        Ok(receipt)
    }

    /// Certifies provenance for re-admission. Reading the value still needs
    /// the exact proposal, its receipt, and a live read permit.
    pub fn verify_lineage(
        &self,
        token: &str,
        tenant: &str,
        source: &str,
        pipeline: &str,
        revision: &str,
    ) -> Result<LabelReceipt> {
        let receipt =
            self.authenticate(token, tenant, &mut ReadBudget::default())?;
        let origin = receipt
            .lineage
            .as_ref()
            .context("GOL lineage unavailable")?;
        ensure!(
            origin.source_object_id == source &&
                origin.pipeline_id == pipeline &&
                origin.pipeline_revision_id == revision,
            "GOL lineage scope rejected"
        );
        Ok(receipt)
    }

    fn authenticate(
        &self,
        token: &str,
        tenant: &str,
        budget: &mut ReadBudget,
    ) -> Result<LabelReceipt> {
        let bytes = self.open(&self.key, tenant, b"value", token, budget)?;
        let receipt: LabelReceipt = serde_json::from_slice(&bytes)
            .context("GOL provenance unavailable")?;
        ensure!(
            matches!(receipt.format, 2..=4) &&
                receipt.tenant == tenant &&
                (receipt.lineage.is_some() ||
                    receipt.dependencies.len() <= MAX_DEPENDENCIES),
            "GOL provenance unavailable"
        );
        receipt.generation.parse::<Generation>()?;
        Ok(receipt)
    }
}

// The marker cannot prefix a JSON document. Existing receipts retain their
// exact representation. Only oversized provenance needs the zlib envelope.
const COMPRESSED_V1: &[u8] = b"\0GOLZ\x01";

fn encode_provenance(value: &impl Serialize) -> Result<Vec<u8>> {
    let bytes = serde_json::to_vec(value)?;
    if bytes.len() <= MAX_RECEIPT_BYTES {
        return Ok(bytes);
    }
    ensure!(
        bytes.len() <= MAX_VALUE_BYTES,
        "GOL provenance exceeds limit"
    );
    let mut encoder = flate2::write::ZlibEncoder::new(
        COMPRESSED_V1.to_vec(),
        flate2::Compression::default(),
    );
    encoder.write_all(&bytes)?;
    Ok(encoder.finish()?)
}

/// Decode only authenticated bytes. Require a single complete stream and
/// bound the expanded representation independently of the transport limit.
fn decode_provenance(bytes: Vec<u8>) -> Result<Vec<u8>> {
    let Some(stream) = bytes.strip_prefix(COMPRESSED_V1) else {
        return Ok(bytes);
    };
    let mut decoder = flate2::Decompress::new(true);
    let mut decoded = Vec::new();
    decoded.try_reserve_exact(MAX_VALUE_BYTES + 1)?;
    let status = decoder.decompress_vec(
        stream,
        &mut decoded,
        flate2::FlushDecompress::Finish,
    )?;
    ensure!(
        status == flate2::Status::StreamEnd &&
            decoder.total_in() == u64::try_from(stream.len())? &&
            decoded.len() <= MAX_VALUE_BYTES,
        "GOL provenance unavailable"
    );
    Ok(decoded)
}

fn sign(key: &hmac::Key, value: &impl Serialize) -> Result<String> {
    sign_bytes(key, &encode_provenance(value)?)
}

fn sign_bytes(key: &hmac::Key, bytes: &[u8]) -> Result<String> {
    ensure!(
        bytes.len() <= MAX_RECEIPT_BYTES,
        "GOL provenance exceeds limit"
    );
    let tag = hmac::sign(key, bytes);
    let payload_len = base64::encoded_len(bytes.len(), false)
        .context("GOL provenance exceeds limit")?;
    let mut token =
        String::with_capacity(payload_len + RECEIPT_TAG_SUFFIX_BYTES);
    URL_SAFE_NO_PAD.encode_string(bytes, &mut token);
    token.push('.');
    URL_SAFE_NO_PAD.encode_string(tag.as_ref(), &mut token);
    Ok(token)
}

fn authenticate(key: &hmac::Key, token: &str) -> Result<Vec<u8>> {
    ensure!(
        token.len() <= MAX_RECEIPT_TOKEN_BYTES,
        "GOL provenance unavailable"
    );
    let (payload, signature) = token
        .split_once('.')
        .context("GOL provenance unavailable")?;
    let bytes = URL_SAFE_NO_PAD
        .decode(payload)
        .context("GOL provenance unavailable")?;
    let tag = URL_SAFE_NO_PAD
        .decode(signature)
        .context("GOL provenance unavailable")?;
    ensure!(
        bytes.len() <= MAX_RECEIPT_BYTES,
        "GOL provenance unavailable"
    );
    hmac::verify(key, &bytes, &tag)
        .map_err(|_| anyhow::anyhow!("GOL provenance unavailable"))?;
    decode_provenance(bytes)
}

struct Counter(usize);

impl Write for Counter {
    fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
        self.0 = self
            .0
            .checked_add(bytes.len())
            .filter(|size| *size <= MAX_VALUE_BYTES)
            .ok_or_else(|| io::Error::other("GOL value exceeds limit"))?;
        Ok(bytes.len())
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

fn value_hash(value: &Value) -> Result<[u8; 32]> {
    let mut digest = Sha256::new();
    let mut nodes = 0;
    hash_node(value, &mut digest, 0, &mut nodes)?;
    serde_json::to_writer(Counter(0), value)
        .context("GOL value exceeds limit")?;
    Ok(digest.finalize().into())
}

fn hash_node(
    value: &Value,
    digest: &mut Sha256,
    depth: usize,
    nodes: &mut usize,
) -> Result<()> {
    *nodes = nodes.checked_add(1).context("GOL value exceeds limit")?;
    ensure!(depth <= 32 && *nodes <= 8192, "GOL value exceeds limit");
    match value {
        Value::Null => digest.update(b"n"),
        Value::Bool(value) => digest.update(if *value { b"t" } else { b"f" }),
        Value::Number(value) => {
            digest.update(b"d");
            hash_bytes(digest, value.to_string().as_bytes())?;
        },
        Value::String(value) => {
            digest.update(b"s");
            hash_bytes(digest, value.as_bytes())?;
        },
        Value::Array(values) => {
            digest.update(b"a");
            digest.update(u64::try_from(values.len())?.to_le_bytes());
            for value in values {
                hash_node(value, digest, depth + 1, nodes)?;
            }
        },
        Value::Object(values) => {
            ensure!(values.len() <= 1024, "GOL value exceeds limit");
            digest.update(b"o");
            digest.update(u64::try_from(values.len())?.to_le_bytes());
            // Borrowing sorted keys avoids cloning potentially large values
            // and remains deterministic if serde_json enables
            // insertion ordering.
            let mut entries: Vec<_> = values.iter().collect();
            entries.sort_unstable_by_key(|(name, _)| *name);
            for (name, value) in entries {
                hash_bytes(digest, name.as_bytes())?;
                hash_node(value, digest, depth + 1, nodes)?;
            }
        },
    }
    Ok(())
}

fn hash_bytes(digest: &mut Sha256, bytes: &[u8]) -> Result<()> {
    ensure!(bytes.len() <= MAX_VALUE_BYTES, "GOL value exceeds limit");
    digest.update(u64::try_from(bytes.len())?.to_le_bytes());
    digest.update(bytes);
    Ok(())
}

#[test]
fn delivery_locator_is_stable_across_restarts_and_bound_to_its_coordinates()
-> Result<()> {
    let signer = ReceiptSigner::new(&[21; 32])?;
    let locator = signer.ingress_locator("tenant", "object", "delivery")?;
    assert_eq!(locator.len(), 32);
    assert_eq!(
        locator,
        ReceiptSigner::new(&[21; 32])?
            .ingress_locator("tenant", "object", "delivery")?
    );
    assert_ne!(
        locator,
        ReceiptSigner::new(&[22; 32])?
            .ingress_locator("tenant", "object", "delivery")?
    );
    for coordinates in [
        ("ten", "antobject", "delivery"),
        ("tenant", "other", "delivery"),
        ("tenant", "object", "retry"),
    ] {
        assert_ne!(
            locator,
            signer.ingress_locator(
                coordinates.0,
                coordinates.1,
                coordinates.2
            )?
        );
    }
    Ok(())
}
