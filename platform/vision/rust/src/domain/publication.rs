//! Immutable tenant pipeline snapshots and compiled execution edges.

use std::collections::{HashMap, HashSet};
use std::time::Duration;

use galadril_registry::composition::MAX_BLOCKS;
use galadril_registry::semantics::validate_pipeline_structure;
use galadril_registry::source_schema::SourceSchema;
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use sha2::{Digest, Sha256};
use thiserror::Error;
pub use vision_orchestration::model::TenantId;

/// Safe error categories for rejecting an invalid publication or decision.
#[derive(Clone, Copy, Debug, Eq, Error, PartialEq)]
pub enum PublicationError {
    /// A tenant, pipeline, or revision identifier violates the namespace
    /// contract.
    #[error("invalid publication identity")]
    InvalidIdentity,
    /// Registry supplied a malformed or inconsistent compiled graph.
    #[error("invalid runtime publication definition")]
    InvalidDefinition,
    /// A streaming route has a transfer or an unsupported multi-input join.
    #[error("unsupported streaming graph")]
    UnsupportedStreamingGraph,
    /// Two loaded artifacts advertise the same execution identity.
    #[error("duplicate publication")]
    DuplicatePublication,
    /// A node produced a decision unsupported by its published routing
    /// contract.
    #[error("invalid route decision")]
    InvalidDecision,
}

macro_rules! publication_identifier {
    ($type:ident, $min:literal, $description:literal) => {
        #[doc = $description]
        #[derive(Clone, Debug, Eq, Hash, PartialEq)]
        pub struct $type(Box<str>);

        impl $type {
            /// Borrows the identifier in its canonical form.
            #[must_use]
            pub fn as_str(&self) -> &str {
                &self.0
            }
        }

        impl TryFrom<&str> for $type {
            type Error = PublicationError;

            fn try_from(value: &str) -> Result<Self, Self::Error> {
                if !valid_segment(value, $min, 128) {
                    return Err(PublicationError::InvalidIdentity);
                }

                Ok(Self(value.into()))
            }
        }
    };
}

publication_identifier!(PipelineId, 1, "Logical pipeline inside one tenant.");
publication_identifier!(
    RevisionId,
    20,
    "Immutable published pipeline revision."
);

/// Canonical coordinates of an immutable publication within one tenant.
#[derive(Clone, Debug, Eq, Hash, PartialEq)]
pub struct PublicationId {
    tenant_id: TenantId,
    pipeline_id: PipelineId,
    revision_id: RevisionId,
}

impl PublicationId {
    /// Validates coordinates before they can select a published graph.
    ///
    /// # Errors
    ///
    /// Rejects empty, overlong, or ambiguous components.
    pub fn new(
        tenant_id: &str,
        pipeline_id: &str,
        revision_id: &str,
    ) -> Result<Self, PublicationError> {
        Self::from_coordinates(
            TenantId::try_from(tenant_id)
                .map_err(|_| PublicationError::InvalidIdentity)?,
            PipelineId::try_from(pipeline_id)?,
            RevisionId::try_from(revision_id)?,
        )
    }

    /// Combines typed coordinates for one immutable publication.
    /// # Errors
    /// Rejects a tenant outside the publication catalogue's namespace.
    pub fn from_coordinates(
        tenant_id: TenantId,
        pipeline_id: PipelineId,
        revision_id: RevisionId,
    ) -> Result<Self, PublicationError> {
        if !valid_segment(tenant_id.as_str(), 1, 64) {
            return Err(PublicationError::InvalidIdentity);
        }

        Ok(Self {
            tenant_id,
            pipeline_id,
            revision_id,
        })
    }

    /// Parses the canonical execution identity transmitted in command
    /// envelopes.
    ///
    /// # Errors
    ///
    /// Rejects missing or invalid components and additional path segments.
    pub fn parse(execution_identity: &str) -> Result<Self, PublicationError> {
        let (tenant_id, remainder) = execution_identity
            .split_once('/')
            .ok_or(PublicationError::InvalidIdentity)?;
        let (pipeline_id, revision_id) = remainder
            .split_once('/')
            .ok_or(PublicationError::InvalidIdentity)?;

        Self::new(tenant_id, pipeline_id, revision_id)
    }

    /// Returns the tenant selected by the publication catalogue.
    pub fn tenant_id(&self) -> &str {
        self.tenant_id.as_str()
    }

    /// Borrows the typed tenant coordinate.
    #[must_use]
    pub const fn tenant(&self) -> &TenantId {
        &self.tenant_id
    }

    /// Returns the logical pipeline identity.
    pub fn pipeline_id(&self) -> &str {
        self.pipeline_id.as_str()
    }

    /// Borrows the typed pipeline coordinate.
    #[must_use]
    pub const fn pipeline(&self) -> &PipelineId {
        &self.pipeline_id
    }

    /// Returns the opaque immutable Registry revision.
    pub fn revision_id(&self) -> &str {
        self.revision_id.as_str()
    }

    /// Borrows the typed revision coordinate.
    #[must_use]
    pub const fn revision(&self) -> &RevisionId {
        &self.revision_id
    }

    /// Formats the existing tenant/pipeline/revision command coordinate.
    pub fn execution_identity(&self) -> String {
        format!(
            "{}/{}/{}",
            self.tenant_id(),
            self.pipeline_id(),
            self.revision_id()
        )
    }
}

pub(crate) fn valid_segment(value: &str, min: usize, max: usize) -> bool {
    (min..=max).contains(&value.len()) &&
        value.bytes().all(|byte| {
            byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_')
        })
}

pub(crate) fn valid_event_string(name: &str) -> bool {
    !name.is_empty() && name == name.trim() && name.chars().count() <= 255
}

/// Published step kinds shared with the durable pipeline event schema.
#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum StepKind {
    /// Model execution.
    Inference,
    /// Tenant-scoped entity resolution.
    Resolve,
    /// Transactional persistence and graph effects.
    Sink,
    /// DBT transformation.
    Dbt,
    /// Causal analysis.
    Causal,
    /// Registered scientific algorithm.
    Algorithm,
    /// A branch decision over immediate successors.
    Route,
    /// A transfer compiled away by Registry before runtime.
    Pipeline,
    /// Payload forwarding.
    Forward,
    /// A boolean decision to forward or stop.
    Filter,
}

impl StepKind {
    /// Returns the existing resource class for the step's command topic.
    pub fn resource_class(self) -> ResourceClass {
        match self {
            Self::Inference => ResourceClass::Gpu,
            Self::Causal => ResourceClass::Causal,
            _ => ResourceClass::Cpu,
        }
    }
}

/// Logical durable command capacity lane.
#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum ResourceClass {
    /// General-purpose CPU work.
    Cpu,
    /// Inference work, configured for GPU or CPU execution by the operator.
    Gpu,
    /// Causal work.
    Causal,
}

/// How a published step enters the execution graph.
#[derive(Clone, Copy, Debug, Default, Deserialize, Eq, PartialEq)]
#[serde(rename_all = "snake_case")]
pub enum Trigger {
    /// Runs on the source or upstream step event.
    #[default]
    Manual,
    /// Enters through the deterministic timer.
    Cron,
    /// Enters through explicit on-demand dispatch.
    OnDemand,
}

/// Decisions produced by an admitted step.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum StepDecision<'a> {
    /// Traverse ordinary outgoing edges.
    Continue,
    /// Traverse the published destinations for one branch label.
    Branch(&'a str),
    /// Traverse ordinary edges only when the filter accepted the record.
    Filter(bool),
    /// Keep all sink edges, adding investigations only for active findings.
    Investigate(bool),
}

/// Compiler-owned block address for linked ontology authorization.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct StepOrigin {
    pipeline_id: String,
    revision_id: String,
    block_id: String,
}

impl StepOrigin {
    /// Returns the logical pipeline defining the linked block.
    pub fn pipeline_id(&self) -> &str {
        &self.pipeline_id
    }

    /// Returns the exact revision defining the linked block.
    pub fn revision_id(&self) -> &str {
        &self.revision_id
    }

    /// Returns the block ID within the linked pipeline.
    pub fn block_id(&self) -> &str {
        &self.block_id
    }

    fn is_valid(&self) -> bool {
        valid_segment(&self.pipeline_id, 1, 128) &&
            valid_segment(&self.revision_id, 20, 128) &&
            valid_event_string(&self.block_id)
    }
}

/// A source's immutable broker binding and first execution edges.
pub struct SourceRoute {
    topic: String,
    schema_path: String,
    source_schema: Option<SourceSchema>,
    source_schema_structure: Option<[u8; 32]>,
    entry_steps: Vec<String>,
}

impl SourceRoute {
    /// Returns the source's configured raw Kafka topic.
    pub fn topic(&self) -> &str {
        &self.topic
    }

    /// Returns the published Avro schema locator.
    pub fn schema_path(&self) -> &str {
        &self.schema_path
    }

    pub(crate) fn source_schema(&self) -> Option<&SourceSchema> {
        self.source_schema.as_ref()
    }

    pub(crate) fn source_schema_structure(&self) -> Option<[u8; 32]> {
        self.source_schema_structure
    }

    /// Returns ordered, deduplicated consumers of an admitted source event.
    pub fn entry_steps(&self) -> &[String] {
        &self.entry_steps
    }
}

/// A command target and its immutable downstream dispatch policy.
pub struct StepRoute {
    id: crate::domain::schedule::StepId,
    definition: StepDefinition,
    downstream: Vec<String>,
    investigation_sinks: Option<Vec<String>>,
    retry_delay: Duration,
}

impl StepRoute {
    /// Returns the execution block ID within the compiled pipeline.
    pub fn id(&self) -> &str {
        self.id.as_str()
    }

    pub(crate) fn typed_id(&self) -> &crate::domain::schedule::StepId {
        &self.id
    }

    /// Returns the step kind expected on Kafka and by the worker.
    pub fn kind(&self) -> StepKind {
        self.definition.kind
    }

    /// Returns how the block is dispatched.
    pub fn trigger(&self) -> Trigger {
        self.definition.params.trigger
    }

    /// Resolves the sole published producer without trusting delivery
    /// attributes.
    pub(crate) fn single_parent<'a>(
        &self,
        publication: &'a Publication,
    ) -> Option<&'a StepRoute> {
        let [source] = self.definition.input_from.as_slice() else {
            return None;
        };
        publication.step(source)
    }

    /// Partition outputs have a single producer and are forwarded verbatim.
    pub(crate) fn partition_parent<'a>(
        &self,
        publication: &'a Publication,
    ) -> Option<&'a StepRoute> {
        self.single_parent(publication).filter(|parent| {
            parent.kind() == StepKind::Inference &&
                parent.capability_id().is_none() &&
                parent
                    .parameters()
                    .get("partition")
                    .is_some_and(Value::is_object)
        })
    }

    /// Only published causal and native discovery steps accept timer proofs.
    pub(crate) fn accepts_timer(&self) -> bool {
        self.trigger() == Trigger::Cron &&
            (self.kind() == StepKind::Causal ||
                (self.kind() == StepKind::Inference &&
                    self.capability_id().is_none() &&
                    self.parameters()
                        .get("partition")
                        .and_then(|plan| plan.get("discovery"))
                        .is_some_and(Value::is_object)))
    }

    /// A gated route cannot fall back to unconditional fan-out on replay.
    pub(crate) fn requires_investigation_decision(&self) -> bool {
        self.investigation_sinks.is_some()
    }

    /// Returns the operator-authored cron expression, when scheduled.
    pub fn cron(&self) -> Option<&str> {
        self.definition.params.cron.as_deref()
    }

    /// Returns the maximum additional execution attempts.
    pub fn max_retries(&self) -> u32 {
        self.definition.params.retry_policy.max_retries
    }

    /// Returns the user-configured delay between additional attempts.
    pub fn retry_delay(&self) -> Duration {
        self.retry_delay
    }

    /// Returns the compiler-owned source block of a linked step.
    pub fn origin(&self) -> Option<&StepOrigin> {
        self.definition.origin.as_ref()
    }

    /// Returns server-published block parameters for the trusted adapter.
    pub fn parameters(&self) -> &Map<String, Value> {
        &self.definition.params.business
    }

    /// Returns the configured model or Scribe alias.
    pub fn model(&self) -> Option<&str> {
        self.definition.model.as_deref()
    }

    /// Logical slots defer model choice to the admitted Gateway execution.
    /// Their scientific worker binds the immutable step, with no local asset.
    pub fn inference_affinity(&self) -> Option<&str> {
        if self.definition.model_requirement.is_some() {
            Some("no-model")
        } else {
            self.model()
        }
    }

    /// Returns the capability selected by the published definition.
    pub fn capability_id(&self) -> Option<&str> {
        self.definition.capability_id.as_deref()
    }

    /// Returns the published capability version.
    pub fn capability_version(&self) -> Option<&str> {
        self.definition.capability_version.as_deref()
    }

    /// A scientific consumer of a raw source requires the exact input attested
    /// by ingress.
    pub(crate) fn requires_scientific_entry_digest(&self) -> bool {
        matches!(self.kind(), StepKind::Inference | StepKind::Algorithm) ||
            (self.kind() == StepKind::Route &&
                self.routing() == Some(RoutingStrategy::Slm))
    }

    /// Identifies an algorithm with a resolver selected in its publication.
    /// Gateway still verifies the exact live Registry role and command proof.
    pub(crate) fn requires_resolver_input_attestation(&self) -> bool {
        self.kind() == StepKind::Algorithm &&
            self.definition.resource_resolver.is_some()
    }

    pub(crate) const fn capability_binding(
        &self,
    ) -> Option<&CapabilityBinding> {
        self.definition.capability_binding.as_ref()
    }

    /// Returns the published model artifact path.
    pub fn artifact_path(&self) -> Option<&str> {
        self.definition.artifact_path.as_deref()
    }

    /// Returns the published native routing strategy.
    pub fn routing(&self) -> Option<RoutingStrategy> {
        self.definition.routing
    }

    /// Resolves successors using the stored decision, preserving graph order.
    ///
    /// # Errors
    ///
    /// Rejects missing or unknown branches, missing filter decisions, or a
    /// decision of the wrong kind.
    pub fn successors(
        &self,
        decision: StepDecision<'_>,
    ) -> Result<&[String], PublicationError> {
        if let Some(sinks) = &self.investigation_sinks {
            return match decision {
                StepDecision::Investigate(true) => Ok(&self.downstream),
                StepDecision::Investigate(false) => Ok(sinks),
                _ => Err(PublicationError::InvalidDecision),
            };
        }
        match (self.kind(), decision) {
            (StepKind::Route, StepDecision::Branch(label)) => self
                .definition
                .branches
                .get(label)
                .map(Vec::as_slice)
                .ok_or(PublicationError::InvalidDecision),
            (StepKind::Filter, StepDecision::Filter(accepted)) => {
                Ok(if accepted { &self.downstream } else { &[] })
            },
            (StepKind::Route | StepKind::Filter, _) => {
                Err(PublicationError::InvalidDecision)
            },
            (_, StepDecision::Continue) => Ok(&self.downstream),
            _ => Err(PublicationError::InvalidDecision),
        }
    }
}

/// Registry's native branch strategies.
#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq)]
#[serde(rename_all = "snake_case")]
pub enum RoutingStrategy {
    /// Regular expression routing.
    Regex,
    /// Scribe classification.
    Slm,
    /// Exact metadata matching.
    Metadata,
    /// Configured conditions.
    Conditions,
}

#[derive(Deserialize)]
struct Definition {
    sources: Vec<SourceDefinition>,
    pipeline: Vec<StepDefinition>,
}

#[derive(Deserialize)]
struct SourceDefinition {
    id: String,
    ingestion_block: Option<String>,
    #[serde(default = "raw_topic")]
    topic: String,
    schema_path: String,
    source_schema: Option<SourceSchema>,
    source_schema_document: Option<String>,
}

impl SourceDefinition {
    fn compiled_schema_structure(
        &self,
    ) -> Result<Option<[u8; 32]>, PublicationError> {
        let Some(document) = &self.source_schema_document else {
            return Ok(None);
        };
        let expected = self
            .source_schema
            .as_ref()
            .ok_or(PublicationError::InvalidDefinition)?;
        let (actual, parsed) = SourceSchema::compile_avro(document)
            .map_err(|_| PublicationError::InvalidDefinition)?;
        if actual != *expected {
            return Err(PublicationError::InvalidDefinition);
        }
        SourceSchema::structure_sha256(&parsed)
            .map(Some)
            .map_err(|_| PublicationError::InvalidDefinition)
    }
}

fn raw_topic() -> String {
    "raw".to_owned()
}

#[derive(Deserialize)]
struct StepDefinition {
    step: String,
    #[serde(rename = "type")]
    kind: StepKind,
    input_from: Vec<String>,
    #[serde(default)]
    params: StepParameters,
    #[serde(default)]
    branches: HashMap<String, Vec<String>>,
    origin: Option<StepOrigin>,
    model: Option<String>,
    model_requirement:
        Option<galadril_registry::domain::models::ModelRequirement>,
    capability_id: Option<String>,
    capability_version: Option<String>,
    #[serde(default, deserialize_with = "published_resolver")]
    resource_resolver: Option<PublishedResolver>,
    capability_binding: Option<CapabilityBinding>,
    artifact_path: Option<String>,
    routing: Option<RoutingStrategy>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct PublishedResolver {
    capability_id: String,
    capability_version: String,
}

fn published_resolver<'de, D>(
    deserializer: D,
) -> Result<Option<PublishedResolver>, D::Error>
where
    D: serde::Deserializer<'de>,
{
    PublishedResolver::deserialize(deserializer).map(Some)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct CapabilityBinding {
    pub(crate) artifact_sha256: crate::ArtifactDigest,
    pub(crate) projection_version: u8,
    #[serde(default, deserialize_with = "projection_pin")]
    pub(crate) gol_projection_sha256: Option<ProjectionPin>,
    pub(crate) input_path: String,
    pub(crate) output_key: String,
}

pub(crate) struct ProjectionPin(String);

impl ProjectionPin {
    pub(crate) fn as_str(&self) -> &str {
        &self.0
    }
}

fn projection_pin<'de, D>(
    deserializer: D,
) -> Result<Option<ProjectionPin>, D::Error>
where
    D: serde::Deserializer<'de>,
{
    let pin = String::deserialize(deserializer)?;
    if !crate::domain::artifact::is_canonical_sha256(&pin) {
        return Err(serde::de::Error::custom("invalid projection"));
    }
    Ok(Some(ProjectionPin(pin)))
}

#[derive(Default, Deserialize)]
struct StepParameters {
    #[serde(default)]
    trigger: Trigger,
    cron: Option<String>,
    #[serde(default)]
    retry_policy: RetryPolicy,
    #[serde(flatten)]
    business: Map<String, Value>,
}

#[derive(Deserialize)]
struct RetryPolicy {
    #[serde(default)]
    max_retries: u32,
    #[serde(default = "default_retry_delay")]
    delay_seconds: f64,
}

impl Default for RetryPolicy {
    fn default() -> Self {
        Self {
            max_retries: 0,
            delay_seconds: default_retry_delay(),
        }
    }
}

fn default_retry_delay() -> f64 {
    5.0
}

impl StepDefinition {
    fn is_streaming(&self) -> bool {
        self.params.trigger == Trigger::Manual
    }

    fn accepts_union(&self) -> bool {
        self.kind == StepKind::Forward &&
            self.params.business.get("merge").and_then(Value::as_str) ==
                Some("union")
    }

    fn validate(&self) -> Result<(), PublicationError> {
        if !valid_event_string(&self.step) ||
            self.origin
                .as_ref()
                .is_some_and(|origin| !origin.is_valid()) ||
            (self.params.trigger == Trigger::Cron) !=
                self.params.cron.is_some() ||
            self.params
                .cron
                .as_ref()
                .is_some_and(|cron| cron.trim().is_empty()) ||
            self.resource_resolver.as_ref().is_some_and(|selection| {
                !valid_event_string(&selection.capability_id) ||
                    !valid_event_string(&selection.capability_version)
            }) ||
            (self.kind == StepKind::Algorithm &&
                self.capability_id
                    .as_ref()
                    .is_none_or(|id| id.trim().is_empty())) ||
            self.capability_binding.as_ref().is_some_and(|binding| {
                self.kind != StepKind::Algorithm ||
                    !matches!(
                        (
                            binding.projection_version,
                            &binding.gol_projection_sha256
                        ),
                        (1, None) | (2, Some(_))
                    )
            })
        {
            return Err(PublicationError::InvalidDefinition);
        }
        if self.kind == StepKind::Pipeline ||
            (self.is_streaming() &&
                (self.input_from.is_empty() ||
                    (self.input_from.len() != 1 &&
                        !self.accepts_union())))
        {
            return Err(PublicationError::UnsupportedStreamingGraph);
        }

        Ok(())
    }
}

/// Runtime view received from Registry under a validated tenant scope.
pub struct Publication {
    identity: PublicationId,
    definition_sha256: crate::domain::artifact::PublicationDigest,
    sources: HashMap<String, SourceRoute>,
    steps: HashMap<String, StepRoute>,
    scheduled_steps: Vec<String>,
}

impl Publication {
    /// Compiles immutable source and successor indexes from a trusted runtime
    /// artifact.
    ///
    /// Callers must obtain the definition through a tenant-scoped Registry
    /// publication endpoint. Only routing and trusted step settings are read
    /// from the artifact. Connector and runtime credentials stay with the
    /// host.
    ///
    /// # Errors
    ///
    /// Rejects invalid definitions and streaming graphs with unsupported
    /// dependencies or remaining transfers.
    pub fn from_runtime_definition(
        identity: PublicationId,
        definition: &[u8],
    ) -> Result<Self, PublicationError> {
        let value: Value = serde_json::from_slice(definition)
            .map_err(|_| PublicationError::InvalidDefinition)?;
        validate_pipeline_structure(&value)
            .map_err(|_| PublicationError::InvalidDefinition)?;
        let definition_sha256 =
            crate::domain::artifact::PublicationDigest::from_bytes(
                Sha256::digest(definition).into(),
            );
        let definition: Definition = serde_json::from_slice(definition)
            .map_err(|_| PublicationError::InvalidDefinition)?;

        Self::compile(identity, definition, definition_sha256)
    }

    fn compile(
        identity: PublicationId,
        definition: Definition,
        definition_sha256: crate::domain::artifact::PublicationDigest,
    ) -> Result<Self, PublicationError> {
        if definition.sources.len() + definition.pipeline.len() > MAX_BLOCKS {
            return Err(PublicationError::InvalidDefinition);
        }
        let mut downstream = Self::compile_edges(&definition)?;
        let sources = definition
            .sources
            .into_iter()
            .map(|source| {
                let mut entry_steps =
                    downstream.remove(&source.id).unwrap_or_default();
                if let Some(selected) = &source.ingestion_block {
                    entry_steps.retain(|step| step == selected);
                    if entry_steps.len() != 1 {
                        return Err(PublicationError::InvalidDefinition);
                    }
                }
                let source_schema_structure =
                    source.compiled_schema_structure()?;
                Ok((
                    source.id,
                    SourceRoute {
                        topic: source.topic,
                        schema_path: source.schema_path,
                        source_schema: source.source_schema,
                        source_schema_structure,
                        entry_steps,
                    },
                ))
            })
            .collect::<Result<_, PublicationError>>()?;

        let mut scheduled_steps = Vec::new();
        let mut steps = HashMap::with_capacity(definition.pipeline.len());
        let sinks: HashSet<_> = definition
            .pipeline
            .iter()
            .filter(|step| step.kind == StepKind::Sink)
            .map(|step| step.step.clone())
            .collect();
        for step in definition.pipeline {
            if step.params.trigger == Trigger::Cron {
                scheduled_steps.push(step.step.clone());
            }
            let retry_delay = Duration::try_from_secs_f64(
                step.params.retry_policy.delay_seconds,
            )
            .map_err(|_| PublicationError::InvalidDefinition)?;
            let downstream = downstream.remove(&step.step).unwrap_or_default();
            let investigation_sinks = (step.kind == StepKind::Inference &&
                step.params.business.get("investigate") ==
                    Some(&Value::Bool(true)))
            .then(|| {
                downstream
                    .iter()
                    .filter(|id| sinks.contains(*id))
                    .cloned()
                    .collect()
            });
            steps.insert(
                step.step.clone(),
                StepRoute {
                    id: crate::domain::schedule::StepId::try_from(
                        step.step.clone(),
                    )
                    .map_err(|_| PublicationError::InvalidDefinition)?,
                    definition: step,
                    downstream,
                    investigation_sinks,
                    retry_delay,
                },
            );
        }

        Ok(Self {
            identity,
            definition_sha256,
            sources,
            steps,
            scheduled_steps,
        })
    }

    fn compile_edges(
        definition: &Definition,
    ) -> Result<HashMap<String, Vec<String>>, PublicationError> {
        for source in &definition.sources {
            if !valid_event_string(&source.id) ||
                !valid_event_string(&source.topic) ||
                source.schema_path.trim().is_empty()
            {
                return Err(PublicationError::InvalidDefinition);
            }
        }

        let mut downstream: HashMap<String, Vec<String>> = HashMap::new();
        for step in &definition.pipeline {
            step.validate()?;
            if !step.is_streaming() {
                continue;
            }

            let mut seen_inputs =
                HashSet::with_capacity(step.input_from.len());
            for input in &step.input_from {
                if seen_inputs.insert(input) {
                    downstream
                        .entry(input.clone())
                        .or_default()
                        .push(step.step.clone());
                }
            }
        }

        Ok(downstream)
    }

    /// Returns the snapshot's immutable publication coordinates.
    pub fn identity(&self) -> &PublicationId {
        &self.identity
    }

    /// Returns the fingerprint of the exact trusted Registry definition.
    #[must_use]
    pub(crate) fn definition_digest(
        &self,
    ) -> &crate::domain::artifact::PublicationDigest {
        &self.definition_sha256
    }

    /// Returns the exact definition digest for transport.
    pub fn definition_sha256(&self) -> &str {
        self.definition_sha256.as_str()
    }

    /// Returns a source declared by this exact compiled publication.
    pub fn source(&self, id: &str) -> Option<&SourceRoute> {
        self.sources.get(id)
    }

    /// Iterates this publication's source bindings.
    pub fn sources(&self) -> impl Iterator<Item = (&str, &SourceRoute)> {
        self.sources.iter().map(|(id, route)| (id.as_str(), route))
    }

    /// Returns the route for a declared step.
    pub fn step(&self, id: &str) -> Option<&StepRoute> {
        self.steps.get(id)
    }

    /// Returns declared cron steps in publication order.
    pub fn scheduled_steps(&self) -> &[String] {
        &self.scheduled_steps
    }
}

/// Replaceable snapshot of trusted publications indexed by full identity.
#[derive(Default)]
pub struct PublicationCatalog {
    publications: HashMap<PublicationId, Publication>,
}

impl PublicationCatalog {
    /// Builds a snapshot without accepting duplicate execution identities.
    ///
    /// # Errors
    ///
    /// Rejects duplicate publication coordinates.
    pub fn new(
        publications: impl IntoIterator<Item = Publication>,
    ) -> Result<Self, PublicationError> {
        let mut catalog = Self::default();
        for publication in publications {
            if catalog
                .publications
                .insert(publication.identity.clone(), publication)
                .is_some()
            {
                return Err(PublicationError::DuplicatePublication);
            }
        }

        Ok(catalog)
    }

    /// Looks up a publication using all three immutable coordinates.
    pub fn get(&self, identity: &PublicationId) -> Option<&Publication> {
        self.publications.get(identity)
    }

    /// Iterates the loaded publication snapshot for subscription compilation.
    pub fn publications(&self) -> impl Iterator<Item = &Publication> {
        self.publications.values()
    }
}

#[cfg(test)]
#[path = "../../tests/unit/publication/definition.rs"]
mod tests;
