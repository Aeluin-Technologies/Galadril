//! GraphQL schema definition mapping to application use cases with FGAC.

use std::pin::Pin;
use std::sync::Arc;

use futures::{Stream, StreamExt as _};
use juniper::{
    FieldError, FieldResult, RootNode, graphql_object, graphql_scalar,
    graphql_subscription,
};
use serde_json::Value;

use super::{administration as admin_types, capabilities, gol, pengolo};
use crate::adapters::inbound::graphql::context::AppContext;
use crate::application::ports::audit_store::{
    AuditEvent, AuditFilter, AuditOutcome,
};
use crate::application::ports::control_plane_store::{
    PipelineExecution, PipelineOntologyBinding,
};
use crate::application::ports::conversation_agent::{
    AgentChunk, AgentModelCatalog,
};
use crate::application::ports::conversation_store::{
    AttachmentKind, Conversation, ConversationMessage, MessageAttachment,
};
use crate::application::ports::iam_store::{
    IamRole, IamUser, RoleAssignment, UserMutationDenied,
};
use crate::application::ports::pipeline_store::PipelineDefinition;
use crate::application::usecases::control_plane::models::AdminAction;
use crate::application::usecases::gol::analytics::Analysis;
use crate::application::usecases::iam_admin::{
    DataDomainGrant, DataDomainGrantRequest,
};
use crate::application::usecases::identity::IdentityUnavailable;
use crate::application::usecases::search::{
    EmbeddingSearch, GlobalSearchHit, StructuredSearchQuery,
};
use crate::application::usecases::uploads::{
    Origin, StageScope, UploadDestination,
};

fn pengolo_actor(
    ctx: &AppContext,
) -> FieldResult<crate::application::usecases::pengolo::Principal<'_>> {
    ctx.verify_authentication()?;
    Ok(crate::application::usecases::pengolo::Principal {
        tenant: &ctx.tenant_id,
        user: &ctx.user_id,
        context: &ctx.authz_context,
    })
}

fn pengolo_result<T: serde::Serialize, U: serde::de::DeserializeOwned>(
    result: anyhow::Result<T>,
) -> FieldResult<U> {
    result
        .and_then(|value| serde_json::to_value(value).map_err(Into::into))
        .and_then(|value| serde_json::from_value(value).map_err(Into::into))
        .map_err(|error| pengolo_error(&error))
}

fn upload_error(error: &anyhow::Error) -> FieldError {
    // Do not surface database errors, object URLs or parser exceptions.
    let (message, code) = match error.to_string().as_str() {
        "Authorization denied" => ("Authorization denied", "FORBIDDEN"),
        "Invalid scenario replay" => {
            ("Invalid scenario replay", "INVALID_REPLAY")
        },
        "Upload quota exhausted" => ("Upload quota exhausted", "UPLOAD_QUOTA"),
        "Upload inspection failed" => {
            ("Upload inspection failed", "INSPECTION_FAILED")
        },
        "Upload contract changed" | "Upload destination unavailable" => {
            ("Upload destination unavailable", "DESTINATION_UNAVAILABLE")
        },
        "Upload no longer transferable" |
        "Conflicting upload reservation" |
        "Concurrent upload change" => {
            ("Upload reservation changed", "CONFLICT")
        },
        _ => ("Upload unavailable", "UPLOAD_UNAVAILABLE"),
    };
    FieldError::new(message, juniper::graphql_value!({"code":code}))
}

fn pengolo_error(error: &anyhow::Error) -> FieldError {
    match error.to_string().as_str() {
        "Upload quota exhausted" => return upload_error(error),
        "Document contract changed" |
        "Document scope unavailable" |
        "Document not accepted" => {
            return FieldError::new(
                "Upload destination unavailable",
                juniper::graphql_value!({"code":"DESTINATION_UNAVAILABLE"}),
            );
        },
        _ => {},
    }
    tracing::warn!(event.name = "pengolo.request.refused");
    FieldError::new(
        "Pengolo resource unavailable or request rejected",
        juniper::graphql_value!({"code":"REQUEST_FAILED"}),
    )
}

fn pengolo_input<T: serde::Serialize>(input: T) -> FieldResult<Value> {
    serde_json::to_value(input)
        .map_err(|_| FieldError::from("Invalid Pengolo input"))
}

/// A custom GraphQL scalar to represent dynamic JSON objects.
///
/// We deliberately accept JSON as a string in GraphQL inputs to avoid
/// ambiguous input coercions, but output uses Juniper's displayable scalar
/// conversion.
#[derive(Debug, Clone)]
#[graphql_scalar(
    name = "JSON",
    description = "Dynamic JSON scalar for heterogeneous data",
    with = dynamic_json_scalar
)]
pub struct DynamicJson(pub Value);

#[derive(Debug, Clone, Copy, juniper::GraphQLEnum)]
#[graphql(name = "DataDomainGrant")]
pub enum GqlDataDomainGrant {
    Ingest,
    Read,
}

impl From<GqlDataDomainGrant> for DataDomainGrant {
    fn from(value: GqlDataDomainGrant) -> Self {
        match value {
            GqlDataDomainGrant::Ingest => Self::Ingest,
            GqlDataDomainGrant::Read => Self::Read,
        }
    }
}

mod dynamic_json_scalar {
    use juniper::{ParseScalarResult, ScalarToken, ScalarValue};

    use super::DynamicJson;

    /// Converts a JSON value into Juniper's configured output scalar.
    pub fn to_output<S: ScalarValue>(v: &DynamicJson) -> S {
        S::from_displayable_non_static(&v.0)
    }

    /// Parses JSON from the schema's explicit string input representation.
    pub fn from_input<S: ScalarValue>(
        v: &juniper::Scalar<S>,
    ) -> Result<DynamicJson, String> {
        v.try_as_str()
            .ok_or_else(|| format!("Expected a string for JSON, found: {}", v))
            .and_then(|s| serde_json::from_str(s).map_err(|e| e.to_string()))
            .map(DynamicJson)
    }

    /// Parses one scalar token as the JSON string representation.
    pub fn parse_token<S: ScalarValue>(
        value: ScalarToken<'_>,
    ) -> ParseScalarResult<S> {
        <String as juniper::ParseScalarValue<S>>::from_str(value)
    }
}

#[derive(juniper::GraphQLInputObject)]
#[graphql(name = "EvidenceFilter")]
pub struct GqlEvidenceFilter {
    from_ms: pengolo::Long,
    until_ms: pengolo::Long,
    originator: Option<String>,
    participant: Option<String>,
    correlation_id: Option<String>,
    document_id: Option<String>,
    ontology_id: Option<String>,
}

/// Search hit result (permission-filtered).
pub struct GqlSearchHit {
    entity_id: String,
    metadata: Value,
}

#[graphql_object(name = "SearchHit", context = AppContext)]
impl GqlSearchHit {
    /// Returns the tenant-local entity identifier.
    fn entity_id(&self) -> &str {
        &self.entity_id
    }

    /// Returns the current state metadata associated with the hit.
    fn metadata(&self) -> DynamicJson {
        DynamicJson(self.metadata.clone())
    }
}

/// Global search hit (union-like object).
///
/// We avoid GraphQL unions to keep the client experience simple (Palantir-like
/// “single table” results). The client can branch on `kind`.
pub struct GqlGlobalSearchHit {
    kind: String,
    embedding_profile: Option<String>,

    entity_id: Option<String>,

    event_id: Option<String>,
    event_type: Option<String>,

    modality: Option<String>,

    /// Unix milliseconds encoded as f64 to satisfy Juniper scalar support.
    created_at_ms: Option<f64>,
    event_time_ms: Option<f64>,

    /// Embedding distance/similarity score (f64 for Juniper).
    score: Option<f64>,

    payload: Value,
}

#[derive(juniper::GraphQLObject)]
#[graphql(name = "SearchPage", context = AppContext)]
pub struct GqlSearchPage {
    items: Vec<GqlGlobalSearchHit>,
    after: Option<String>,
    navigation: Vec<GqlNavigationHit>,
}

#[derive(juniper::GraphQLObject)]
#[graphql(name = "NavigationHit", context = AppContext)]
pub struct GqlNavigationHit {
    id: String,
    kind: String,
    href: String,
    label: String,
    description: String,
    score: i32,
}

#[derive(juniper::GraphQLInputObject)]
#[graphql(name = "StructuredSearchInput")]
pub struct GqlStructuredSearchInput {
    pub text: Option<String>,
    pub entity_id: Option<String>,
    pub event_type: Option<String>,
    pub modality: Option<String>,
    pub limit: Option<i32>,
}

#[graphql_object(name = "GlobalSearchHit", context = AppContext)]
impl GqlGlobalSearchHit {
    /// Returns the stable variant discriminator.
    fn kind(&self) -> &str {
        &self.kind
    }

    /// Returns the entity identifier for entity and embedding hits.
    fn entity_id(&self) -> Option<&str> {
        self.entity_id.as_deref()
    }

    /// Returns the event identifier for event hits.
    fn event_id(&self) -> Option<&str> {
        self.event_id.as_deref()
    }

    /// Returns the event type for event hits.
    fn event_type(&self) -> Option<&str> {
        self.event_type.as_deref()
    }

    /// Returns the Registry space within which the distance is meaningful.
    fn embedding_profile(&self) -> Option<&str> {
        self.embedding_profile.as_deref()
    }

    /// Returns the embedding modality for embedding hits.
    fn modality(&self) -> Option<&str> {
        self.modality.as_deref()
    }

    /// Returns creation time in Unix milliseconds when available.
    fn created_at_ms(&self) -> Option<f64> {
        self.created_at_ms
    }

    /// Returns event time in Unix milliseconds when available.
    fn event_time_ms(&self) -> Option<f64> {
        self.event_time_ms
    }

    /// Returns the embedding score when available.
    fn score(&self) -> Option<f64> {
        self.score
    }

    /// Returns the domain payload for the selected hit variant.
    fn payload(&self) -> DynamicJson {
        DynamicJson(self.payload.clone())
    }
}

/// Graph node for relations results.
pub struct GqlGraphNode {
    id: String,
    label: String,
    properties: Value,
    ontology_ref: Option<GqlGolReference>,
}

pub struct GqlGolReference(
    crate::application::ports::relations_store::GolReference,
);

#[graphql_object(name = "GraphGolReference", context = AppContext)]
impl GqlGolReference {
    fn tenant_id(&self) -> &str {
        &self.0.tenant_id
    }

    fn ontology_id(&self) -> &str {
        &self.0.ontology_id
    }

    fn ontology_version(&self) -> &str {
        &self.0.ontology_version
    }

    fn source_revision(&self) -> &str {
        &self.0.source_revision
    }

    fn generation_id(&self) -> &str {
        &self.0.generation_id
    }

    fn symbol_key(&self) -> &str {
        &self.0.symbol_key
    }

    fn symbol_kind(&self) -> &str {
        &self.0.symbol_kind
    }
}

#[graphql_object(name = "GraphNode", context = AppContext)]
impl GqlGraphNode {
    /// Returns the graph node identifier.
    fn id(&self) -> &str {
        &self.id
    }

    /// Returns the graph node label.
    fn label(&self) -> &str {
        &self.label
    }

    /// Returns the structural role independently of business classification.
    fn kind(&self) -> &str {
        &self.label
    }

    /// Returns immutable Registry provenance when this projection permits it.
    fn ontology_ref(&self) -> Option<&GqlGolReference> {
        self.ontology_ref.as_ref()
    }

    /// Returns the graph node properties.
    fn properties(&self) -> DynamicJson {
        DynamicJson(self.properties.clone())
    }
}

/// Graph edge for relations results.
pub struct GqlGraphEdge {
    from_id: String,
    to_id: String,
    label: String,
    properties: Value,
}

#[graphql_object(name = "GraphEdge", context = AppContext)]
impl GqlGraphEdge {
    /// Returns the source node identifier.
    #[graphql(name = "fromId")]
    fn source_id(&self) -> &str {
        &self.from_id
    }

    /// Returns the destination node identifier.
    fn to_id(&self) -> &str {
        &self.to_id
    }

    /// Returns the graph edge label.
    fn label(&self) -> &str {
        &self.label
    }

    /// Returns the graph edge properties.
    fn properties(&self) -> DynamicJson {
        DynamicJson(self.properties.clone())
    }
}

pub struct GqlGraphSubgraph {
    nodes: Vec<GqlGraphNode>,
    edges: Vec<GqlGraphEdge>,
}

#[derive(Debug, Clone, Copy, juniper::GraphQLEnum)]
#[graphql(name = "AttachmentKind")]
pub enum GqlAttachmentKind {
    Image,
    Audio,
    Document,
}

/// Cursor batches expose persisted content and terminal state for
/// reconnection.
#[derive(juniper::GraphQLObject)]
pub struct GqlGenerationEvent {
    sequence: i32,
    kind: String,
    content: String,
}

impl From<GqlAttachmentKind> for AttachmentKind {
    /// Converts the public enum into the canonical persistence value.
    fn from(value: GqlAttachmentKind) -> Self {
        match value {
            GqlAttachmentKind::Image => Self::Image,
            GqlAttachmentKind::Audio => Self::Audio,
            GqlAttachmentKind::Document => Self::Document,
        }
    }
}

#[derive(juniper::GraphQLInputObject)]
#[graphql(name = "MessageAttachmentInput")]
pub struct GqlMessageAttachmentInput {
    pub object_key: String,
    pub kind: GqlAttachmentKind,
    pub file_name: Option<String>,
    pub content_type: Option<String>,
    pub size_bytes: Option<i32>,
}

#[derive(juniper::GraphQLObject)]
#[graphql(name = "ScribeModel")]
pub struct GqlScribeModel {
    alias: String,
    provider: String,
    model: String,
    reasoning_efforts: Vec<String>,
    default_reasoning_effort: Option<String>,
}

#[derive(juniper::GraphQLObject)]
#[graphql(name = "ScribeModelCatalog")]
pub struct GqlScribeModelCatalog {
    default_model: Option<String>,
    models: Vec<GqlScribeModel>,
}

impl From<AgentModelCatalog> for GqlScribeModelCatalog {
    fn from(catalog: AgentModelCatalog) -> Self {
        Self {
            default_model: catalog.default_model,
            models: catalog
                .models
                .into_iter()
                .map(|model| GqlScribeModel {
                    alias: model.alias,
                    provider: model.provider,
                    model: model.model,
                    reasoning_efforts: model.reasoning_efforts,
                    default_reasoning_effort: model.default_reasoning_effort,
                })
                .collect(),
        }
    }
}

pub struct GqlMessageAttachment(MessageAttachment);

#[graphql_object(name = "MessageAttachment", context = AppContext)]
impl GqlMessageAttachment {
    /// Returns the durable S3 object key, never a reusable signed URL.
    fn object_key(&self) -> &str {
        &self.0.object_key
    }

    /// Returns the explicit media kind supported by Scribe.
    fn kind(&self) -> GqlAttachmentKind {
        match self.0.kind {
            AttachmentKind::Image => GqlAttachmentKind::Image,
            AttachmentKind::Audio => GqlAttachmentKind::Audio,
            AttachmentKind::Document => GqlAttachmentKind::Document,
        }
    }

    /// Returns the original display name when supplied.
    fn file_name(&self) -> Option<&str> {
        self.0.file_name.as_deref()
    }

    /// Returns the S3-verified media type when supplied.
    fn content_type(&self) -> Option<&str> {
        self.0.content_type.as_deref()
    }

    /// Returns the bounded attachment size as a GraphQL float.
    fn size_bytes(&self) -> Option<f64> {
        self.0.size_bytes.map(|size| size as f64)
    }
}

pub struct GqlConversationMessage(ConversationMessage);

#[graphql_object(name = "ConversationMessage", context = AppContext)]
impl GqlConversationMessage {
    /// Returns the immutable message identifier.
    fn message_id(&self) -> &str {
        &self.0.message_id
    }

    /// Returns the canonical participant role.
    fn role(&self) -> &str {
        self.0.role.as_str()
    }

    /// Returns the current message content projection.
    fn content(&self) -> &str {
        &self.0.content
    }

    /// Returns the model alias used for an AI turn when available.
    fn model_alias(&self) -> Option<&str> {
        self.0.model_alias.as_deref()
    }

    /// Returns the terminal or pending message status.
    fn status(&self) -> &str {
        self.0.status.as_str()
    }

    /// Returns the optimistic revision as a lossless decimal string.
    fn revision(&self) -> String {
        self.0.revision.to_string()
    }

    /// Returns the principal that caused the message to be persisted.
    fn created_by(&self) -> &str {
        &self.0.created_by
    }

    /// Returns durable attachment metadata without signed URLs.
    fn attachments(&self) -> Vec<GqlMessageAttachment> {
        self.0
            .attachments
            .iter()
            .cloned()
            .map(GqlMessageAttachment)
            .collect()
    }

    /// Returns message creation time in Unix milliseconds.
    fn created_at_ms(&self) -> f64 {
        i64_ms_to_f64(self.0.created_at_ms)
    }

    /// Returns the most recent update time in Unix milliseconds.
    fn updated_at_ms(&self) -> f64 {
        i64_ms_to_f64(self.0.updated_at_ms)
    }

    /// Returns soft-deletion time for explicitly requested history.
    fn deleted_at_ms(&self) -> Option<f64> {
        self.0.deleted_at_ms.map(i64_ms_to_f64)
    }
}

pub struct GqlConversation(Conversation);

#[graphql_object(name = "Conversation", context = AppContext)]
impl GqlConversation {
    /// Returns the immutable conversation identifier.
    fn conversation_id(&self) -> &str {
        &self.0.conversation_id
    }

    /// Returns the principal that owns the conversation.
    fn owner_id(&self) -> &str {
        &self.0.owner_id
    }

    /// Returns the current human-readable title.
    fn title(&self) -> &str {
        &self.0.title
    }

    /// Returns the optimistic revision as a lossless decimal string.
    fn revision(&self) -> String {
        self.0.revision.to_string()
    }

    /// Returns an active user message ID while Scribe is generating.
    fn active_generation_id(&self) -> Option<&str> {
        self.0.active_generation_id.as_deref()
    }

    /// Returns the current ordered message projection.
    fn messages(&self) -> Vec<GqlConversationMessage> {
        self.0
            .messages
            .iter()
            .cloned()
            .map(GqlConversationMessage)
            .collect()
    }

    /// Returns conversation creation time in Unix milliseconds.
    fn created_at_ms(&self) -> f64 {
        i64_ms_to_f64(self.0.created_at_ms)
    }

    /// Returns the most recent update time in Unix milliseconds.
    fn updated_at_ms(&self) -> f64 {
        i64_ms_to_f64(self.0.updated_at_ms)
    }
}

pub struct GqlPipelineDefinition(PipelineDefinition);

#[derive(juniper::GraphQLObject)]
#[graphql(name = "PipelineRevision")]
pub struct GqlPipelineRevision {
    revision_id: String,
    name: String,
    message: String,
    author_id: String,
    updated_at_ms: f64,
}

#[derive(juniper::GraphQLObject)]
#[graphql(name = "PipelineHistory")]
pub struct GqlPipelineHistory {
    items: Vec<GqlPipelineRevision>,
    after: Option<String>,
}

#[derive(juniper::GraphQLObject)]
#[graphql(name = "PipelineComposition")]
pub struct GqlPipelineComposition {
    definition: DynamicJson,
    blocks: i32,
    transfers: i32,
}

#[graphql_object(name = "PipelineDefinition", context = AppContext)]
impl GqlPipelineDefinition {
    /// Compares a readable immutable revision with this authorized workspace
    /// snapshot.
    async fn comparison(
        &self,
        #[graphql(context)] ctx: &AppContext,
        revision_id: String,
        branch: Option<String>,
    ) -> FieldResult<DynamicJson> {
        ctx.verify_authentication()?;
        let base = ctx
            .pipelines
            .read(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &self.0.pipeline_id,
                Some(&revision_id),
            )
            .await
            .map_err(pipeline_error)?
            .ok_or_else(|| {
                pipeline_error(anyhow::anyhow!("Revision unavailable"))
            })?;
        let branch = branch.as_deref().unwrap_or("main");
        let before = if branch == "main" {
            &base.definition
        } else {
            &base
                .authoring
                .branches
                .get(branch)
                .ok_or_else(|| {
                    pipeline_error(anyhow::anyhow!("Branch unavailable"))
                })?
                .definition
        };
        let after = if branch == "main" {
            &self.0.definition
        } else {
            &self
                .0
                .authoring
                .branches
                .get(branch)
                .ok_or_else(|| {
                    pipeline_error(anyhow::anyhow!("Branch unavailable"))
                })?
                .definition
        };
        let changes =
            galadril_registry::authoring::compare_definitions(before, after)
                .map_err(pipeline_error)?;
        Ok(DynamicJson(
            serde_json::to_value(changes)
                .map_err(|error| pipeline_error(error.into()))?,
        ))
    }

    /// Computes a merge preview without writing or resolving any conflict
    /// implicitly.
    #[expect(
        clippy::needless_pass_by_value,
        reason = "Juniper provides owned GraphQL string arguments"
    )]
    fn merge_preview(
        &self,
        source_branch: String,
        resolutions: DynamicJson,
    ) -> FieldResult<DynamicJson> {
        let branch =
            self.0.authoring.branches.get(&source_branch).ok_or_else(
                || pipeline_error(anyhow::anyhow!("Branch unavailable")),
            )?;
        let resolutions =
            serde_json::from_value(resolutions.0).map_err(|_| {
                pipeline_error(anyhow::anyhow!("Invalid resolutions"))
            })?;
        let preview = galadril_registry::authoring::merge_definitions(
            &branch.base_definition,
            &self.0.definition,
            &branch.definition,
            &resolutions,
        )
        .map_err(pipeline_error)?;
        Ok(DynamicJson(
            serde_json::to_value(preview)
                .map_err(|error| pipeline_error(error.into()))?,
        ))
    }

    /// Rebases unsaved edits against one current snapshot while retaining the
    /// old revision.
    async fn rebase_preview(
        &self,
        #[graphql(context)] ctx: &AppContext,
        base_revision_id: String,
        branch: String,
        definition: DynamicJson,
        resolutions: DynamicJson,
    ) -> FieldResult<DynamicJson> {
        ctx.verify_authentication()?;
        galadril_registry::authoring::validate_draft(&definition.0)
            .map_err(pipeline_error)?;
        let base = ctx
            .pipelines
            .read(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &self.0.pipeline_id,
                Some(&base_revision_id),
            )
            .await
            .map_err(pipeline_error)?
            .ok_or_else(|| {
                pipeline_error(anyhow::anyhow!("Revision unavailable"))
            })?;
        let before = if branch == "main" {
            &base.definition
        } else {
            &base
                .authoring
                .branches
                .get(&branch)
                .ok_or_else(|| {
                    pipeline_error(anyhow::anyhow!("Branch unavailable"))
                })?
                .definition
        };
        let current = if branch == "main" {
            &self.0.definition
        } else {
            &self
                .0
                .authoring
                .branches
                .get(&branch)
                .ok_or_else(|| {
                    pipeline_error(anyhow::anyhow!("Branch unavailable"))
                })?
                .definition
        };
        let resolutions =
            serde_json::from_value(resolutions.0).map_err(|_| {
                pipeline_error(anyhow::anyhow!("Invalid resolutions"))
            })?;
        let preview = galadril_registry::authoring::merge_definitions(
            before,
            current,
            &definition.0,
            &resolutions,
        )
        .map_err(pipeline_error)?;
        Ok(DynamicJson(
            serde_json::to_value(preview)
                .map_err(|error| pipeline_error(error.into()))?,
        ))
    }

    /// Returns versioned branches and review provenance without changing
    /// runtime state.
    fn authoring(&self) -> FieldResult<DynamicJson> {
        Ok(DynamicJson(
            serde_json::to_value(&self.0.authoring)
                .map_err(|error| pipeline_error(error.into()))?,
        ))
    }

    /// Lists branch names without returning complete draft documents in
    /// library queries.
    fn branch_names(&self) -> Vec<&str> {
        std::iter::once("main")
            .chain(self.0.authoring.branches.keys().map(String::as_str))
            .collect()
    }

    /// Reports the deployed runtime pin separately from the published release.
    fn lifecycle(&self) -> &str {
        use galadril_registry::authoring::definition_hash;
        let hash = definition_hash(&self.0.definition).ok();
        if let Some(release) = &self.0.authoring.release &&
            hash.as_ref() == Some(&release.definition_hash)
        {
            if self.0.published_revision_id.as_deref() ==
                Some(release.revision_id.as_str())
            {
                "deployed"
            } else {
                "published"
            }
        } else if self.0.authoring.approval.as_ref().is_some_and(|review| {
            hash.as_ref() == Some(&review.definition_hash)
        }) {
            "approved"
        } else {
            "draft"
        }
    }

    /// Traverses only immutable revisions of a currently readable pipeline.
    async fn history(
        &self,
        #[graphql(context)] ctx: &AppContext,
        after: Option<String>,
    ) -> FieldResult<GqlPipelineHistory> {
        ctx.verify_authentication()?;
        let mut next =
            Some(after.unwrap_or_else(|| self.0.head_revision_id.clone()));
        let mut seen = std::collections::HashSet::new();
        let mut items = Vec::with_capacity(20);
        while let Some(revision) = next.take() {
            if !seen.insert(revision.clone()) {
                return Err(pipeline_error(anyhow::anyhow!(
                    "Invalid revision chain"
                )));
            }
            let value = ctx
                .pipelines
                .read(
                    &ctx.tenant_id,
                    &ctx.user_id,
                    &ctx.authz_context,
                    &self.0.pipeline_id,
                    Some(&revision),
                )
                .await
                .map_err(pipeline_error)?
                .ok_or_else(|| {
                    pipeline_error(anyhow::anyhow!("Revision unavailable"))
                })?;
            next = value.previous_revision_id;
            items.push(GqlPipelineRevision {
                revision_id: revision,
                name: value.name,
                message: value.message,
                author_id: value.author_id,
                updated_at_ms: i64_ms_to_f64(value.updated_at_ms),
            });
            if items.len() == 20 {
                break;
            }
        }
        Ok(GqlPipelineHistory { items, after: next })
    }

    /// Returns the tenant-unique pipeline identifier.
    fn pipeline_id(&self) -> &str {
        &self.0.pipeline_id
    }

    /// Returns the canonical name used by `platform/pipeline`.
    fn name(&self) -> &str {
        &self.0.name
    }

    /// Returns the principal that owns the pipeline.
    fn owner_id(&self) -> &str {
        &self.0.owner_id
    }

    /// Returns the current immutable authoring head.
    fn head_revision_id(&self) -> &str {
        &self.0.head_revision_id
    }

    /// Returns the revision currently published to runtime discovery.
    fn published_revision_id(&self) -> Option<&str> {
        self.0.published_revision_id.as_deref()
    }

    /// Returns the current validated pipeline definition.
    fn definition(&self) -> DynamicJson {
        DynamicJson(self.0.definition.clone())
    }

    /// Returns the author of the current head revision.
    fn author_id(&self) -> &str {
        &self.0.author_id
    }

    /// Returns the provenance message for the current head revision.
    fn message(&self) -> &str {
        &self.0.message
    }

    /// Returns creation time in Unix milliseconds.
    fn created_at_ms(&self) -> f64 {
        i64_ms_to_f64(self.0.created_at_ms)
    }

    /// Returns the current ref update time in Unix milliseconds.
    fn updated_at_ms(&self) -> f64 {
        i64_ms_to_f64(self.0.updated_at_ms)
    }
}

pub struct GqlUser(IamUser);

#[graphql_object(name = "User", context = AppContext)]
impl GqlUser {
    /// Display attributes never participate in authentication or account
    /// linking.
    fn display_name(&self) -> Option<&str> {
        self.0.display_name.as_deref()
    }

    /// Returns the provider's display email without granting identity
    /// authority.
    fn email(&self) -> Option<&str> {
        self.0.email.as_deref()
    }

    /// Returns the stable tenant user identifier.
    fn user_id(&self) -> &str {
        &self.0.user_id
    }

    /// Reports whether identity verification currently accepts the user.
    fn is_active(&self) -> bool {
        self.0.is_active
    }

    /// Returns creation time in Unix milliseconds.
    fn created_at_ms(&self) -> f64 {
        i64_ms_to_f64(self.0.created_at_ms)
    }

    /// Returns the most recent administrative update time.
    fn updated_at_ms(&self) -> f64 {
        i64_ms_to_f64(self.0.updated_at_ms)
    }
}

pub struct GqlRole(IamRole);

#[derive(juniper::GraphQLObject)]
#[graphql(name = "UserPage", context = AppContext)]
pub struct GqlUserPage {
    pub items: Vec<GqlUser>,
    pub after: Option<String>,
}

pub struct GqlRolePage {
    items: Vec<GqlRole>,
    after: Option<String>,
}

#[graphql_object(name = "RolePage", context = AppContext)]
impl GqlRolePage {
    fn items(&self) -> &[GqlRole] {
        &self.items
    }

    fn after(&self) -> Option<&str> {
        self.after.as_deref()
    }

    /// Resolve only memberships requested for these visible roles, without
    /// listing the tenant.
    async fn assigned_roles(
        &self,
        #[graphql(context)] ctx: &AppContext,
        user_id: String,
    ) -> FieldResult<Vec<String>> {
        let assigned = ctx
            .iam_admin
            .assigned_roles(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &user_id,
            )
            .await
            .map_err(administration_error)?;
        Ok(self
            .items
            .iter()
            .filter(|role| assigned.contains(&role.0.role_name))
            .map(|role| role.0.role_name.clone())
            .collect())
    }
}

#[graphql_object(name = "Role", context = AppContext)]
impl GqlRole {
    /// Exposes presentation metadata while role_name remains the stable
    /// identity.
    fn display_name(&self) -> Option<&str> {
        self.0.display_name.as_deref()
    }

    /// Returns the stable tenant role name.
    fn role_name(&self) -> &str {
        &self.0.role_name
    }

    /// Returns creation time in Unix milliseconds.
    fn created_at_ms(&self) -> f64 {
        i64_ms_to_f64(self.0.created_at_ms)
    }

    /// Returns the most recent administrative update time.
    fn updated_at_ms(&self) -> f64 {
        i64_ms_to_f64(self.0.updated_at_ms)
    }
}

pub struct GqlRoleAssignment(RoleAssignment);

#[graphql_object(name = "RoleAssignment", context = AppContext)]
impl GqlRoleAssignment {
    /// Returns the assigned tenant user identifier.
    fn user_id(&self) -> &str {
        &self.0.user_id
    }

    /// Returns the assigned tenant role name.
    fn role_name(&self) -> &str {
        &self.0.role_name
    }

    /// Returns assignment creation time in Unix milliseconds.
    fn created_at_ms(&self) -> f64 {
        i64_ms_to_f64(self.0.created_at_ms)
    }
}

#[derive(Debug, Clone, Copy, juniper::GraphQLEnum)]
#[graphql(name = "AuditOutcome")]
pub enum GqlAuditOutcome {
    Attempted,
    Succeeded,
    Failed,
    Denied,
}

impl From<GqlAuditOutcome> for AuditOutcome {
    /// Converts a public filter value into the canonical audit outcome.
    fn from(value: GqlAuditOutcome) -> Self {
        match value {
            GqlAuditOutcome::Attempted => Self::Attempted,
            GqlAuditOutcome::Succeeded => Self::Succeeded,
            GqlAuditOutcome::Failed => Self::Failed,
            GqlAuditOutcome::Denied => Self::Denied,
        }
    }
}

impl From<AuditOutcome> for GqlAuditOutcome {
    /// Converts a persisted outcome into the public GraphQL enum.
    fn from(value: AuditOutcome) -> Self {
        match value {
            AuditOutcome::Attempted => Self::Attempted,
            AuditOutcome::Succeeded => Self::Succeeded,
            AuditOutcome::Failed => Self::Failed,
            AuditOutcome::Denied => Self::Denied,
        }
    }
}

#[derive(juniper::GraphQLInputObject)]
#[graphql(name = "AuditEventFilter")]
pub struct GqlAuditEventFilter {
    pub action: Option<String>,
    pub resource_type: Option<String>,
    pub resource_id: Option<String>,
    pub outcome: Option<GqlAuditOutcome>,
}

impl From<GqlAuditEventFilter> for AuditFilter {
    /// Converts optional public filters without widening their semantics.
    fn from(value: GqlAuditEventFilter) -> Self {
        Self {
            action: value.action,
            resource_type: value.resource_type,
            resource_id: value.resource_id,
            outcome: value.outcome.map(AuditOutcome::from),
        }
    }
}

pub struct GqlAuditEvent(AuditEvent);

#[graphql_object(name = "AuditEvent", context = AppContext)]
impl GqlAuditEvent {
    /// Returns the immutable audit event identifier.
    fn audit_id(&self) -> &str {
        &self.0.audit_id
    }

    /// Returns the identifier shared by attempt and terminal outcomes.
    fn operation_id(&self) -> &str {
        &self.0.operation_id
    }

    /// Returns the authenticated actor category.
    fn actor_type(&self) -> &str {
        &self.0.actor_type
    }

    /// Returns the authenticated actor identifier.
    fn actor_id(&self) -> &str {
        &self.0.actor_id
    }

    /// Returns the canonical sensitive action name.
    fn action(&self) -> &str {
        &self.0.action
    }

    /// Returns the affected resource category.
    fn resource_type(&self) -> &str {
        &self.0.resource_type
    }

    /// Returns the affected tenant-local resource identifier.
    fn resource_id(&self) -> &str {
        &self.0.resource_id
    }

    /// Returns the attempted or terminal operation outcome.
    fn outcome(&self) -> GqlAuditOutcome {
        self.0.outcome.into()
    }

    /// Returns a bounded failure classification without raw errors.
    fn failure_kind(&self) -> Option<&str> {
        self.0.failure_kind.as_deref()
    }

    /// Returns the request correlation identifier.
    fn request_id(&self) -> &str {
        &self.0.request_id
    }

    /// Returns the distributed trace identifier when available.
    fn trace_id(&self) -> Option<&str> {
        self.0.trace_id.as_deref()
    }

    /// Returns the immutable revision identifier when applicable.
    fn revision_id(&self) -> Option<&str> {
        self.0.revision_id.as_deref()
    }

    /// Returns the immutable publication identifier when applicable.
    fn publication_id(&self) -> Option<&str> {
        self.0.publication_id.as_deref()
    }

    /// Returns bounded, non-sensitive action metadata.
    fn details(&self) -> DynamicJson {
        DynamicJson(self.0.details.clone())
    }

    /// Returns occurrence time in Unix milliseconds.
    fn occurred_at_ms(&self) -> f64 {
        i64_ms_to_f64(self.0.occurred_at_ms)
    }
}

pub struct GqlPipelineOntologyBinding(PipelineOntologyBinding);

#[graphql_object(name = "PipelineOntologyBinding", context = AppContext)]
impl GqlPipelineOntologyBinding {
    /// Returns the bound pipeline identifier.
    fn pipeline_id(&self) -> &str {
        &self.0.pipeline_id
    }

    /// Returns the bound pipeline block identifier.
    fn block_id(&self) -> &str {
        &self.0.block_id
    }

    /// Returns the production ontology identifier.
    fn ontology_id(&self) -> &str {
        &self.0.ontology_id
    }

    /// Pins symbol selections to the exact compiled generation.
    fn generation(&self) -> &str {
        &self.0.generation
    }

    /// Preserves immutable source provenance for consumers.
    fn source_revision(&self) -> &str {
        &self.0.source_revision
    }

    /// Returns already-admitted canonical symbol keys.
    fn symbols(&self) -> &[String] {
        &self.0.symbols
    }

    /// Returns the binding update time in Unix milliseconds.
    fn updated_at_ms(&self) -> f64 {
        i64_ms_to_f64(self.0.updated_at_ms)
    }
}

pub struct GqlPipelineExecution(PipelineExecution);

fn valid_reference(value: &str) -> bool {
    (1..=128).contains(&value.len()) &&
        value.bytes().all(|byte| {
            byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_')
        })
}

fn execution_source_metadata(result: &Value) -> Option<&Value> {
    let record = result.pointer("/output/record")?;
    let metadata = record
        .pointer("/raw_payload/metadata")
        .or_else(|| record.get("metadata"))?;
    metadata
        .get("resource_reference")
        .filter(|item| item.get("version").and_then(Value::as_u64) == Some(1))
}

#[graphql_object(name = "PipelineExecution", context = AppContext)]
impl GqlPipelineExecution {
    /// Keeps lineage views from downloading the full execution payload.
    fn source_storage_path(&self) -> Option<&str> {
        self.0
            .result
            .as_ref()?
            .pointer("/output/record/storage_path")?
            .as_str()
            .filter(|value| value.len() <= 4096)
    }

    /// Opaque collection reference for lineage, never an authorization input.
    fn source_collection_id(&self) -> Option<&str> {
        execution_source_metadata(self.0.result.as_ref()?)?
            .get("collection_id")?
            .as_str()
            .filter(|value| valid_reference(value))
    }

    /// Opaque resource reference for lineage.
    fn source_resource_id(&self) -> Option<&str> {
        execution_source_metadata(self.0.result.as_ref()?)?
            .get("resource_id")?
            .as_str()
            .filter(|value| valid_reference(value))
    }

    /// Returns the durable idempotency key.
    fn idempotency_key(&self) -> &str {
        &self.0.idempotency_key
    }

    /// Returns the originating pipeline command identifier.
    fn command_id(&self) -> &str {
        &self.0.command_id
    }

    /// Returns the cross-service correlation identifier.
    fn correlation_id(&self) -> &str {
        &self.0.correlation_id
    }

    /// Returns the executed pipeline identifier.
    fn pipeline_id(&self) -> &str {
        &self.0.pipeline_id
    }

    /// Returns the executed pipeline step.
    fn step(&self) -> &str {
        &self.0.step
    }

    /// Returns the durable execution status.
    fn status(&self) -> &str {
        &self.0.status
    }

    /// Returns the current execution attempt number.
    fn attempt(&self) -> i32 {
        self.0.attempt
    }

    /// Returns lease expiry in Unix milliseconds.
    fn lease_expires_at_ms(&self) -> f64 {
        i64_ms_to_f64(self.0.lease_expires_at_ms)
    }

    /// Returns the terminal execution result when available.
    fn result(&self) -> Option<DynamicJson> {
        self.0.result.clone().map(DynamicJson)
    }

    /// Returns the bounded terminal error when available.
    fn error(&self) -> Option<&str> {
        self.0.error.as_deref()
    }

    /// Returns execution creation time in Unix milliseconds.
    fn created_at_ms(&self) -> f64 {
        i64_ms_to_f64(self.0.created_at_ms)
    }

    /// Returns the most recent execution update time.
    fn updated_at_ms(&self) -> f64 {
        i64_ms_to_f64(self.0.updated_at_ms)
    }
}

#[graphql_object(name = "GraphSubgraph", context = AppContext)]
impl GqlGraphSubgraph {
    /// Returns permission-filtered graph nodes.
    fn nodes(&self) -> &[GqlGraphNode] {
        &self.nodes
    }

    /// Returns edges whose endpoints survived authorization filtering.
    fn edges(&self) -> &[GqlGraphEdge] {
        &self.edges
    }
}

/// Converts internal millisecond timestamps to Juniper's supported scalar.
fn i64_ms_to_f64(ms: i64) -> f64 {
    ms as f64
}

/// Maps one authorized domain search result without changing its identity.
fn global_hit_to_gql(hit: GlobalSearchHit) -> GqlGlobalSearchHit {
    match hit {
        GlobalSearchHit::EntityState {
            entity_id, state, ..
        } => GqlGlobalSearchHit {
            embedding_profile: None,
            kind: "entity_state".to_string(),
            entity_id: Some(entity_id),
            event_id: None,
            event_type: None,
            modality: None,
            created_at_ms: None,
            event_time_ms: None,
            score: None,
            payload: state,
        },
        GlobalSearchHit::Event {
            event_id,
            event_type,
            event_time_ms,
            properties,
        } => GqlGlobalSearchHit {
            embedding_profile: None,
            kind: "event".to_string(),
            entity_id: None,
            event_id: Some(event_id),
            event_type: Some(event_type),
            modality: None,
            created_at_ms: None,
            event_time_ms: Some(i64_ms_to_f64(event_time_ms)),
            score: None,
            payload: properties,
        },
        GlobalSearchHit::Embedding {
            profile_id,
            entity_id,
            modality,
            created_at_ms,
            metadata,
            score,
        } => GqlGlobalSearchHit {
            embedding_profile: Some(profile_id),
            kind: "embedding".to_string(),
            entity_id: Some(entity_id),
            event_id: None,
            event_type: None,
            modality: Some(modality),
            created_at_ms: Some(i64_ms_to_f64(created_at_ms)),
            event_time_ms: None,
            score: Some(score as f64),
            payload: metadata,
        },
    }
}

enum AdministrationMatch {
    Contains(&'static [&'static str]),
    UserUnavailable,
    UserMutationDenied(UserMutationDenied),
    DomainOwnership,
}

impl AdministrationMatch {
    fn matches(&self, error: &anyhow::Error, messages: &[String]) -> bool {
        let has =
            |needle| messages.iter().any(|message| message.contains(needle));
        match self {
            Self::Contains(needles) => needles.iter().copied().any(has),
            Self::UserUnavailable => {
                error.downcast_ref::<IdentityUnavailable>().is_some()
            },
            Self::UserMutationDenied(denial) => {
                error.downcast_ref() == Some(denial)
            },
            Self::DomainOwnership => {
                has("domain") && (has("verified") || has("ownership"))
            },
        }
    }
}

// Order preserves the public recovery code when several causes match.
const ADMINISTRATION_ERRORS: &[(AdministrationMatch, &str, &str)] = &[
    (
        AdministrationMatch::UserMutationDenied(
            UserMutationDenied::OwnAccount,
        ),
        "SELF_SUSPENSION",
        "You cannot suspend or delete your own account. Ask another administrator to make this change.",
    ),
    (
        AdministrationMatch::UserMutationDenied(
            UserMutationDenied::InactiveAdministrator,
        ),
        "LAST_ADMINISTRATOR",
        "An active administrator must remain in the organization.",
    ),
    (
        AdministrationMatch::Contains(&[
            "Authorization denied",
            "not a tenant admin",
            "access is denied",
        ]),
        "FORBIDDEN",
        "You do not have permission to make this change in this organization.",
    ),
    (
        AdministrationMatch::Contains(&[
            "Permission import disabled",
            "Permission import is disabled",
        ]),
        "PERMISSION_IMPORT_DISABLED",
        "Enable automatic permission import before applying these rules.",
    ),
    (
        AdministrationMatch::UserUnavailable,
        "UNAUTHENTICATED",
        "Your account is unavailable. Sign in again or contact an administrator.",
    ),
    (
        AdministrationMatch::Contains(&["managed by your identity provider"]),
        "MANAGED_BY_PROVIDER",
        "This role is managed by your identity provider. Change its group mapping before removing it here.",
    ),
    (
        AdministrationMatch::Contains(&["limit of 256 role names"]),
        "LIMIT_EXCEEDED",
        "This organization has reached its limit of 256 role names, including archived roles. Contact support to review its capacity.",
    ),
    (
        AdministrationMatch::Contains(&["limit of 128 access policies"]),
        "LIMIT_EXCEEDED",
        "This organization has reached its limit of 128 access policies, including inactive policies. Update an existing policy instead.",
    ),
    (
        AdministrationMatch::Contains(&[
            "8192 bytes",
            "policy content budget",
        ]),
        "LIMIT_EXCEEDED",
        "Keep each access policy within 8 KB and the organization's combined active policies within 1 MB.",
    ),
    (
        AdministrationMatch::Contains(&["at most 16 levels"]),
        "LIMIT_EXCEEDED",
        "Keep the role hierarchy within 16 levels so access checks remain fast and reliable.",
    ),
    (
        AdministrationMatch::Contains(&[
            "hierarchy connections before deleting",
        ]),
        "CONFLICT",
        "Remove this role's parent and child connections before deleting it.",
    ),
    (
        AdministrationMatch::DomainOwnership,
        "DOMAIN_NOT_VERIFIED",
        "Verify your company email domain before connecting your identity provider.",
    ),
    (
        AdministrationMatch::Contains(&["cycle", "itself"]),
        "INVALID_INPUT",
        "This role hierarchy would contain a cycle. Choose a different parent role.",
    ),
    (
        AdministrationMatch::Contains(&[
            "Remove the current parent",
            "Remove the existing parent",
        ]),
        "CONFLICT",
        "Remove the current parent role before choosing another one.",
    ),
    (
        AdministrationMatch::Contains(&["Invalid organization name"]),
        "INVALID_INPUT",
        "Enter an organization name between 1 and 128 characters, without control characters.",
    ),
    (
        AdministrationMatch::Contains(&["Invalid local identifier"]),
        "INVALID_INPUT",
        "Use 1 to 64 letters, numbers, hyphens or underscores for this identifier.",
    ),
    (
        AdministrationMatch::Contains(&["OIDC issuer requires HTTPS"]),
        "INVALID_INPUT",
        "Use the HTTPS issuer address provided by your identity provider.",
    ),
    (
        AdministrationMatch::Contains(&[
            "Supply both OIDC credentials",
            "Invalid OIDC credentials",
        ]),
        "INVALID_INPUT",
        "Enter both the client ID and client secret, or leave both empty to use discovery.",
    ),
    (
        AdministrationMatch::Contains(&["Invalid SAML metadata"]),
        "INVALID_INPUT",
        "Enter the HTTPS metadata URL or valid SAML metadata XML from your identity provider.",
    ),
    (
        AdministrationMatch::Contains(&[
            "Invalid email domain",
            "Invalid domain label",
            "Domain must be canonical ASCII",
            "IP address is not a domain",
        ]),
        "INVALID_INPUT",
        "Enter a company email domain, such as example.com.",
    ),
    (
        AdministrationMatch::Contains(&["Both roles must exist"]),
        "INVALID_INPUT",
        "Create both roles in this organization before connecting them.",
    ),
    (
        AdministrationMatch::Contains(&["Invalid Cedar policy"]),
        "INVALID_INPUT",
        "The policy could not be parsed as Cedar. Check its syntax before saving.",
    ),
    (
        AdministrationMatch::Contains(&[
            "Invalid",
            "invalid",
            "must",
            "Choose a",
            "unsupported",
            "exceeds",
        ]),
        "INVALID_INPUT",
        "Check the values entered. One or more fields are invalid or exceed the allowed limits.",
    ),
    (
        AdministrationMatch::Contains(&["unavailable", "could not"]),
        "PROVIDER_UNAVAILABLE",
        "The authentication or permissions service is temporarily unavailable. Try again shortly.",
    ),
];
const ADMINISTRATION_FALLBACK: (&str, &str) = (
    "INTERNAL_ERROR",
    "The change could not be saved. Try again; contact support with the request identifier if it continues.",
);

/// Returns actionable public errors without exposing storage or provider
/// details.
#[expect(
    clippy::needless_pass_by_value,
    reason = "Result::map_err consumes the source error at this transport boundary"
)]
fn administration_error(error: anyhow::Error) -> FieldError {
    let messages = error.chain().map(ToString::to_string).collect::<Vec<_>>();
    let (code, message) = ADMINISTRATION_ERRORS
        .iter()
        .find(|(condition, _, _)| condition.matches(&error, &messages))
        .map_or(ADMINISTRATION_FALLBACK, |(_, code, message)| {
            (*code, *message)
        });
    tracing::warn!(
        event.name = "administration.operation.rejected",
        error.code = code,
        "administration operation rejected"
    );
    FieldError::new(message, juniper::graphql_value!({"code":code}))
}

pub struct AdministrationQuery;

#[graphql_object(context = AppContext)]
impl AdministrationQuery {
    /// Lists provider-managed group mappings without exposing provider
    /// secrets.
    async fn role_sync_configurations(
        #[graphql(context)] ctx: &AppContext,
    ) -> FieldResult<Vec<admin_types::SyncConfiguration>> {
        let service = ctx.sso_admin.as_ref().ok_or_else(|| {
            administration_error(anyhow::anyhow!(
                "SSO management is unavailable"
            ))
        })?;
        let value = service
            .role_sync_configurations(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
            )
            .await
            .map_err(administration_error)?;
        Ok(value.into_iter().map(Into::into).collect())
    }

    /// Lists immutable audit history for authorized tenant administrators.
    async fn audit_events(
        #[graphql(context)] ctx: &AppContext,
        filter: Option<GqlAuditEventFilter>,
        limit: Option<i32>,
    ) -> FieldResult<Vec<GqlAuditEvent>> {
        let filter = filter.map(AuditFilter::from).unwrap_or_default();
        let events = ctx
            .control_plane
            .audit_events(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &filter,
                bounded_limit(limit, 50, 100)?,
            )
            .await
            .map_err(administration_error)?;
        Ok(events.into_iter().map(GqlAuditEvent).collect())
    }

    /// Returns only this administrator's organization configuration, without
    /// secrets.
    async fn sso_settings(
        #[graphql(context)] ctx: &AppContext,
    ) -> FieldResult<admin_types::Settings> {
        let service = ctx.sso_admin.as_ref().ok_or_else(|| {
            FieldError::from("SSO management is unavailable")
        })?;
        let value = service
            .settings(&ctx.tenant_id, &ctx.user_id, &ctx.authz_context)
            .await
            .map_err(administration_error)?;
        Ok(value.into())
    }

    /// Lists tenant users for authorized tenant administrators.
    async fn users(
        #[graphql(context)] ctx: &AppContext,
        search: Option<String>,
        limit: Option<i32>,
        after: Option<String>,
    ) -> FieldResult<GqlUserPage> {
        let users = ctx
            .iam_admin
            .users_page(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                search.as_deref().unwrap_or_default(),
                bounded_limit(limit, 20, 100)?,
                after.as_deref(),
            )
            .await
            .map_err(administration_error)?;
        Ok(GqlUserPage {
            items: users.items.into_iter().map(GqlUser).collect(),
            after: users.after,
        })
    }

    /// Lists tenant roles for authorized tenant administrators.
    async fn roles(
        #[graphql(context)] ctx: &AppContext,
        search: Option<String>,
        limit: Option<i32>,
        after: Option<String>,
    ) -> FieldResult<GqlRolePage> {
        let roles = ctx
            .iam_admin
            .roles_page(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                search.as_deref().unwrap_or_default(),
                bounded_limit(limit, 20, 100)?,
                after.as_deref(),
            )
            .await
            .map_err(administration_error)?;
        Ok(GqlRolePage {
            items: roles.items.into_iter().map(GqlRole).collect(),
            after: roles.after,
        })
    }

    /// Lists durable role memberships for authorized tenant administrators.
    async fn role_assignments(
        #[graphql(context)] ctx: &AppContext,
        limit: Option<i32>,
    ) -> FieldResult<Vec<GqlRoleAssignment>> {
        let assignments = ctx
            .iam_admin
            .role_assignments(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                bounded_limit(limit, 50, 100)?,
            )
            .await
            .map_err(administration_error)?;
        Ok(assignments.into_iter().map(GqlRoleAssignment).collect())
    }

    /// Returns a bounded graph after authorizing both relationship endpoints.
    async fn access_graph(
        #[graphql(context)] ctx: &AppContext,
        search: Option<String>,
        limit: Option<i32>,
    ) -> FieldResult<admin_types::AccessGraph> {
        let value = ctx
            .iam_admin
            .access_graph(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                search.as_deref().unwrap_or_default(),
                bounded_limit(limit, 50, 100)?,
            )
            .await
            .map_err(administration_error)?;
        serde_json::from_value(value).map_err(|_| {
            administration_error(anyhow::anyhow!(
                "Invalid access graph projection"
            ))
        })
    }

    /// Returns the organization's policy source and activation state.
    async fn cedar_policies(
        #[graphql(context)] ctx: &AppContext,
    ) -> FieldResult<Vec<admin_types::Policy>> {
        let value = ctx
            .iam_admin
            .cedar_policies(&ctx.tenant_id, &ctx.user_id, &ctx.authz_context)
            .await
            .map_err(administration_error)?;
        Ok(value.into_iter().map(Into::into).collect())
    }
}

pub struct Query;

#[graphql_object(context = AppContext)]
impl Query {
    /// Tenant-scoped discovery of approved logical acquisition bindings.
    async fn acquisition_sources(
        #[graphql(context)] ctx: &AppContext,
    ) -> FieldResult<super::sources::AcquisitionView> {
        super::sources::Principal::authenticate(ctx)?.view().await
    }

    /// Returns up to 100 tenant-owned groups from the last thirty days.
    async fn model_usage(
        #[graphql(context)] ctx: &AppContext,
    ) -> FieldResult<String> {
        models_admin(ctx, false, AdminAction::Usage).await
    }

    /// Discover explicit provider metadata under the same authorization as a
    /// probe.
    async fn discover_provider_models(
        #[graphql(context)] ctx: &AppContext,
        platform: bool,
        connection: String,
    ) -> FieldResult<String> {
        models_admin(ctx, platform, AdminAction::Discover(connection)).await
    }

    /// Returns only the authenticated administrator's selected profile.
    async fn model_profile(
        #[graphql(context)] ctx: &AppContext,
        platform: bool,
    ) -> FieldResult<String> {
        models_admin(ctx, platform, AdminAction::Read).await
    }

    /// Preview effective resolution without granting access to the connection.
    async fn resolve_model(
        #[graphql(context)] ctx: &AppContext,
        capability: String,
        slot: String,
    ) -> FieldResult<String> {
        let capability = serde_json::from_value(Value::String(capability))
            .map_err(|_| FieldError::from("Invalid capability"))?;
        models_admin(ctx, false, AdminAction::Resolve(capability, slot)).await
    }

    /// Reauthorize every projection and omit unchanged row payloads.
    async fn analytical_snapshot(
        #[graphql(context)] ctx: &AppContext,
        definition: String,
        known: Option<String>,
    ) -> FieldResult<String> {
        analysis(ctx, Analysis::Snapshot { definition, known }).await
    }

    /// Convert selected ordinals into pinned, non-executing pipeline inputs.
    async fn analytical_scope(
        #[graphql(context)] ctx: &AppContext,
        definition: String,
        snapshot: String,
        selection: String,
    ) -> FieldResult<String> {
        analysis(
            ctx,
            Analysis::Scope {
                definition,
                snapshot,
                selection,
            },
        )
        .await
    }

    /// Resolve a live or historical authorized dashboard.
    async fn analytical_dashboard(
        #[graphql(context)] ctx: &AppContext,
        id: String,
        revision: Option<String>,
        known: Option<String>,
    ) -> FieldResult<String> {
        analysis(
            ctx,
            Analysis::Get {
                id,
                revision,
                known,
            },
        )
        .await
    }

    /// Page accessible dashboards without exposing denied titles or
    /// identities.
    async fn analytical_dashboards(
        #[graphql(context)] ctx: &AppContext,
        after: Option<String>,
        limit: Option<i32>,
    ) -> FieldResult<String> {
        let limit = u32::try_from(bounded_limit(limit, 10, 20)?)?;
        analysis(ctx, Analysis::List { after, limit }).await
    }

    /// Resolves a bounded plugin projection under current authority.
    async fn plugin_context(
        #[graphql(context)] ctx: &AppContext,
        capability_id: String,
        version: String,
        revision: String,
        workspace_id: String,
        request: DynamicJson,
    ) -> FieldResult<DynamicJson> {
        let selection =
            crate::application::usecases::instances::Installation {
                capability_id,
                version,
                revision,
                workspace_id,
            };
        super::instances::query(ctx, &selection, request.0).await
    }

    /// Discovers the current tenant actor's approved frontend releases.
    async fn extension_ui(
        #[graphql(context)] ctx: &AppContext,
    ) -> FieldResult<DynamicJson> {
        super::extension_ui::inventory(ctx).await
    }

    /// Lists Marketplace entries and the actor's current activation authority.
    async fn plugin_marketplace(
        #[graphql(context)] ctx: &AppContext,
    ) -> FieldResult<DynamicJson> {
        super::extension_ui::marketplace(ctx).await
    }

    /// Reports whether the actor may submit a data-only ZIP for review.
    async fn can_import_plugin(
        #[graphql(context)] ctx: &AppContext,
    ) -> FieldResult<bool> {
        super::plugin_archive::can_import(ctx).await
    }

    /// Lists quarantined receipts for the authorized tenant manager.
    async fn pending_plugin_archives(
        #[graphql(context)] ctx: &AppContext,
        limit: Option<i32>,
    ) -> FieldResult<DynamicJson> {
        super::plugin_archive::pending(ctx, bounded_limit(limit, 50, 100)?)
            .await
    }

    /// Describes trusted installed blocks without granting pipeline execution.
    async fn pipeline_capabilities(
        #[graphql(context)] ctx: &AppContext,
        kind: Option<capabilities::Kind>,
        plugin_id: Option<String>,
        capability_id: Option<String>,
        capability_version: Option<String>,
    ) -> FieldResult<capabilities::Catalog> {
        ctx.verify_authentication().map_err(|_| capabilities::discovery_error(crate::application::usecases::capabilities::DiscoveryError::Forbidden))?;
        let catalog = ctx
            .pipelines
            .capabilities(&ctx.tenant_id, &ctx.user_id)
            .await
            .map_err(capabilities::discovery_error)?;
        capabilities::project(
            &catalog,
            crate::domain::capabilities::CapabilityTarget::Pipeline,
            capabilities::Filter {
                kind,
                plugin_id: plugin_id.as_deref(),
                capability_id: capability_id.as_deref(),
                capability_version: capability_version.as_deref(),
            },
        )
    }

    /// Reflects the deployed Scribe registry, excluding private MCP endpoints.
    async fn scribe_capabilities(
        #[graphql(context)] ctx: &AppContext,
        kind: Option<capabilities::Kind>,
        plugin_id: Option<String>,
    ) -> FieldResult<capabilities::Catalog> {
        ctx.verify_authentication().map_err(|_| capabilities::discovery_error(crate::application::usecases::capabilities::DiscoveryError::Forbidden))?;
        let catalog = ctx
            .conversations
            .capabilities(&ctx.tenant_id, &ctx.user_id)
            .await
            .map_err(capabilities::discovery_error)?;
        capabilities::project(
            &catalog,
            crate::domain::capabilities::CapabilityTarget::Scribe,
            capabilities::Filter {
                kind,
                plugin_id: plugin_id.as_deref(),
                ..capabilities::Filter::default()
            },
        )
    }

    /// Groups authenticated organization administration in one namespace.
    fn administration() -> AdministrationQuery {
        AdministrationQuery
    }

    /// Searches entity states by name and filters every result by permission.
    async fn search_entities(
        #[graphql(context)] ctx: &AppContext,
        query: String,
        limit: Option<i32>,
    ) -> FieldResult<Vec<GqlSearchHit>> {
        ctx.identity
            .verify_user(&ctx.tenant_id, &ctx.user_id)
            .await
            .map_err(FieldError::from)?;

        let lim = bounded_limit(limit, 20, 50)?;

        let hits = ctx
            .explore
            .search_entities_by_name(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &query,
                lim,
            )
            .await?;

        let mut out = Vec::with_capacity(hits.len());
        for h in hits {
            out.push(GqlSearchHit {
                entity_id: h.entity_id,
                metadata: h.metadata,
            });
        }
        Ok(out)
    }

    /// Continues a bounded search while rechecking access to every source row.
    async fn global_search_page(
        #[graphql(context)] ctx: &AppContext,
        query: String,
        limit: Option<i32>,
        after: Option<String>,
        locale: Option<String>,
    ) -> FieldResult<GqlSearchPage> {
        ctx.identity
            .verify_user(&ctx.tenant_id, &ctx.user_id)
            .await?;
        let navigation = if after.is_none() && !query.contains(':') {
            let locale = if locale
                .as_deref()
                .is_some_and(|locale| locale.starts_with("fr"))
            {
                "fr"
            } else {
                "en"
            };
            ctx.search
                .navigation(
                    &ctx.tenant_id,
                    &ctx.user_id,
                    &ctx.authz_context,
                    &query,
                )
                .await?
                .into_iter()
                .map(|(entry, score)| GqlNavigationHit {
                    id: entry.id.clone(),
                    kind: if entry.kind ==
                        crate::domain::navigation::NavigationKind::Action
                    {
                        "action"
                    } else {
                        "navigation"
                    }
                    .into(),
                    href: entry.href.clone(),
                    label: entry
                        .labels
                        .get(locale)
                        .cloned()
                        .unwrap_or_default(),
                    description: entry
                        .descriptions
                        .get(locale)
                        .cloned()
                        .unwrap_or_default(),
                    score,
                })
                .collect()
        } else {
            Vec::new()
        };
        let page = ctx
            .search
            .global_search_page(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &query,
                bounded_limit(limit, 20, 50)?,
                after.as_deref(),
            )
            .await?;
        Ok(GqlSearchPage {
            items: page.items.into_iter().map(global_hit_to_gql).collect(),
            after: page.after,
            navigation,
        })
    }

    /// Selectable structured results use the same live authorization as search
    /// tools.
    async fn structured_search_page(
        #[graphql(context)] ctx: &AppContext,
        input: GqlStructuredSearchInput,
        after: Option<String>,
    ) -> FieldResult<GqlSearchPage> {
        ctx.identity
            .verify_user(&ctx.tenant_id, &ctx.user_id)
            .await?;
        let page = ctx
            .search
            .structured_search_page(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                StructuredSearchQuery {
                    text: input.text.as_deref(),
                    entity_id: input.entity_id.as_deref(),
                    event_type: input.event_type.as_deref(),
                    modality: input.modality.as_deref(),
                },
                bounded_limit(input.limit, 20, 50)?,
                after.as_deref(),
            )
            .await?;
        Ok(GqlSearchPage {
            items: page.items.into_iter().map(global_hit_to_gql).collect(),
            after: page.after,
            navigation: Vec::new(),
        })
    }

    /// Global search (text-only). Supports token syntax:  `entity_id:...
    /// event:... modality:... <free text>`.
    async fn global_search(
        #[graphql(context)] ctx: &AppContext,
        query: String,
        limit: Option<i32>,
    ) -> FieldResult<Vec<GqlGlobalSearchHit>> {
        ctx.identity
            .verify_user(&ctx.tenant_id, &ctx.user_id)
            .await
            .map_err(FieldError::from)?;

        let lim = bounded_limit(limit, 20, 50)?;

        let hits = ctx
            .search
            .global_search(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &query,
                lim,
            )
            .await
            .map_err(FieldError::from)?;

        Ok(hits.into_iter().map(global_hit_to_gql).collect())
    }

    /// Searches tenant data with explicit semantic filters and per-hit
    /// authorization.
    async fn structured_search(
        #[graphql(context)] ctx: &AppContext,
        input: GqlStructuredSearchInput,
    ) -> FieldResult<Vec<GqlGlobalSearchHit>> {
        ctx.identity
            .verify_user(&ctx.tenant_id, &ctx.user_id)
            .await
            .map_err(FieldError::from)?;
        let limit = bounded_limit(input.limit, 20, 50)?;
        let query = StructuredSearchQuery {
            text: input.text.as_deref(),
            entity_id: input.entity_id.as_deref(),
            event_type: input.event_type.as_deref(),
            modality: input.modality.as_deref(),
        };
        let hits = ctx
            .search
            .structured_search(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                query,
                limit,
            )
            .await?;
        Ok(hits.into_iter().map(global_hit_to_gql).collect())
    }

    /// Explicit event search exposes selectable identifiers and provenance.
    async fn search_events(
        #[graphql(context)] ctx: &AppContext,
        event_type: Option<String>,
        text: Option<String>,
        limit: Option<i32>,
    ) -> FieldResult<Vec<GqlGlobalSearchHit>> {
        ctx.identity
            .verify_user(&ctx.tenant_id, &ctx.user_id)
            .await
            .map_err(FieldError::from)?;

        let lim = bounded_limit(limit, 20, 50)?;

        let rows = ctx
            .search
            .search_events_explicit(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                event_type.as_deref(),
                text.as_deref(),
                lim,
            )
            .await
            .map_err(FieldError::from)?;

        Ok(rows
            .into_iter()
            .map(|row| {
                global_hit_to_gql(GlobalSearchHit::Event {
                    event_id: row.event_id,
                    event_type: row.event_type,
                    event_time_ms: row.event_time_ms,
                    properties: row.properties,
                })
            })
            .collect())
    }

    /// Explicit embedding search exposes selectable metadata and scores.
    async fn search_embeddings(
        #[graphql(context)] ctx: &AppContext,
        query_text: String,
        embedding_profile: Option<String>,
        modality: Option<String>,
        k: Option<i32>,
    ) -> FieldResult<Vec<GqlGlobalSearchHit>> {
        ctx.identity
            .verify_user(&ctx.tenant_id, &ctx.user_id)
            .await
            .map_err(FieldError::from)?;

        let kk = bounded_limit(k, 10, 50)?;

        let rows = ctx
            .search
            .search_embeddings_explicit(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                EmbeddingSearch {
                    text: &query_text,
                    modality: modality.as_deref(),
                    space_id: embedding_profile.as_deref(),
                    limit: kk,
                },
            )
            .await
            .map_err(FieldError::from)?;

        Ok(rows
            .into_iter()
            .map(|row| {
                global_hit_to_gql(GlobalSearchHit::Embedding {
                    profile_id: row.profile_id,
                    entity_id: row.entity_id,
                    modality: row.modality,
                    created_at_ms: row.created_at_ms,
                    metadata: row.metadata,
                    score: row.score,
                })
            })
            .collect())
    }

    /// Fetches permission-filtered k-hop relations for an entity.
    async fn entity_relations(
        #[graphql(context)] ctx: &AppContext,
        entity_id: String,
        depth: Option<i32>,
        limit: Option<i32>,
    ) -> FieldResult<GqlGraphSubgraph> {
        ctx.identity
            .verify_user(&ctx.tenant_id, &ctx.user_id)
            .await
            .map_err(FieldError::from)?;

        let d = u8::try_from(depth.unwrap_or(1).clamp(1, 3))?;
        let lim = bounded_limit(limit, 30, 50)?;

        let g = ctx
            .explore
            .entity_relations_filtered(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &entity_id,
                d,
                lim,
            )
            .await?;

        let mut nodes = Vec::with_capacity(g.nodes.len());
        for n in g.nodes {
            nodes.push(GqlGraphNode {
                id: n.id,
                label: n.kind.as_str().to_owned(),
                ontology_ref: n.ontology_ref.map(GqlGolReference),
                properties: n.properties,
            });
        }

        let mut edges = Vec::with_capacity(g.edges.len());
        for e in g.edges {
            edges.push(GqlGraphEdge {
                from_id: e.from_id,
                to_id: e.to_id,
                label: e.label,
                properties: e.properties,
            });
        }

        Ok(GqlGraphSubgraph { nodes, edges })
    }

    /// Reports an action hint; source reads still require full disclosure
    /// admission.
    async fn gol_ontology_can_manage(
        #[graphql(context)] ctx: &AppContext,
        ontology_id: Option<String>,
        action: gol::AccessAction,
    ) -> FieldResult<bool> {
        ctx.verify_authentication()?;
        use crate::application::usecases::authorization::Permission;
        let permission = match action {
            gol::AccessAction::Create => Permission::CreateOntology,
            gol::AccessAction::Edit => Permission::Edit,
            gol::AccessAction::Publish => Permission::Publish,
            gol::AccessAction::Delete => Permission::Delete,
        };
        ctx.control_plane
            .gol_can_manage(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                ontology_id.as_deref(),
                permission,
            )
            .await
            .map_err(|_| gol::unavailable())
    }

    /// Returns only catalog summaries admitted by the live disclosure adapter.
    async fn gol_ontologies(
        #[graphql(context)] ctx: &AppContext,
        limit: Option<i32>,
    ) -> FieldResult<Vec<gol::Summary>> {
        ctx.verify_authentication()?;
        ctx.control_plane
            .gol_ontologies(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                bounded_limit(limit, 50, 100)?,
            )
            .await
            .map(|values| values.into_iter().map(Into::into).collect())
            .map_err(|_| gol::unavailable())
    }

    /// Lists deployment packages available to authorized ontology installers.
    async fn gol_ontology_packages(
        #[graphql(context)] ctx: &AppContext,
    ) -> FieldResult<Vec<gol::OntologyPackage>> {
        ctx.verify_authentication()?;
        ctx.control_plane
            .gol_ontology_packages(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
            )
            .await
            .map(|values| values.into_iter().map(Into::into).collect())
            .map_err(|_| gol::unavailable())
    }

    /// Source text and diagnostic metadata require source-authoring authority.
    async fn gol_ontology_workspace(
        #[graphql(context)] ctx: &AppContext,
        ontology_id: String,
    ) -> FieldResult<gol::Workspace> {
        ctx.verify_authentication()?;
        ctx.control_plane
            .gol_workspace(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &ontology_id,
            )
            .await
            .map_err(|_| gol::unavailable())?
            .try_into()
    }

    /// Pins one authorized symbol projection to an immutable generation.
    async fn gol_ontology_symbols(
        #[graphql(context)] ctx: &AppContext,
        ontology_id: String,
        generation: Option<String>,
    ) -> FieldResult<gol::Symbols> {
        ctx.verify_authentication()?;
        ctx.gol
            .symbols(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &ontology_id,
                generation.as_deref(),
            )
            .await
            .map(Into::into)
            .map_err(|_| gol::unavailable())
    }

    /// Schema projection reuses live field, reference, transfer and IFC
    /// checks.
    async fn gol_ontology_schema(
        #[graphql(context)] ctx: &AppContext,
        ontology_id: String,
        generation: String,
        target: String,
        profile: gol::SchemaProfile,
        fields: Vec<String>,
    ) -> FieldResult<DynamicJson> {
        ctx.verify_authentication()?;
        ctx.gol
            .schema(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                crate::application::usecases::gol::SchemaQuery {
                    ontology_id,
                    generation: Some(generation),
                    target,
                    profile: profile.into(),
                    fields,
                },
            )
            .await
            .map(DynamicJson)
            .map_err(|_| gol::unavailable())
    }

    /// Lists authorized pipeline block bindings to published ontologies.
    async fn ontology_bindings(
        #[graphql(context)] ctx: &AppContext,
        pipeline_id: Option<String>,
        limit: Option<i32>,
    ) -> FieldResult<Vec<GqlPipelineOntologyBinding>> {
        let bindings = ctx
            .control_plane
            .ontology_bindings(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                pipeline_id.as_deref(),
                bounded_limit(limit, 50, 100)?,
            )
            .await?;
        Ok(bindings
            .into_iter()
            .map(GqlPipelineOntologyBinding)
            .collect())
    }

    /// Latest bounded discovery history, in signed observation order.
    async fn discovery_history(
        #[graphql(context)] ctx: &AppContext,
        pipeline_id: String,
        step_id: String,
    ) -> FieldResult<Vec<String>> {
        ctx.identity
            .verify_user(&ctx.tenant_id, &ctx.user_id)
            .await?;
        ctx.search
            .discovery_history(
                (&ctx.tenant_id, &ctx.user_id),
                &ctx.authz_context,
                &pipeline_id,
                &step_id,
                &ctx.gol,
            )
            .await
            .map_err(|_| gol::unavailable())
    }

    /// Return signed reports the caller may currently read.
    async fn partition_reports(
        #[graphql(context)] ctx: &AppContext,
        pipeline_id: String,
        step_id: String,
        run_id: Option<String>,
    ) -> FieldResult<Vec<String>> {
        ctx.identity
            .verify_user(&ctx.tenant_id, &ctx.user_id)
            .await?;
        ctx.search
            .partition_reports(
                (&ctx.tenant_id, &ctx.user_id),
                &ctx.authz_context,
                &pipeline_id,
                &step_id,
                run_id.as_deref(),
                &ctx.gol,
            )
            .await
            .map_err(|_| gol::unavailable())
    }

    /// Lists authorized durable pipeline step execution history.
    async fn pipeline_executions(
        #[graphql(context)] ctx: &AppContext,
        pipeline_id: Option<String>,
        limit: Option<i32>,
    ) -> FieldResult<Vec<GqlPipelineExecution>> {
        let executions = ctx
            .control_plane
            .pipeline_executions(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                pipeline_id.as_deref(),
                bounded_limit(limit, 50, 100)?,
            )
            .await?;
        Ok(executions.into_iter().map(GqlPipelineExecution).collect())
    }

    async fn pengolo_identity(
        #[graphql(context)] ctx: &AppContext,
    ) -> FieldResult<pengolo::Identity> {
        pengolo_result(ctx.pengolo.identity(&pengolo_actor(ctx)?).await)
    }

    async fn pengolo_models(
        #[graphql(context)] ctx: &AppContext,
    ) -> FieldResult<GqlScribeModelCatalog> {
        Ok(ctx.pengolo.models(&pengolo_actor(ctx)?).await?.into())
    }

    async fn pengolo_openai(
        #[graphql(context)] ctx: &AppContext,
    ) -> FieldResult<pengolo::Openai> {
        pengolo_result(ctx.pengolo.openai_account(&pengolo_actor(ctx)?).await)
    }

    async fn pengolo_preferences(
        #[graphql(context)] ctx: &AppContext,
    ) -> FieldResult<pengolo::Preferences> {
        pengolo_result(ctx.pengolo.preferences(&pengolo_actor(ctx)?).await)
    }

    async fn pengolo_signing_vault(
        context: &AppContext,
    ) -> FieldResult<Option<String>> {
        pengolo_result(
            context
                .pengolo
                .signing_vault(&pengolo_actor(context)?)
                .await,
        )
    }

    async fn pengolo_handwritten_signatures(
        #[graphql(context)] ctx: &AppContext,
    ) -> FieldResult<Vec<pengolo::HandwrittenSignature>> {
        pengolo_result(ctx.pengolo.signatures(&pengolo_actor(ctx)?).await)
    }

    async fn pengolo_handwritten_signature_trace(
        #[graphql(context)] ctx: &AppContext,
        id: String,
    ) -> FieldResult<Option<String>> {
        ctx.pengolo
            .signature_trace(&pengolo_actor(ctx)?, &id)
            .await
            .map(|trace| trace.map(|text| text.into_graphql_string()))
            .map_err(|error| pengolo_error(&error))
    }

    async fn pengolo_document_profile(
        #[graphql(context)] ctx: &AppContext,
    ) -> FieldResult<pengolo::DocumentProfile> {
        pengolo_result(
            ctx.pengolo
                .read_document_profile(&pengolo_actor(ctx)?)
                .await,
        )
    }

    async fn pengolo_projects(
        #[graphql(context)] ctx: &AppContext,
    ) -> FieldResult<Vec<pengolo::Project>> {
        pengolo_result(ctx.pengolo.projects(&pengolo_actor(ctx)?).await)
    }

    async fn pengolo_agents(
        #[graphql(context)] ctx: &AppContext,
    ) -> FieldResult<Vec<pengolo::Agent>> {
        pengolo_result(ctx.pengolo.agents(&pengolo_actor(ctx)?).await)
    }

    async fn pengolo_chats(
        #[graphql(context)] ctx: &AppContext,
        after: Option<String>,
        project_id: Option<String>,
    ) -> FieldResult<pengolo::ChatPage> {
        pengolo_result(
            ctx.pengolo
                .chats(
                    &pengolo_actor(ctx)?,
                    after.as_deref(),
                    project_id.as_deref(),
                )
                .await,
        )
    }

    async fn pengolo_chat(
        #[graphql(context)] ctx: &AppContext,
        id: String,
        temporary: Option<bool>,
    ) -> FieldResult<Option<pengolo::Chat>> {
        pengolo_result(
            ctx.pengolo
                .chat(&pengolo_actor(ctx)?, &id, temporary.unwrap_or(false))
                .await,
        )
        .map(Some)
    }

    async fn upload_destinations(
        #[graphql(context)] ctx: &AppContext,
        group_id: Option<String>,
    ) -> FieldResult<Vec<super::ingestion::UploadDestinationView>> {
        ctx.verify_authentication()?;
        super::ingestion::destinations(ctx, group_id.as_deref()).await
    }

    async fn upload_status(
        #[graphql(context)] ctx: &AppContext,
        staging_key: String,
    ) -> FieldResult<UploadStatus> {
        use crate::domain::upload::State;
        ctx.verify_authentication()?;
        let (ticket, transferred) = ctx
            .uploads
            .status(
                &ctx.tenant_id,
                &ctx.user_id,
                Origin::direct(
                    ctx.authn_issuer.as_deref().unwrap_or_default(),
                ),
                &ctx.authz_context,
                &staging_key,
            )
            .await
            .map_err(|_| {
                FieldError::new("Upload unavailable", juniper::Value::Null)
            })?;
        let state = match ticket.state {
            State::Reserved if transferred => "transferred",
            State::Reserved => "reserved",
            State::Verifying | State::Promoting => "verifying",
            State::Admitted | State::Publishing | State::Published => {
                "admitted"
            },
            State::Rejected => "rejected",
            State::Cancelled => "cancelled",
        };
        Ok(UploadStatus {
            state: state.into(),
            reason: ticket.reason,
            raw_key: (state == "admitted").then_some(ticket.object),
        })
    }

    async fn pengolo_library(
        #[graphql(context)] ctx: &AppContext,
        project_id: Option<String>,
        search: Option<String>,
        after: Option<String>,
    ) -> FieldResult<pengolo::FilePage> {
        pengolo_result(
            ctx.pengolo
                .library(
                    &pengolo_actor(ctx)?,
                    project_id.as_deref(),
                    search.as_deref().unwrap_or(""),
                    after.as_deref(),
                )
                .await,
        )
    }

    /// Chronology and HippoRAG2 queries share live event-level authorization.
    async fn evidence_page(
        #[graphql(context)] ctx: &AppContext,
        filter: GqlEvidenceFilter,
        query: Option<String>,
        after: Option<String>,
        limit: Option<i32>,
    ) -> FieldResult<DynamicJson> {
        ctx.verify_authentication()?;
        let limit = usize::try_from(limit.unwrap_or(20)).map_err(|_| {
            FieldError::new("Invalid evidence limit", juniper::Value::null())
        })?;
        let filter = crate::domain::evidence::EvidenceFilter {
            from_ms: filter.from_ms.0,
            until_ms: filter.until_ms.0,
            originator: filter.originator,
            participant: filter.participant,
            correlation_id: filter.correlation_id,
            document_id: filter.document_id,
            ontology_id: filter.ontology_id,
        };
        ctx.search
            .evidence(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                crate::application::usecases::evidence::EvidenceRequest {
                    filter,
                    query: query.as_deref(),
                    limit,
                    after: after.as_deref(),
                },
            )
            .await
            .and_then(|page| serde_json::to_value(page).map_err(Into::into))
            .map(DynamicJson)
            .map_err(|_| {
                tracing::warn!(event.name = "evidence.query.refused");
                FieldError::new(
                    "Evidence unavailable or request rejected",
                    juniper::graphql_value!({"code":"REQUEST_FAILED"}),
                )
            })
    }

    async fn document_search(
        #[graphql(context)] ctx: &AppContext,
        input: pengolo::DocumentSearchInput,
    ) -> FieldResult<pengolo::DocumentSearchPage> {
        let mut value = pengolo_input(input)?;
        if let Some(fields) = value.as_object_mut() {
            fields.retain(|_, value| !value.is_null());
        }
        pengolo_result(
            ctx.pengolo
                .browser_document_search(&pengolo_actor(ctx)?, value)
                .await,
        )
    }

    async fn pengolo_events(
        #[graphql(context)] ctx: &AppContext,
        generation_id: String,
        after: i32,
        temporary: Option<bool>,
        report_id: Option<String>,
    ) -> FieldResult<pengolo::Replay> {
        if let Some(report) = report_id {
            return pengolo_result(
                ctx.pengolo
                    .specialist_report(
                        &pengolo_actor(ctx)?,
                        &generation_id,
                        &report,
                        temporary.unwrap_or(false),
                    )
                    .await,
            );
        }
        pengolo_result(
            ctx.pengolo
                .events(
                    &pengolo_actor(ctx)?,
                    &generation_id,
                    after,
                    temporary.unwrap_or(false),
                )
                .await,
        )
    }

    /// Exposes model choices through the authenticated public API.
    async fn scribe_models(
        #[graphql(context)] ctx: &AppContext,
    ) -> FieldResult<GqlScribeModelCatalog> {
        ctx.verify_authentication()?;
        Ok(ctx
            .conversations
            .models(&ctx.tenant_id, &ctx.user_id)
            .await?
            .into())
    }

    /// Lists only conversations visible to the authenticated principal.
    async fn conversations(
        #[graphql(context)] ctx: &AppContext,
        limit: Option<i32>,
    ) -> FieldResult<Vec<GqlConversation>> {
        ctx.verify_authentication()?;
        let conversations = ctx
            .conversations
            .conversations(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                bounded_limit(limit, 50, 100)?,
            )
            .await?;
        Ok(conversations.into_iter().map(GqlConversation).collect())
    }

    /// Replays one bounded page of an authorized generation.
    async fn generation_events(
        #[graphql(context)] ctx: &AppContext,
        conversation_id: String,
        generation_id: String,
        after: i32,
    ) -> FieldResult<Vec<GqlGenerationEvent>> {
        ctx.verify_authentication()?;
        Ok(ctx
            .conversations
            .generation_events(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &conversation_id,
                &generation_id,
                after,
            )
            .await?
            .into_iter()
            .map(|event| GqlGenerationEvent {
                sequence: event.sequence,
                kind: event.kind,
                content: event.content,
            })
            .collect())
    }

    /// Loads one authorized conversation and its current message projection.
    async fn conversation(
        #[graphql(context)] ctx: &AppContext,
        conversation_id: String,
        include_deleted_messages: Option<bool>,
    ) -> FieldResult<Option<GqlConversation>> {
        ctx.verify_authentication()?;
        Ok(ctx
            .conversations
            .conversation(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &conversation_id,
                include_deleted_messages.unwrap_or(false),
            )
            .await?
            .map(GqlConversation))
    }

    /// Reads an authored revision after checking current view permission.
    async fn pipeline_definition(
        #[graphql(context)] ctx: &AppContext,
        pipeline_id: String,
        revision_id: Option<String>,
    ) -> FieldResult<Option<GqlPipelineDefinition>> {
        ctx.verify_authentication()?;
        ctx.pipelines
            .read(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &pipeline_id,
                revision_id.as_deref(),
            )
            .await
            .map(|item| item.map(GqlPipelineDefinition))
            .map_err(pipeline_error)
    }

    /// Lists only readable, executable, published transfer targets.
    async fn pipeline_link_targets(
        #[graphql(context)] ctx: &AppContext,
        limit: Option<i32>,
    ) -> FieldResult<Vec<GqlPipelineDefinition>> {
        ctx.verify_authentication()?;
        ctx.pipelines
            .link_targets(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                bounded_limit(limit, 50, 100)?,
            )
            .await
            .map(|items| {
                items.into_iter().map(GqlPipelineDefinition).collect()
            })
            .map_err(pipeline_error)
    }

    /// Previews an authorized immutable composition without mutating Registry.
    async fn pipeline_composition(
        #[graphql(context)] ctx: &AppContext,
        pipeline_id: String,
        definition: DynamicJson,
    ) -> FieldResult<GqlPipelineComposition> {
        ctx.verify_authentication()?;
        let result = ctx
            .pipelines
            .compose(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &pipeline_id,
                &definition.0,
                false,
            )
            .await
            .map_err(pipeline_error)?;
        Ok(GqlPipelineComposition {
            definition: DynamicJson(result.definition),
            blocks: i32::try_from(result.blocks)
                .map_err(|error| pipeline_error(error.into()))?,
            transfers: i32::try_from(result.transfers)
                .map_err(|error| pipeline_error(error.into()))?,
        })
    }

    /// Lists permission-filtered current pipeline definitions.
    /// Reports authoritative validation diagnostics without exposing
    /// dependency internals.
    async fn pipeline_diagnostics(
        #[graphql(context)] ctx: &AppContext,
        pipeline_id: String,
        definition: DynamicJson,
    ) -> FieldResult<DynamicJson> {
        ctx.verify_authentication()?;
        let issues = ctx
            .pipelines
            .diagnose(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &pipeline_id,
                &definition.0,
            )
            .await
            .map_err(pipeline_error)?;
        Ok(DynamicJson(
            serde_json::to_value(issues)
                .map_err(|error| pipeline_error(error.into()))?,
        ))
    }

    async fn pipeline_definitions(
        #[graphql(context)] ctx: &AppContext,
        limit: Option<i32>,
    ) -> FieldResult<Vec<GqlPipelineDefinition>> {
        let pipelines = ctx
            .pipelines
            .list(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                bounded_limit(limit, 50, 100)?,
            )
            .await?;
        Ok(pipelines.into_iter().map(GqlPipelineDefinition).collect())
    }
}

#[expect(
    clippy::needless_pass_by_value,
    reason = "Result::map_err consumes the source error at this transport boundary"
)]
fn pipeline_error(error: anyhow::Error) -> FieldError {
    if error.chain().any(|cause| {
        cause.to_string().contains("head changed") ||
            cause.to_string().contains("proposal changed") ||
            cause.to_string().contains("revision changed")
    }) {
        return FieldError::new(
            "The pipeline changed. Compare and merge your edits before saving again.",
            juniper::graphql_value!({"code": "CONFLICT"}),
        );
    }
    let forbidden = error.downcast_ref::<crate::application::usecases::pipelines::PipelineAccessDenied>().is_some();
    FieldError::new(
        if forbidden {
            "Pipeline access denied"
        } else {
            "Pipeline is unavailable, incompatible, or exceeds composition limits"
        },
        juniper::graphql_value!({"code": if forbidden { "FORBIDDEN" } else { "PIPELINE_COMPOSITION_INVALID" }}),
    )
}

fn analysis_error(error: &anyhow::Error) -> FieldError {
    if error
        .downcast_ref::<tonic::Status>()
        .is_some_and(|s| s.code() == tonic::Code::Aborted)
    {
        return FieldError::new(
            "Dashboard revision changed",
            juniper::graphql_value!({"code":"CONFLICT"}),
        );
    }
    FieldError::new(
        "Analytical operation unavailable",
        juniper::graphql_value!({"code":"FORBIDDEN"}),
    )
}

async fn analysis(ctx: &AppContext, action: Analysis) -> FieldResult<String> {
    ctx.verify_authentication()?;
    let output = ctx
        .gol
        .analyze(&ctx.tenant_id, &ctx.user_id, &ctx.authz_context, action)
        .await
        .map_err(|error| analysis_error(&error))?;
    ctx.verify_authentication()?;
    Ok(output)
}

/// Applies the public control-plane pagination boundary consistently.
fn bounded_limit(
    limit: Option<i32>,
    default: i32,
    maximum: i32,
) -> FieldResult<usize> {
    Ok(usize::try_from(limit.unwrap_or(default).clamp(1, maximum))?)
}

/// Converts GraphQL attachment inputs into persistence-safe domain values.
fn message_attachments(
    inputs: Option<Vec<GqlMessageAttachmentInput>>,
) -> FieldResult<Vec<MessageAttachment>> {
    inputs
        .unwrap_or_default()
        .into_iter()
        .map(|input| {
            let object_key = input.object_key.trim().to_owned();
            if object_key.is_empty() {
                return Err(FieldError::new(
                    "Attachment object key is required",
                    juniper::Value::Null,
                ));
            }
            let size_bytes = input
                .size_bytes
                .map(u32::try_from)
                .transpose()
                .map_err(|_| {
                    FieldError::new(
                        "Attachment size must be non-negative",
                        juniper::Value::Null,
                    )
                })?
                .map(i64::from);
            Ok(MessageAttachment {
                object_key,
                kind: input.kind.into(),
                file_name: input.file_name,
                content_type: input.content_type,
                size_bytes,
            })
        })
        .collect()
}

/// Parses a lossless optimistic revision supplied by a GraphQL client.
fn parse_expected_revision(value: &str) -> FieldResult<i64> {
    value
        .parse::<i64>()
        .ok()
        .filter(|revision| *revision >= 0)
        .ok_or_else(|| {
            FieldError::new(
                "Expected revision must be a non-negative decimal string",
                juniper::Value::Null,
            )
        })
}

#[derive(juniper::GraphQLInputObject)]
pub struct UploadMetadata {
    name: String,
    value: String,
}

#[derive(juniper::GraphQLInputObject)]
pub struct UploadDeclaration {
    name: String,
    mime: String,
    size: i32,
    checksum: String,
    idempotency_key: String,
    pipeline_id: Option<String>,
    revision_id: Option<String>,
    source_id: Option<String>,
    metadata: Option<Vec<UploadMetadata>>,
}

impl TryFrom<UploadDeclaration> for crate::domain::upload::Declaration {
    type Error = anyhow::Error;

    fn try_from(value: UploadDeclaration) -> anyhow::Result<Self> {
        let mut metadata = std::collections::BTreeMap::new();
        for field in value.metadata.unwrap_or_default() {
            anyhow::ensure!(
                metadata.insert(field.name, field.value).is_none(),
                "Duplicate upload metadata"
            );
        }
        let declaration = Self {
            name: value.name,
            mime: value.mime,
            size: i64::from(value.size),
            checksum: value.checksum,
            idempotency_key: value.idempotency_key,
            pipeline_id: value.pipeline_id,
            revision_id: value.revision_id,
            source_id: value.source_id,
            metadata,
        };
        declaration.validate()?;
        Ok(declaration)
    }
}

#[derive(juniper::GraphQLObject)]
pub struct UploadStatus {
    state: String,
    reason: Option<String>,
    raw_key: Option<String>,
}

#[derive(Clone, Debug, juniper::GraphQLObject)]
pub struct UploadHeader {
    name: String,
    value: String,
}

/// Represents the generated S3 direct-upload target package.
#[derive(Debug, Clone)]
pub struct PresignedUpload {
    pub stage_status: &'static str,
    pub headers: Vec<UploadHeader>,
    pub upload_url: String,
    pub staging_key: String,
}

#[graphql_object(context = AppContext)]
impl PresignedUpload {
    /// Only reserved callers may PUT. Resume other states via completion.
    fn stage_status(&self) -> &str {
        self.stage_status
    }

    fn headers(&self) -> &[UploadHeader] {
        &self.headers
    }

    /// Returns the short-lived direct upload URL.
    fn upload_url(&self) -> &str {
        &self.upload_url
    }

    /// Returns the owner-scoped staging key required by completion.
    fn staging_key(&self) -> &str {
        &self.staging_key
    }
}

pub struct AdministrationMutation;

#[graphql_object(context = AppContext)]
impl AdministrationMutation {
    /// Saves only explicit, tenant-approved identity-provider role mappings.
    async fn configure_role_sync(
        #[graphql(context)] ctx: &AppContext,
        configuration: admin_types::SyncInput,
    ) -> FieldResult<bool> {
        let service = ctx.sso_admin.as_ref().ok_or_else(|| {
            administration_error(anyhow::anyhow!(
                "SSO management is unavailable"
            ))
        })?;
        let input: crate::domain::federation::FederationConfig =
            configuration.into();
        service
            .configure_role_sync(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &input,
            )
            .await
            .map_err(administration_error)?;
        Ok(true)
    }

    /// Previews detected public metadata without modifying the tenant's
    /// connection.
    async fn detect_sso_provider(
        #[graphql(context)] ctx: &AppContext,
        domain: String,
        address: String,
    ) -> FieldResult<admin_types::Preview> {
        let service = ctx.sso_admin.as_ref().ok_or_else(|| {
            FieldError::from("SSO management is unavailable")
        })?;
        let value = service
            .detect_provider(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &domain,
                &address,
            )
            .await
            .map_err(administration_error)?;
        value.try_into().map_err(administration_error)
    }

    /// Creates a DNS ownership challenge for this organization.
    async fn request_sso_domain(
        #[graphql(context)] ctx: &AppContext,
        domain: String,
    ) -> FieldResult<admin_types::Challenge> {
        let service = ctx.sso_admin.as_ref().ok_or_else(|| {
            FieldError::from("SSO management is unavailable")
        })?;
        let value = service
            .request_domain(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &domain,
            )
            .await
            .map_err(administration_error)?;
        Ok(value.into())
    }

    /// Sends write-only provider credentials to the private encrypted broker.
    async fn configure_sso_connection(
        #[graphql(context)] ctx: &AppContext,
        configuration: admin_types::ConnectionConfiguration,
    ) -> FieldResult<bool> {
        let service = ctx.sso_admin.as_ref().ok_or_else(|| {
            FieldError::from("SSO management is unavailable")
        })?;
        let input: crate::domain::sso::ConnectionInput = configuration.into();
        service
            .configure(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &input,
            )
            .await
            .map_err(administration_error)?;
        Ok(true)
    }

    /// Stops discovery while preserving existing account bindings.
    async fn disable_sso_connection(
        #[graphql(context)] ctx: &AppContext,
        domain: String,
    ) -> FieldResult<bool> {
        let service = ctx.sso_admin.as_ref().ok_or_else(|| {
            FieldError::from("SSO management is unavailable")
        })?;
        service
            .disable(&ctx.tenant_id, &ctx.user_id, &ctx.authz_context, &domain)
            .await
            .map_err(administration_error)?;
        Ok(true)
    }

    /// Associates immutable subjects without merging accounts by email.
    async fn link_external_identity(
        #[graphql(context)] ctx: &AppContext,
        domain: String,
        external_subject: String,
        user_id: String,
    ) -> FieldResult<bool> {
        let service = ctx.sso_admin.as_ref().ok_or_else(|| {
            FieldError::from("SSO management is unavailable")
        })?;
        service
            .link_identity(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &domain,
                &external_subject,
                &user_id,
            )
            .await
            .map_err(administration_error)?;
        Ok(true)
    }

    /// Explicitly enables or disables this organization's permission imports.
    async fn set_permission_import(
        #[graphql(context)] ctx: &AppContext,
        enabled: bool,
    ) -> FieldResult<bool> {
        let service = ctx.sso_admin.as_ref().ok_or_else(|| {
            FieldError::from("SSO management is unavailable")
        })?;
        service
            .set_import(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                enabled,
            )
            .await
            .map_err(administration_error)?;
        Ok(true)
    }

    /// Updates display metadata without changing the immutable tenant
    /// identity.
    async fn update_organization(
        #[graphql(context)] ctx: &AppContext,
        name: String,
    ) -> FieldResult<bool> {
        let service = ctx.sso_admin.as_ref().ok_or_else(|| {
            FieldError::from("SSO management is unavailable")
        })?;
        service
            .update_organization(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &name,
            )
            .await
            .map_err(administration_error)?;
        Ok(true)
    }

    /// Changes the tenant's default-disabled passkey second-factor
    /// requirement.
    async fn set_passkey_mfa(
        #[graphql(context)] ctx: &AppContext,
        enabled: bool,
    ) -> FieldResult<bool> {
        let service = ctx.sso_admin.as_ref().ok_or_else(|| {
            FieldError::from("SSO management is unavailable")
        })?;
        service
            .set_passkey_mfa(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                enabled,
            )
            .await
            .map_err(administration_error)?;
        Ok(true)
    }

    /// Recovers an account by invalidating its credentials and pending proofs.
    async fn reset_user_passkeys(
        #[graphql(context)] ctx: &AppContext,
        user_id: String,
    ) -> FieldResult<bool> {
        let service = ctx.sso_admin.as_ref().ok_or_else(|| {
            FieldError::from("SSO management is unavailable")
        })?;
        service
            .reset_passkeys(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &user_id,
            )
            .await
            .map_err(administration_error)?;
        Ok(true)
    }

    /// Imports compatible permissions under the authenticated tenant boundary.
    async fn import_permissions(
        #[graphql(context)] ctx: &AppContext,
        manifest: admin_types::ManifestInput,
    ) -> FieldResult<admin_types::Import> {
        let service = ctx.sso_admin.as_ref().ok_or_else(|| {
            FieldError::from("SSO management is unavailable")
        })?;
        if serde_json::to_vec(&manifest)?.len() > 131_072 {
            return Err(FieldError::from(
                "Permission manifest exceeds 128 KiB",
            ));
        }
        let manifest = manifest.try_into().map_err(administration_error)?;
        let value = service
            .import(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &manifest,
            )
            .await
            .map_err(administration_error)?;
        value.try_into().map_err(administration_error)
    }

    /// Creates a tenant user after administrative authorization.
    async fn create_user(
        #[graphql(context)] ctx: &AppContext,
        user_id: String,
        is_active: Option<bool>,
    ) -> FieldResult<bool> {
        let active = is_active.unwrap_or(true);

        ctx.iam_admin
            .create_user(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &user_id,
                active,
            )
            .await
            .map_err(administration_error)?;
        Ok(true)
    }

    /// Assigns or revokes one bounded group privilege as tenant administrator.
    async fn set_data_domain_grant(
        #[graphql(context)] ctx: &AppContext,
        group_id: String,
        user_id: String,
        grant: GqlDataDomainGrant,
        enabled: bool,
    ) -> FieldResult<bool> {
        ctx.iam_admin
            .set_data_domain_grant(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                DataDomainGrantRequest {
                    group_id: &group_id,
                    subject_user_id: &user_id,
                    grant: grant.into(),
                    enabled,
                },
            )
            .await
            .map_err(administration_error)?;
        Ok(true)
    }

    /// Changes availability of an exact approved executable release for the
    /// authenticated tenant while preserving its historical bindings.
    async fn set_executable_capability_activation(
        #[graphql(context)] ctx: &AppContext,
        input: capabilities::ActivationInput,
    ) -> FieldResult<capabilities::Activation> {
        use crate::application::ports::capability_activation::CapabilityActivationRequest;

        ctx.verify_authentication()?;
        let request = CapabilityActivationRequest::new(
            &input.capability_id,
            &input.capability_version,
            input.state.into(),
            input.expected_activation_revision.as_deref(),
        )
        .and_then(|request| {
            request.with_installation(
                input.installation_json.as_deref(),
                input.expected_release_sha256.as_deref(),
                input.replaces_version.as_deref(),
                input.replaces_revision.as_deref(),
            )
        })
        .and_then(|request| {
            request.with_recovery(input.resume_installation.unwrap_or(false))
        })
        .map_err(|error| capabilities::activation_error(&error))?;
        let receipt = ctx
            .iam_admin
            .set_executable_capability_activation(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                request,
            )
            .await
            .map_err(|error| match error.downcast_ref() {
                Some(activation) => capabilities::activation_error(activation),
                None => administration_error(error),
            })?;
        Ok(capabilities::Activation {
            state: input.state,
            activation_revision: receipt
                .activation_revision
                .hyphenated()
                .to_string(),
        })
    }

    /// Updates only an administrator-controlled directory display label.
    async fn set_directory_display_name(
        #[graphql(context)] ctx: &AppContext,
        subject_type: String,
        subject_id: String,
        display_name: String,
    ) -> FieldResult<bool> {
        use crate::domain::directory_label::DirectorySubject;
        let subject = match subject_type.as_str() {
            "user" => DirectorySubject::User,
            "role" => DirectorySubject::Role,
            _ => {
                return Err(administration_error(anyhow::anyhow!(
                    "Choose a user or role"
                )));
            },
        };
        ctx.iam_admin
            .set_display_name(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                subject,
                &subject_id,
                &display_name,
            )
            .await
            .map_err(administration_error)?;
        Ok(true)
    }

    /// Activates or disables an existing tenant user.
    async fn update_user(
        #[graphql(context)] ctx: &AppContext,
        user_id: String,
        is_active: bool,
    ) -> FieldResult<bool> {
        ctx.iam_admin
            .update_user(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &user_id,
                is_active,
            )
            .await
            .map_err(administration_error)?;
        Ok(true)
    }

    /// Tombstones a user identifier and removes known assignments.
    async fn delete_user(
        #[graphql(context)] ctx: &AppContext,
        user_id: String,
    ) -> FieldResult<bool> {
        ctx.iam_admin
            .delete_user(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &user_id,
            )
            .await
            .map_err(administration_error)?;
        Ok(true)
    }

    /// Creates a tenant role after administrative authorization.
    async fn create_role(
        #[graphql(context)] ctx: &AppContext,
        role_name: String,
    ) -> FieldResult<bool> {
        ctx.iam_admin
            .create_role(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &role_name,
            )
            .await
            .map_err(administration_error)?;
        Ok(true)
    }

    /// Tombstones a role after deleting every durable assignment.
    async fn delete_role(
        #[graphql(context)] ctx: &AppContext,
        role_name: String,
    ) -> FieldResult<bool> {
        ctx.iam_admin
            .delete_role(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &role_name,
            )
            .await
            .map_err(administration_error)?;
        Ok(true)
    }

    /// Assigns an active tenant user to a current tenant role.
    async fn assign_role_to_user(
        #[graphql(context)] ctx: &AppContext,
        user_id: String,
        role_name: String,
    ) -> FieldResult<bool> {
        ctx.iam_admin
            .assign_role_to_user(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &user_id,
                &role_name,
            )
            .await
            .map_err(administration_error)?;
        Ok(true)
    }

    /// Removes one durable tenant user-to-role assignment.
    async fn unassign_role_from_user(
        #[graphql(context)] ctx: &AppContext,
        user_id: String,
        role_name: String,
    ) -> FieldResult<bool> {
        ctx.iam_admin
            .unassign_role_from_user(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &user_id,
                &role_name,
            )
            .await
            .map_err(administration_error)?;
        Ok(true)
    }

    /// Validates and persists a deny-capable tenant Cedar policy.
    async fn set_cedar_policy(
        #[graphql(context)] ctx: &AppContext,
        policy_id: String,
        content: String,
        is_active: Option<bool>,
    ) -> FieldResult<bool> {
        ctx.iam_admin
            .set_cedar_policy(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &policy_id,
                &content,
                is_active.unwrap_or(true),
            )
            .await
            .map_err(administration_error)?;
        Ok(true)
    }

    /// Changes one role inheritance edge within the authenticated
    /// organization.
    async fn set_role_parent(
        #[graphql(context)] ctx: &AppContext,
        role_name: String,
        parent_role_name: String,
        enabled: bool,
    ) -> FieldResult<bool> {
        ctx.iam_admin
            .set_role_parent(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &role_name,
                &parent_role_name,
                enabled,
            )
            .await
            .map_err(administration_error)?;
        Ok(true)
    }

    /// Grants or revokes one supported permission on an existing resource.
    async fn set_resource_access(
        #[graphql(context)] ctx: &AppContext,
        resource_type: String,
        resource_id: String,
        subject_type: String,
        subject_id: String,
        relation: String,
        enabled: bool,
    ) -> FieldResult<bool> {
        let tuple = crate::application::ports::access_store::AccessTuple {
            resource_type,
            resource_id,
            relation,
            subject_relation: if subject_type == "role" {
                "member".into()
            } else {
                String::new()
            },
            subject_type,
            subject_id,
        };
        ctx.iam_admin
            .set_resource_access(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &tuple,
                enabled,
            )
            .await
            .map_err(administration_error)?;
        Ok(true)
    }

    /// Compiles guided rules on the API so every client shares validation.
    async fn configure_general_access(
        #[graphql(context)] ctx: &AppContext,
        id: String,
        configuration: admin_types::GeneralAccess,
        active: bool,
    ) -> FieldResult<bool> {
        let configuration =
            configuration.try_into().map_err(administration_error)?;
        let content=crate::application::usecases::general_access::build_general_access_policy(&configuration).map_err(administration_error)?;
        ctx.iam_admin
            .set_cedar_policy(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &id,
                &content,
                active,
            )
            .await
            .map_err(administration_error)?;
        Ok(true)
    }
}

pub struct Mutation;

#[graphql_object(context = AppContext)]
impl Mutation {
    /// Compare-and-swap a source or queue a private connection test.
    async fn change_acquisition_source(
        #[graphql(context)] ctx: &AppContext,
        id: String,
        expected_revision: String,
        action: String,
        spec: Option<super::sources::AcquisitionSpecInput>,
    ) -> FieldResult<super::sources::AcquisitionView> {
        super::sources::Principal::authenticate(ctx)?
            .change(id, expected_revision, action, spec)
            .await
    }

    /// Compare and swap a complete validated model profile.
    async fn save_model_profile(
        #[graphql(context)] ctx: &AppContext,
        platform: bool,
        profile: String,
        expected: Option<String>,
    ) -> FieldResult<String> {
        if profile.len() > 1024 * 1024 {
            return Err(FieldError::from("Model profile too large"));
        }
        let profile = serde_json::from_str(&profile)
            .map_err(|_| FieldError::from("Invalid model profile"))?;
        models_admin(ctx, platform, AdminAction::Save(profile, expected)).await
    }

    /// Probe an authenticated provider without disclosing its response.
    async fn test_model_connection(
        #[graphql(context)] ctx: &AppContext,
        platform: bool,
        connection: String,
    ) -> FieldResult<bool> {
        models_admin(ctx, platform, AdminAction::Probe(connection)).await?;
        Ok(true)
    }

    /// Create or conditionally replace an owner-scoped dashboard.
    async fn save_analytical_dashboard(
        #[graphql(context)] ctx: &AppContext,
        id: String,
        definition: String,
        shared: bool,
        expected: Option<String>,
    ) -> FieldResult<String> {
        analysis(
            ctx,
            Analysis::Save {
                id,
                definition,
                shared,
                expected,
            },
        )
        .await
    }

    /// Atomically migrate linked, individually authorized GOL instances.
    async fn migrate_plugin_instances(
        #[graphql(context)] ctx: &AppContext,
        capability_id: String,
        version: String,
        revision: String,
        workspace_id: String,
        request: DynamicJson,
    ) -> FieldResult<DynamicJson> {
        let selection =
            crate::application::usecases::instances::Installation {
                capability_id,
                version,
                revision,
                workspace_id,
            };
        super::instances::migrate(ctx, &selection, request.0).await
    }

    /// Validates and conditionally replaces one pinned instance.
    async fn commit_plugin_instance(
        #[graphql(context)] ctx: &AppContext,
        capability_id: String,
        version: String,
        revision: String,
        workspace_id: String,
        request: DynamicJson,
    ) -> FieldResult<DynamicJson> {
        let selection =
            crate::application::usecases::instances::Installation {
                capability_id,
                version,
                revision,
                workspace_id,
            };
        super::instances::commit(ctx, &selection, request.0).await
    }

    /// Reserve a new record ID under the trusted authoring source.
    async fn reserve_plugin_instance(
        #[graphql(context)] ctx: &AppContext,
        capability_id: String,
        version: String,
        revision: String,
        workspace_id: String,
        symbol: String,
    ) -> FieldResult<String> {
        let selection =
            crate::application::usecases::instances::Installation {
                capability_id,
                version,
                revision,
                workspace_id,
            };
        super::instances::reserve(ctx, &selection, &symbol).await
    }

    /// Submits one base64-encoded ZIP into the tenant's review quarantine.
    async fn import_plugin_archive(
        #[graphql(context)] ctx: &AppContext,
        archive: String,
    ) -> FieldResult<DynamicJson> {
        super::plugin_archive::import(ctx, &archive).await
    }

    /// Executes one registered action for the authorized tenant actor.
    async fn extension_operation(
        #[graphql(context)] ctx: &AppContext,
        capability_id: String,
        version: String,
        revision: String,
        request: DynamicJson,
    ) -> FieldResult<DynamicJson> {
        super::extension_ui::operation(
            ctx,
            &capability_id,
            &version,
            &revision,
            &request.0,
        )
        .await
    }

    /// Submit one administrative write per request because nested GraphQL
    /// fields may execute concurrently.
    fn administration() -> AdministrationMutation {
        AdministrationMutation
    }

    /// Enables a block contract in a new draft and binds its ontology before
    /// review.
    async fn bind_gol_ontology(
        #[graphql(context)] ctx: &AppContext,
        ontology_id: String,
        pipeline_id: String,
        block_id: String,
        expected_pipeline_revision: String,
    ) -> FieldResult<String> {
        ctx.verify_authentication()?;
        ctx.control_plane
            .bind_ontology(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &pipeline_id,
                &block_id,
                &ontology_id,
                &expected_pipeline_revision,
            )
            .await
            .map_err(pipeline_error)
    }

    /// Installs a version-pinned deployment package as a tenant source draft.
    async fn install_gol_ontology_package(
        #[graphql(context)] ctx: &AppContext,
        ontology_id: String,
        plugin_id: String,
        plugin_version: String,
        package_version: String,
        expected_revision: Option<String>,
    ) -> FieldResult<gol::Summary> {
        ctx.verify_authentication()?;
        ctx.control_plane
            .install_gol_ontology_package(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &ontology_id,
                &crate::application::ports::control_plane_store::GolPackageOrigin {
                    plugin_id,
                    plugin_version,
                    package_version,
                },
                expected_revision.as_deref(),
            )
            .await
            .map(Into::into)
            .map_err(|_| gol::unavailable())
    }

    /// Invalid drafts remain saveable; Registry owns all compilation and CAS.
    async fn save_gol_ontology(
        #[graphql(context)] ctx: &AppContext,
        ontology_id: String,
        display_name: String,
        files: Vec<gol::SourceFileInput>,
        expected_revision: Option<String>,
    ) -> FieldResult<gol::Workspace> {
        ctx.verify_authentication()?;
        let files = files.into_iter().map(Into::into).collect::<Vec<_>>();
        ctx.control_plane
            .save_gol_ontology(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                crate::application::ports::control_plane_store::GolWrite {
                    ontology_id: &ontology_id,
                    display_name: &display_name,
                    files: &files,
                    expected_revision: expected_revision.as_deref(),
                    origin: None,
                },
            )
            .await
            .map_err(|_| gol::unavailable())?
            .try_into()
    }

    /// Validation binds diagnostics and dependency selections to one revision.
    async fn validate_gol_ontology(
        #[graphql(context)] ctx: &AppContext,
        ontology_id: String,
        source_revision: String,
    ) -> FieldResult<gol::Validation> {
        ctx.verify_authentication()?;
        ctx.control_plane
            .validate_gol_ontology(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &ontology_id,
                &source_revision,
            )
            .await
            .map_err(|_| gol::unavailable())?
            .try_into()
    }

    /// Activation is delegated to Registry's atomic manifest publication.
    async fn publish_gol_ontology(
        #[graphql(context)] ctx: &AppContext,
        ontology_id: String,
        source_revision: String,
        expected_generation: Option<String>,
    ) -> FieldResult<gol::Publication> {
        ctx.verify_authentication()?;
        ctx.control_plane
            .publish_gol_ontology(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &ontology_id,
                &source_revision,
                expected_generation.as_deref(),
            )
            .await
            .map(Into::into)
            .map_err(|_| gol::unavailable())
    }

    /// Deletion checks source revision and retires the active generation.
    async fn delete_gol_ontology(
        #[graphql(context)] ctx: &AppContext,
        ontology_id: String,
        expected_revision: String,
    ) -> FieldResult<gol::Deletion> {
        ctx.verify_authentication()?;
        ctx.control_plane
            .delete_gol_ontology(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &ontology_id,
                &expected_revision,
            )
            .await
            .map(|revision| gol::Deletion { revision })
            .map_err(|_| gol::unavailable())
    }

    /// Creates a pipeline with an immutable root revision.
    async fn create_pipeline(
        #[graphql(context)] ctx: &AppContext,
        pipeline_id: String,
        name: String,
        definition: DynamicJson,
        message: String,
    ) -> FieldResult<GqlPipelineDefinition> {
        Ok(GqlPipelineDefinition(
            ctx.pipelines
                .create(
                    &ctx.tenant_id,
                    &ctx.user_id,
                    &ctx.authz_context,
                    &pipeline_id,
                    &name,
                    &definition.0,
                    &message,
                )
                .await?,
        ))
    }

    /// Appends a validated pipeline revision under optimistic concurrency.
    async fn update_pipeline(
        #[graphql(context)] ctx: &AppContext,
        pipeline_id: String,
        expected_head_revision_id: String,
        name: String,
        definition: DynamicJson,
        message: String,
    ) -> FieldResult<GqlPipelineDefinition> {
        Ok(GqlPipelineDefinition(
            ctx.pipelines
                .update(
                    &ctx.tenant_id,
                    &ctx.user_id,
                    &ctx.authz_context,
                    &pipeline_id,
                    &expected_head_revision_id,
                    &name,
                    &definition.0,
                    &message,
                )
                .await?,
        ))
    }

    /// Publishes only the selected current pipeline head to runtime S3.
    /// Applies Registry's explicit draft, review, branch and deployment
    /// commands.
    async fn author_pipeline(
        #[graphql(context)] ctx: &AppContext,
        pipeline_id: String,
        name: String,
        definition: DynamicJson,
        command: DynamicJson,
        expected_head_revision_id: Option<String>,
        message: String,
    ) -> FieldResult<GqlPipelineDefinition> {
        ctx.verify_authentication()?;
        let command = serde_json::from_value(command.0).map_err(|_| {
            pipeline_error(anyhow::anyhow!("Invalid authoring command"))
        })?;
        Ok(GqlPipelineDefinition(
            ctx.pipelines
                .author(
                    &ctx.tenant_id,
                    &ctx.user_id,
                    &ctx.authz_context,
                    &pipeline_id,
                    expected_head_revision_id.as_deref(),
                    &name,
                    &definition.0,
                    &message,
                    command,
                )
                .await
                .map_err(pipeline_error)?,
        ))
    }

    async fn publish_pipeline(
        #[graphql(context)] ctx: &AppContext,
        pipeline_id: String,
        revision_id: String,
    ) -> FieldResult<GqlPipelineDefinition> {
        Ok(GqlPipelineDefinition(
            ctx.pipelines
                .publish(
                    &ctx.tenant_id,
                    &ctx.user_id,
                    &ctx.authz_context,
                    &pipeline_id,
                    &revision_id,
                )
                .await?,
        ))
    }

    /// Retires runtime discovery and soft-deletes a pipeline definition.
    async fn delete_pipeline(
        #[graphql(context)] ctx: &AppContext,
        pipeline_id: String,
        expected_head_revision_id: String,
    ) -> FieldResult<bool> {
        ctx.pipelines
            .delete(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &pipeline_id,
                &expected_head_revision_id,
            )
            .await?;
        Ok(true)
    }

    async fn answer_pengolo_question(
        #[graphql(context)] ctx: &AppContext,
        input: pengolo::AnswerInput,
    ) -> FieldResult<bool> {
        ctx.pengolo
            .answer_question(&pengolo_actor(ctx)?, pengolo_input(input)?)
            .await
            .map_err(pengolo::question_error)
    }

    async fn send_pengolo(
        #[graphql(context)] ctx: &AppContext,
        input: pengolo::SendInput,
    ) -> FieldResult<pengolo::SendResult> {
        pengolo_result(
            ctx.pengolo
                .send(&pengolo_actor(ctx)?, pengolo_input(input)?)
                .await,
        )
    }

    async fn update_pengolo_openai(
        #[graphql(context)] ctx: &AppContext,
        input: pengolo::OpenaiInput,
    ) -> FieldResult<pengolo::Openai> {
        pengolo_result(
            ctx.pengolo
                .update_openai_account(
                    &pengolo_actor(ctx)?,
                    input.operation.as_str(),
                    input.registration.as_deref(),
                )
                .await,
        )
    }

    async fn create_pengolo_signing_vault(
        context: &AppContext,
        envelope: String,
    ) -> FieldResult<bool> {
        pengolo_result(
            context
                .pengolo
                .create_signing_vault(&pengolo_actor(context)?, &envelope)
                .await,
        )
    }

    async fn create_pengolo_handwritten_signature(
        #[graphql(context)] ctx: &AppContext,
        input: pengolo::HandwrittenSignatureInput,
    ) -> FieldResult<pengolo::HandwrittenSignature> {
        pengolo_result(
            ctx.pengolo
                .create_signature(
                    &pengolo_actor(ctx)?,
                    &input.label,
                    &input.trace,
                )
                .await,
        )
    }

    async fn update_pengolo_handwritten_signature_caption(
        #[graphql(context)] ctx: &AppContext,
        id: String,
        include_caption: bool,
    ) -> FieldResult<bool> {
        pengolo_result(
            ctx.pengolo
                .update_signature_caption(
                    &pengolo_actor(ctx)?,
                    &id,
                    include_caption,
                )
                .await,
        )
    }

    async fn delete_pengolo_handwritten_signature(
        #[graphql(context)] ctx: &AppContext,
        id: String,
    ) -> FieldResult<bool> {
        pengolo_result(
            ctx.pengolo
                .delete_signature(&pengolo_actor(ctx)?, &id)
                .await,
        )
    }

    async fn save_pengolo_document_profile(
        #[graphql(context)] ctx: &AppContext,
        input: pengolo::DocumentProfileInput,
    ) -> FieldResult<bool> {
        let fields = [
            ("first_name", input.first_name),
            ("last_name", input.last_name),
            ("address", input.address),
            ("email", input.email),
        ]
        .into_iter()
        .chain(
            [("title", input.title), ("capacity", input.capacity)]
                .into_iter()
                .filter_map(|(key, value)| value.map(|value| (key, value))),
        )
        .map(|(key, value)| (key.into(), value.trim().to_owned()))
        .collect();
        pengolo_result(
            ctx.pengolo
                .save_document_profile(
                    &pengolo_actor(ctx)?,
                    input.revision.0,
                    fields,
                    input.require_mcp_email_review,
                )
                .await,
        )
    }

    async fn update_pengolo_preferences(
        #[graphql(context)] ctx: &AppContext,
        input: pengolo::PreferencesInput,
    ) -> FieldResult<pengolo::Preferences> {
        pengolo_result(
            ctx.pengolo
                .update_preferences(
                    &pengolo_actor(ctx)?,
                    pengolo_input(input)?,
                )
                .await,
        )
    }

    async fn cancel_pengolo(
        #[graphql(context)] ctx: &AppContext,
        input: pengolo::CancelInput,
    ) -> FieldResult<bool> {
        pengolo_result(
            ctx.pengolo
                .cancel(&pengolo_actor(ctx)?, pengolo_input(input)?)
                .await,
        )
    }

    async fn save_pengolo_project(
        #[graphql(context)] ctx: &AppContext,
        input: pengolo::ProjectInput,
    ) -> FieldResult<pengolo::Project> {
        pengolo_result(
            ctx.pengolo
                .save_project(&pengolo_actor(ctx)?, pengolo_input(input)?)
                .await,
        )
    }

    async fn delete_pengolo_project(
        #[graphql(context)] ctx: &AppContext,
        input: pengolo::ProjectDeletionInput,
    ) -> FieldResult<bool> {
        pengolo_result(
            ctx.pengolo
                .delete_project(&pengolo_actor(ctx)?, pengolo_input(input)?)
                .await,
        )
    }

    async fn index_document(
        #[graphql(context)] ctx: &AppContext,
        id: String,
    ) -> FieldResult<bool> {
        pengolo_result(
            ctx.pengolo.index_document(&pengolo_actor(ctx)?, &id).await,
        )
    }

    async fn save_pengolo_agent(
        #[graphql(context)] ctx: &AppContext,
        input: pengolo::AgentInput,
    ) -> FieldResult<pengolo::Agent> {
        pengolo_result(
            ctx.pengolo
                .save_agent(&pengolo_actor(ctx)?, pengolo_input(input)?)
                .await,
        )
    }

    async fn delete_pengolo_agent(
        #[graphql(context)] ctx: &AppContext,
        id: String,
    ) -> FieldResult<bool> {
        pengolo_result(
            ctx.pengolo.delete_agent(&pengolo_actor(ctx)?, &id).await,
        )
    }

    async fn update_pengolo_chat(
        #[graphql(context)] ctx: &AppContext,
        input: pengolo::ChatInput,
    ) -> FieldResult<pengolo::Chat> {
        pengolo_result(
            ctx.pengolo
                .update_chat(&pengolo_actor(ctx)?, pengolo_input(input)?)
                .await,
        )
    }

    async fn close_pengolo_temporary(
        #[graphql(context)] ctx: &AppContext,
        input: pengolo::TemporaryInput,
    ) -> FieldResult<bool> {
        pengolo_result(
            ctx.pengolo
                .close_temporary(&pengolo_actor(ctx)?, pengolo_input(input)?)
                .await,
        )
    }

    async fn delete_pengolo_chat(
        #[graphql(context)] ctx: &AppContext,
        input: pengolo::ChatInput,
    ) -> FieldResult<bool> {
        pengolo_result(
            ctx.pengolo
                .delete_chat(&pengolo_actor(ctx)?, pengolo_input(input)?)
                .await,
        )
    }

    async fn begin_pengolo_upload(
        #[graphql(context)] ctx: &AppContext,
        input: pengolo::UploadInput,
    ) -> FieldResult<pengolo::Upload> {
        pengolo_result(
            ctx.pengolo
                .begin_upload(&pengolo_actor(ctx)?, pengolo_input(input)?)
                .await,
        )
    }

    async fn finish_pengolo_upload(
        #[graphql(context)] ctx: &AppContext,
        input: pengolo::FileInput,
    ) -> FieldResult<pengolo::File> {
        pengolo_result(
            ctx.pengolo
                .finish_upload(&pengolo_actor(ctx)?, pengolo_input(input)?)
                .await,
        )
    }

    async fn delete_pengolo_file(
        #[graphql(context)] ctx: &AppContext,
        input: pengolo::FileInput,
    ) -> FieldResult<bool> {
        pengolo_result(
            ctx.pengolo
                .delete_file(&pengolo_actor(ctx)?, pengolo_input(input)?)
                .await,
        )
    }

    async fn pengolo_download(
        #[graphql(context)] ctx: &AppContext,
        input: pengolo::FileInput,
    ) -> FieldResult<pengolo::Download> {
        pengolo_result(
            ctx.pengolo
                .download(&pengolo_actor(ctx)?, pengolo_input(input)?)
                .await,
        )
    }

    /// Creates an owned conversation with durable PostgreSQL state.
    async fn create_conversation(
        #[graphql(context)] ctx: &AppContext,
        title: String,
    ) -> FieldResult<GqlConversation> {
        ctx.verify_authentication()?;
        Ok(GqlConversation(
            ctx.conversations
                .create_conversation(
                    &ctx.tenant_id,
                    &ctx.user_id,
                    &ctx.authz_context,
                    &title,
                )
                .await?,
        ))
    }

    /// Updates a conversation title under optimistic concurrency control.
    async fn update_conversation(
        #[graphql(context)] ctx: &AppContext,
        conversation_id: String,
        expected_revision: String,
        title: String,
    ) -> FieldResult<GqlConversation> {
        ctx.verify_authentication()?;
        Ok(GqlConversation(
            ctx.conversations
                .update_conversation(
                    &ctx.tenant_id,
                    &ctx.user_id,
                    &ctx.authz_context,
                    &conversation_id,
                    parse_expected_revision(&expected_revision)?,
                    &title,
                )
                .await?,
        ))
    }

    /// Soft-deletes a conversation while retaining immutable history.
    async fn delete_conversation(
        #[graphql(context)] ctx: &AppContext,
        conversation_id: String,
        expected_revision: String,
    ) -> FieldResult<bool> {
        ctx.verify_authentication()?;
        ctx.conversations
            .delete_conversation(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &conversation_id,
                parse_expected_revision(&expected_revision)?,
            )
            .await?;
        Ok(true)
    }

    /// Persists a user message without invoking Scribe.
    async fn create_message(
        #[graphql(context)] ctx: &AppContext,
        conversation_id: String,
        content: String,
        attachments: Option<Vec<GqlMessageAttachmentInput>>,
    ) -> FieldResult<GqlConversationMessage> {
        ctx.verify_authentication()?;
        let attachments = message_attachments(attachments)?;
        Ok(GqlConversationMessage(
            ctx.conversations
                .create_message(
                    &ctx.tenant_id,
                    &ctx.user_id,
                    &ctx.authz_context,
                    &conversation_id,
                    &content,
                    &attachments,
                )
                .await?,
        ))
    }

    /// Replaces an owned user message and its attachment set.
    async fn update_message(
        #[graphql(context)] ctx: &AppContext,
        conversation_id: String,
        message_id: String,
        expected_revision: String,
        content: String,
        attachments: Option<Vec<GqlMessageAttachmentInput>>,
    ) -> FieldResult<GqlConversationMessage> {
        ctx.verify_authentication()?;
        let attachments = message_attachments(attachments)?;
        Ok(GqlConversationMessage(
            ctx.conversations
                .update_message(
                    &ctx.tenant_id,
                    &ctx.user_id,
                    &ctx.authz_context,
                    &conversation_id,
                    &message_id,
                    parse_expected_revision(&expected_revision)?,
                    &content,
                    &attachments,
                )
                .await?,
        ))
    }

    /// Soft-deletes an owned user message while retaining revisions.
    async fn delete_message(
        #[graphql(context)] ctx: &AppContext,
        conversation_id: String,
        message_id: String,
        expected_revision: String,
    ) -> FieldResult<bool> {
        ctx.verify_authentication()?;
        ctx.conversations
            .delete_message(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &conversation_id,
                &message_id,
                parse_expected_revision(&expected_revision)?,
            )
            .await?;
        Ok(true)
    }

    async fn cancel_upload(
        #[graphql(context)] ctx: &AppContext,
        staging_key: String,
    ) -> FieldResult<bool> {
        ctx.verify_authentication()?;
        ctx.uploads
            .cancel(
                &ctx.tenant_id,
                &ctx.user_id,
                Origin::direct(
                    ctx.authn_issuer.as_deref().unwrap_or_default(),
                ),
                &ctx.authz_context,
                &staging_key,
            )
            .await
            .map_err(|_| {
                FieldError::new(
                    "Upload cancellation unavailable",
                    juniper::Value::Null,
                )
            })?;
        Ok(true)
    }

    /// Generates a temporary presigned PUT URL targeting the staging bucket.
    async fn request_staging_upload(
        #[graphql(context)] ctx: &AppContext,
        group_id: Option<String>,
        declaration: UploadDeclaration,
    ) -> FieldResult<PresignedUpload> {
        ctx.verify_authentication()?;
        let upload = ctx
            .uploads
            .request_staging_upload(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                StageScope::direct(
                    group_id.as_deref(),
                    ctx.authn_issuer.as_deref().unwrap_or_default(),
                ),
                declaration.try_into()?,
            )
            .await
            .map_err(|error| upload_error(&error))?;
        Ok(PresignedUpload {
            stage_status: upload.stage_status,
            headers: upload
                .headers
                .into_iter()
                .map(|(name, value)| UploadHeader { name, value })
                .collect(),
            upload_url: upload.upload_url,
            staging_key: upload.staging_key,
        })
    }

    /// Stages a bounded replay without exposing a private storage endpoint.
    async fn stage_scenario_replay(
        #[graphql(context)] ctx: &AppContext,
        group_id: Option<String>,
        target_name: String,
        control: String,
    ) -> FieldResult<String> {
        ctx.verify_authentication()?;
        ctx.uploads
            .stage_scenario_replay(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                StageScope::direct(
                    group_id.as_deref(),
                    ctx.authn_issuer.as_deref().unwrap_or_default(),
                ),
                &target_name,
                control,
            )
            .await
            .map_err(|error| upload_error(&error))
    }

    /// Finalizes an owner-only transfer from staging to production.
    async fn complete_upload(
        #[graphql(context)] ctx: &AppContext,
        staging_key: String,
        target_name: String,
        group_id: Option<String>,
    ) -> FieldResult<String> {
        ctx.verify_authentication()?;
        let issuer = ctx.authn_issuer.as_deref().unwrap_or_default();
        ctx.uploads
            .complete_upload(
                &ctx.tenant_id,
                &ctx.user_id,
                Origin::direct(issuer),
                &ctx.authz_context,
                UploadDestination {
                    staging_key: &staging_key,
                    target_name: &target_name,
                    group_id: group_id.as_deref(),
                },
            )
            .await
            .map_err(|error| upload_error(&error))
    }
}

pub struct Subscription;

#[derive(Debug, Clone, Copy, juniper::GraphQLEnum)]
#[graphql(name = "ConversationStreamEventKind")]
pub enum GqlConversationStreamEventKind {
    Content,
    Reasoning,
}

pub struct GqlConversationStreamEvent {
    message_id: String,
    response_message_id: String,
    kind: GqlConversationStreamEventKind,
    content: String,
}

#[graphql_object(name = "ConversationStreamEvent", context = AppContext)]
impl GqlConversationStreamEvent {
    /// Returns the durable user message identifier for this generation.
    fn message_id(&self) -> &str {
        &self.message_id
    }

    /// Returns the durable assistant message identifier for terminal content.
    fn response_message_id(&self) -> &str {
        &self.response_message_id
    }

    /// Distinguishes model content from optional transient reasoning.
    fn kind(&self) -> GqlConversationStreamEventKind {
        self.kind
    }

    /// Returns one ordered stream fragment.
    fn content(&self) -> &str {
        &self.content
    }
}

type ConversationEventStream = Pin<
    Box<
        dyn Stream<Item = Result<GqlConversationStreamEvent, FieldError>>
            + Send,
    >,
>;

#[graphql_subscription(context = AppContext)]
impl Subscription {
    /// Pushes invalidations; every snapshot still passes the normal library
    /// authorization.
    async fn pengolo_library_changes(
        #[graphql(context)] ctx: &AppContext,
        project_id: Option<String>,
    ) -> Pin<Box<dyn Stream<Item = Result<bool, FieldError>> + Send>> {
        if let Err(error) = ctx.verify_authentication() {
            return Box::pin(futures::stream::once(async move {
                Err(FieldError::from(error))
            }));
        }
        let service = Arc::clone(&ctx.pengolo);
        let tenant = ctx.tenant_id.clone();
        let user = ctx.user_id.clone();
        let context = ctx.authz_context.clone();
        let expires = ctx.authn_expires_at;
        Box::pin(async_stream::stream! {
            let mut changes = match service.store.library_changes() {
                Ok(changes) => changes,
                Err(_) => {
                    yield Err(FieldError::new("Library notifications unavailable", juniper::graphql_value!({"code":"SERVICE_UNAVAILABLE"})));
                    return;
                }
            };
            let actor = crate::application::usecases::pengolo::Principal { tenant: &tenant, user: &user, context: &context };
            let recheck_period = std::time::Duration::from_secs(30);
            let mut recheck = tokio::time::interval_at(
                tokio::time::Instant::now() + recheck_period,
                recheck_period,
            );
            recheck.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
            let mut dirty = true;

            loop {
                if usize::try_from(chrono::Utc::now().timestamp())
                    .map_or(true, |now| now >= expires)
                {
                    yield Err(FieldError::new(
                        "Authentication expired",
                        juniper::graphql_value!({"code": "AUTHENTICATION_EXPIRED"}),
                    ));
                    break;
                }
                if service.verify_library_access(&actor, project_id.as_deref()).await.is_err() {
                    yield Err(FieldError::new(
                        "Library access unavailable",
                        juniper::graphql_value!({"code": "FORBIDDEN"}),
                    ));
                    break;
                }
                if dirty {
                    yield Ok(true);
                }

                // Unrelated changes cannot trigger permission I/O or postpone revocation checks.
                dirty = loop {
                    tokio::select! {
                        biased;

                        _ = recheck.tick() => break false,
                        change = changes.recv() => match change {
                            Ok(change) if change.matches(&tenant, &user, project_id.as_deref()) => break true,
                            Ok(_) => {},
                            Err(tokio::sync::broadcast::error::RecvError::Lagged(_)) => break true,
                            Err(tokio::sync::broadcast::error::RecvError::Closed) => return,
                        },
                    }
                };
            }
        })
    }

    async fn pengolo_stream(
        #[graphql(context)] ctx: &AppContext,
        generation_id: String,
        after: i32,
        temporary: Option<bool>,
    ) -> Pin<Box<dyn Stream<Item = Result<pengolo::Replay, FieldError>> + Send>>
    {
        if let Err(error) = ctx.verify_authentication() {
            return Box::pin(futures::stream::once(async move {
                Err(FieldError::from(error))
            }));
        }
        let service = Arc::clone(&ctx.pengolo);
        let tenant = ctx.tenant_id.clone();
        let user = ctx.user_id.clone();
        let context = ctx.authz_context.clone();
        let expires = ctx.authn_expires_at;
        let temporary = temporary.unwrap_or(false);
        Box::pin(async_stream::stream! {
            let mut changes = service.output_changes();
            let actor = crate::application::usecases::pengolo::Principal {
                tenant: &tenant,
                user: &user,
                context: &context,
            };
            let mut cursor = after;
            let mut status = None;
            loop {
                if usize::try_from(chrono::Utc::now().timestamp())
                    .map_or(true, |now| now >= expires)
                {
                    yield Err(FieldError::new(
                        "Authentication expired",
                        juniper::graphql_value!({"code": "AUTHENTICATION_EXPIRED"}),
                    ));
                    break;
                }

                let Ok(value) = service.events(&actor, &generation_id, cursor, temporary).await else {
                    yield Err(FieldError::new(
                        "Generation access unavailable",
                        juniper::graphql_value!({"code": "FORBIDDEN"}),
                    ));
                    break;
                };
                let page: pengolo::Replay = match serde_json::from_value(value) {
                    Ok(page) => page,
                    Err(_) => {
                        tracing::warn!(event.name = "pengolo.request.refused");
                        yield Err(FieldError::new(
                            "Pengolo resource unavailable or request rejected",
                            juniper::graphql_value!({"code": "REQUEST_FAILED"}),
                        ));
                        break;
                    },
                };
                let next = page.events.last().map_or(cursor, |event| event.sequence);
                let next_status = page.status;
                let full = page.events.len() >= usize::from(
                    crate::application::ports::pengolo_store::OUTPUT_REPLAY_PAGE_SIZE,
                );
                let advanced = next > cursor;
                if advanced || status != Some(next_status) {
                    cursor = next;
                    status = Some(next_status);
                    yield Ok(page);
                }
                if matches!(
                    next_status,
                    pengolo::PengoloStatus::Completed |
                        pengolo::PengoloStatus::Failed |
                        pengolo::PengoloStatus::Cancelled
                ) {
                    break;
                }

                // A full page can have a durable successor without a fresh notification.
                if !full || !advanced {
                    crate::application::usecases::pengolo::wait_for_output(&mut changes, &tenant, &generation_id, temporary).await;
                }
            }
        })
    }

    async fn pengolo_identity_changes(
        #[graphql(context)] ctx: &AppContext,
    ) -> Pin<
        Box<dyn Stream<Item = Result<pengolo::Identity, FieldError>> + Send>,
    > {
        if let Err(error) = ctx.verify_authentication() {
            return Box::pin(futures::stream::once(async move {
                Err(FieldError::from(error))
            }));
        }
        let service = Arc::clone(&ctx.pengolo);
        let tenant = ctx.tenant_id.clone();
        let user = ctx.user_id.clone();
        let context = ctx.authz_context.clone();
        let expires = ctx.authn_expires_at;
        Box::pin(async_stream::stream! {
            let mut changes = service.identity_changes();
            let actor = crate::application::usecases::pengolo::Principal {tenant: &tenant, user: &user, context: &context};
            let mut version = String::new();
            loop {
                if usize::try_from(chrono::Utc::now().timestamp()).map_or(true, |now| now >= expires) {
                    yield Err(FieldError::new("Authentication expired", juniper::graphql_value!({"code":"AUTHENTICATION_EXPIRED"})));
                    break;
                }
                match service.identity(&actor).await {
                    Ok(identity) => {
                        let next = identity.get("version").and_then(Value::as_str).unwrap_or_default();
                        if version != next {
                            version = next.to_owned();
                            yield pengolo_result(Ok(identity));
                        }
                    }
                    Err(_) => {
                        yield Err(FieldError::new("Workspace access unavailable", juniper::graphql_value!({"code":"FORBIDDEN"})));
                        break;
                    }
                }
                // Other replicas and external IAM writers are reconciled without client polling.
                tokio::select! {
                    result = changes.changed() => { if result.is_err() { break; } }
                    () = tokio::time::sleep(std::time::Duration::from_secs(30)) => {}
                }
            }
        })
    }

    /// Persists a user message, streams Scribe, and persists terminal output.
    async fn ask(
        #[graphql(context)] ctx: &AppContext,
        conversation_id: String,
        prompt: String,
        model_alias: Option<String>,
        reasoning_effort: Option<String>,
        attachments: Option<Vec<GqlMessageAttachmentInput>>,
    ) -> ConversationEventStream {
        if let Err(error) = ctx.verify_authentication() {
            return Box::pin(futures::stream::once(async move {
                Err(FieldError::from(error))
            }));
        }
        let attachments = match message_attachments(attachments) {
            Ok(attachments) => attachments,
            Err(error) => {
                return Box::pin(futures::stream::once(async { Err(error) }));
            },
        };
        let generation = match ctx
            .conversations
            .ask(
                &ctx.tenant_id,
                &ctx.user_id,
                &ctx.authz_context,
                &conversation_id,
                &prompt,
                model_alias.as_deref(),
                reasoning_effort.as_deref(),
                &attachments,
            )
            .await
        {
            Ok(generation) => generation,
            Err(error) => {
                return Box::pin(futures::stream::once(async move {
                    Err(FieldError::from(error))
                }));
            },
        };
        let message_id = Arc::new(generation.message_id);
        let response_message_id = Arc::new(generation.response_message_id);
        Box::pin(generation.stream.map(move |result| {
            let message_id = Arc::clone(&message_id);
            let response_message_id = Arc::clone(&response_message_id);
            result
                .map(|chunk| {
                    let (kind, content) = match chunk {
                        AgentChunk::Content(content) => {
                            (GqlConversationStreamEventKind::Content, content)
                        },
                    };
                    GqlConversationStreamEvent {
                        message_id: (*message_id).clone(),
                        response_message_id: (*response_message_id).clone(),
                        kind,
                        content,
                    }
                })
                .map_err(FieldError::from)
        }))
    }
}

pub type AppSchema = RootNode<Query, Mutation, Subscription>;

/// Creates the stable query, mutation, and subscription root schema.
pub fn create_schema() -> AppSchema {
    AppSchema::new(Query, Mutation, Subscription)
}

async fn models_admin(
    ctx: &AppContext,
    platform: bool,
    action: AdminAction,
) -> FieldResult<String> {
    ctx.verify_authentication().map_err(administration_error)?;
    let result = ctx
        .control_plane
        .administer_models(
            &ctx.tenant_id,
            &ctx.user_id,
            &ctx.authz_context,
            platform,
            action,
        )
        .await
        .map_err(|_| FieldError::from("Model administration unavailable"))?;
    ctx.verify_authentication().map_err(administration_error)?;
    Ok(result.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    struct MessageAttachmentContract;

    #[graphql_object]
    impl MessageAttachmentContract {
        fn attachment_size(
            attachment: GqlMessageAttachmentInput,
        ) -> FieldResult<Option<i32>> {
            let attachments = message_attachments(Some(vec![attachment]))?;
            Ok(attachments
                .first()
                .and_then(|attachment| attachment.size_bytes)
                .map(i32::try_from)
                .transpose()?)
        }
    }

    #[test]
    fn message_attachment_sizes_reject_negative_wire_values()
    -> anyhow::Result<()> {
        let schema = RootNode::new(
            MessageAttachmentContract,
            juniper::EmptyMutation::<()>::new(),
            juniper::EmptySubscription::<()>::new(),
        );
        for size in [0, 42, i32::MAX, -1, i32::MIN] {
            let query = format!(
                "{{ attachmentSize(attachment: {{ objectKey: \"tenant-a/raw/default/file.pdf\", kind: DOCUMENT, sizeBytes: {size} }}) }}"
            );
            let (result, errors) = juniper::execute_sync(
                &query,
                None,
                &schema,
                &juniper::Variables::new(),
                &(),
            )?;
            if size < 0 {
                assert_eq!(
                    serde_json::to_value(errors)?
                        .pointer("/0/message")
                        .and_then(Value::as_str),
                    Some("Attachment size must be non-negative")
                );
            } else {
                anyhow::ensure!(
                    errors.is_empty(),
                    "Size unexpectedly rejected: {size}"
                );
                assert_eq!(
                    serde_json::to_value(result)?,
                    serde_json::json!({"attachmentSize": size})
                );
            }
        }
        Ok(())
    }

    #[test]
    fn only_a_revision_race_exposes_a_retryable_analytics_conflict() {
        let conflict = tonic::Status::aborted("private storage details");
        assert_eq!(
            analysis_error(&conflict.into()).message(),
            "Dashboard revision changed"
        );
        assert_eq!(
            analysis_error(&anyhow::anyhow!("unknown resource")).message(),
            "Analytical operation unavailable"
        );
    }

    struct PipelineErrorContract;

    #[graphql_object]
    impl PipelineErrorContract {
        fn pipeline_definition() -> FieldResult<Option<String>> {
            Err(pipeline_error(
                crate::application::usecases::pipelines::PipelineAccessDenied
                    .into(),
            ))
        }

        fn pipeline_composition() -> FieldResult<Option<String>> {
            Err(pipeline_error(anyhow::anyhow!(
                "private storage endpoint and credential"
            )))
        }
    }

    #[test]
    fn pipeline_errors_preserve_codes_and_paths_without_dependency_details()
    -> anyhow::Result<()> {
        let schema = RootNode::new(
            PipelineErrorContract,
            juniper::EmptyMutation::<()>::new(),
            juniper::EmptySubscription::<()>::new(),
        );
        let (_, errors) = juniper::execute_sync(
            "{ pipelineDefinition pipelineComposition }",
            None,
            &schema,
            &juniper::Variables::new(),
            &(),
        )?;
        let errors = serde_json::to_value(errors)?;
        assert_eq!(
            errors.pointer("/0/path/0"),
            Some(&serde_json::json!("pipelineDefinition"))
        );
        assert_eq!(
            errors.pointer("/0/extensions/code"),
            Some(&serde_json::json!("FORBIDDEN"))
        );
        assert_eq!(
            errors.pointer("/1/path/0"),
            Some(&serde_json::json!("pipelineComposition"))
        );
        assert_eq!(
            errors.pointer("/1/extensions/code"),
            Some(&serde_json::json!("PIPELINE_COMPOSITION_INVALID"))
        );
        anyhow::ensure!(!errors.to_string().contains("private storage"));
        Ok(())
    }

    #[test]
    fn pipeline_composition_queries_use_native_authorized_contracts()
    -> anyhow::Result<()> {
        let schema = create_schema();
        let source = "query($definition: JSON!) { discoveryHistory(pipelineId: \"example\",stepId: \"infer\") partitionReports(pipelineId: \"example\",stepId: \"infer\") pipelineDefinition(pipelineId: \"example\", revisionId: \"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\") { pipelineId definition } pipelineLinkTargets(limit: 100) { pipelineId publishedRevisionId } pipelineComposition(pipelineId: \"draft\", definition: $definition) { definition blocks transfers } }";
        let document =
            juniper::parser::parse_document_source(source, &schema.schema)
                .map_err(|error| anyhow::anyhow!("{error:?}"))?;
        let mut context = juniper::validation::ValidatorContext::new(
            &schema.schema,
            &document,
        );
        juniper::validation::rules::visit_all_rules(&mut context, &document);
        let errors = context.into_errors();
        anyhow::ensure!(errors.is_empty(), "{errors:?}");
        Ok(())
    }

    #[test]
    fn archive_import_exposes_only_the_archive_argument() -> anyhow::Result<()>
    {
        let schema = create_schema();
        let documents = [
            ("query { canImportPlugin pendingPluginArchives }", true),
            ("query { pendingPluginArchives(limit:1) }", true),
            ("query { pendingPluginArchives(activate:true) }", false),
            (
                "query { pendingPluginArchives(tenantId:\"another\") }",
                false,
            ),
            (
                "mutation($archive:String!) { importPluginArchive(archive:$archive) }",
                true,
            ),
            (
                "mutation { importPluginArchive(archive:\"UEsDBA==\", tenantId:\"another\") }",
                false,
            ),
            (
                "mutation { importPluginArchive(archive:\"UEsDBA==\", activate:true) }",
                false,
            ),
        ];
        for (source, valid) in documents {
            let document =
                juniper::parser::parse_document_source(source, &schema.schema)
                    .map_err(|error| anyhow::anyhow!("{error:?}"))?;
            let mut context = juniper::validation::ValidatorContext::new(
                &schema.schema,
                &document,
            );
            juniper::validation::rules::visit_all_rules(
                &mut context,
                &document,
            );
            assert_eq!(context.into_errors().is_empty(), valid);
        }
        Ok(())
    }

    #[test]
    fn extension_ui_operations_require_the_exact_release_revision()
    -> anyhow::Result<()> {
        let schema = create_schema();
        let query = "query { extensionUi pluginMarketplace }";
        let executable_artifact = r#"query { extensionArtifact(capabilityId: "fixture.observe", version: "1", revision: "11111111-1111-4111-8111-111111111111", sha256: "digest") }"#;
        let mutation = r#"mutation { extensionOperation(capabilityId: "fixture.observe", version: "1", revision: "11111111-1111-4111-8111-111111111111", request: "{}") }"#;
        let unpinned = r#"mutation { extensionOperation(capabilityId: "fixture.observe", version: "1", request: "{}") }"#;
        for (source, valid) in [
            (query, true),
            (
                r#"mutation { reservePluginInstance(capabilityId:"fixture.observe", version:"1", revision:"live", workspaceId:"workspace", symbol:"Sample") }"#,
                true,
            ),
            (
                r#"mutation { reservePluginInstance(capabilityId:"fixture.observe", version:"1", revision:"live", workspaceId:"workspace", symbol:"Sample", instanceId:"chosen") }"#,
                false,
            ),
            (
                r#"mutation { reservePluginInstance(capabilityId:"fixture.observe", version:"1", revision:"live", workspaceId:"workspace", symbol:"Sample", source:"chosen", actorId:"other", tenantId:"foreign") }"#,
                false,
            ),
            (executable_artifact, false),
            (mutation, true),
            (unpinned, false),
        ] {
            let document =
                juniper::parser::parse_document_source(source, &schema.schema)
                    .map_err(|error| anyhow::anyhow!("{error:?}"))?;
            let mut context = juniper::validation::ValidatorContext::new(
                &schema.schema,
                &document,
            );
            juniper::validation::rules::visit_all_rules(
                &mut context,
                &document,
            );
            assert_eq!(context.into_errors().is_empty(), valid);
        }
        Ok(())
    }

    #[test]
    fn capabilities_graphql_queries_are_typed_and_filterable()
    -> anyhow::Result<()> {
        let schema = create_schema();
        let source = "{ pipelineCapabilities(kind: INPUT, pluginId: \"core\", capabilityId: \"core.input.kafka\", capabilityVersion: \"1.0.0\") { schemaVersion capabilities { id pluginId pluginVersion kind targets name description parametersSchemaJson stepType modelClass } } scribeCapabilities(kind: MCP) { schemaVersion capabilities { id kind targets } } }";
        let document =
            juniper::parser::parse_document_source(source, &schema.schema)
                .map_err(|error| anyhow::anyhow!("{error:?}"))?;
        let mut context = juniper::validation::ValidatorContext::new(
            &schema.schema,
            &document,
        );
        juniper::validation::rules::visit_all_rules(&mut context, &document);
        let errors = context.into_errors();
        anyhow::ensure!(errors.is_empty(), "{errors:?}");
        Ok(())
    }

    #[test]
    fn capabilities_activation_uses_typed_input_without_tenant_or_actor_override()
    -> anyhow::Result<()> {
        let schema = create_schema();
        for (extra, expected) in [
            ("", true),
            (", resumeInstallation: false", true),
            (", installationId: \"arbitrary\"", false),
            (", tenantId: \"other\"", false),
            (", actorId: \"other\"", false),
        ] {
            let source = format!(
                "mutation {{ administration {{ setExecutableCapabilityActivation(input: {{ capabilityId: \"signalprobe.algorithm.count\", capabilityVersion: \"7.2.1\", state: REVOKED, expectedActivationRevision: \"11111111-1111-4111-8111-111111111111\"{extra} }}) {{ state activationRevision }} }} }}",
            );
            let document = juniper::parser::parse_document_source(
                &source,
                &schema.schema,
            )
            .map_err(|error| anyhow::anyhow!("{error:?}"))?;
            let mut context = juniper::validation::ValidatorContext::new(
                &schema.schema,
                &document,
            );
            juniper::validation::rules::visit_all_rules(
                &mut context,
                &document,
            );
            let errors = context.into_errors();
            assert_eq!(errors.is_empty(), expected, "{errors:?}");
        }
        Ok(())
    }

    #[test]
    fn pengolo_dashboard_documents_validate_against_typed_schema()
    -> anyhow::Result<()> {
        let schema = create_schema();
        let source = include_str!(
            "../../../../../../front/dashboard/app/graphql/pengolo.graphql"
        );
        let document =
            juniper::parser::parse_document_source(source, &schema.schema)
                .map_err(|error| anyhow::anyhow!("{error:?}"))?;
        let mut context = juniper::validation::ValidatorContext::new(
            &schema.schema,
            &document,
        );
        juniper::validation::rules::visit_all_rules(&mut context, &document);
        let errors = context.into_errors();
        anyhow::ensure!(errors.is_empty(), "{errors:?}");
        Ok(())
    }

    #[test]
    fn pengolo_typed_schema_supports_selected_fields_and_paginated_messages() {
        let schema = create_schema().as_sdl();
        for expected in [
            "type PengoloChat {",
            "pengoloChat(id: String!, temporary: Boolean): PengoloChat\n",
            "type PengoloChatData {",
            "messages(before: String, limit: Int): PengoloMessagePage!",
            "type PengoloMessage {",
            "type PengoloReplay {",
            "message: PengoloMessage",
            "sendPengolo(input: PengoloSendInput!): PengoloSendResult!",
        ] {
            assert!(
                schema.contains(expected),
                "Missing typed contract: {expected}"
            );
        }
    }

    struct IdentityContractQuery;

    #[graphql_object]
    impl IdentityContractQuery {
        fn payload() -> pengolo::Identity {
            pengolo::Identity {
                version: "revision-1".into(),
                web_search_available: true,
                administrator: false,
            }
        }
    }

    #[test]
    fn pengolo_typed_identity_is_a_selected_object() -> anyhow::Result<()> {
        let schema = RootNode::new(
            IdentityContractQuery,
            juniper::EmptyMutation::<()>::new(),
            juniper::EmptySubscription::<()>::new(),
        );
        let (result, errors) = juniper::execute_sync(
            "{ payload { version webSearchAvailable } }",
            None,
            &schema,
            &juniper::Variables::new(),
            &(),
        )?;
        anyhow::ensure!(errors.is_empty(), "Identity resolution failed");
        assert_eq!(
            serde_json::to_value(result)?,
            serde_json::json!({"payload":{"version":"revision-1","webSearchAvailable":true}})
        );
        Ok(())
    }

    #[test]
    fn e2e_administration_documents_validate_against_native_schema()
    -> anyhow::Result<()> {
        let schema = create_schema();
        let sources: [(&str, &[&str]); 3] = [
            (
                include_str!(
                    "../../../../../../tests/e2e/pipeline_authorization.py"
                ),
                &[
                    "TenantAdmin",
                    "Directory",
                    "MemberDirectory",
                    "RevokedAdmin",
                ],
            ),
            (
                include_str!("../../../../../../tests/e2e/pipeline_search.py"),
                &["PublicQueries"],
            ),
            (
                include_str!(
                    "../../../../../../tests/e2e/empirical_pipeline.py"
                ),
                &["EmpiricalDirectory"],
            ),
        ];
        let mut failures = Vec::new();
        for (source, names) in sources {
            for name in names {
                let marker = format!("query {name}");
                let start = source.find(&marker).ok_or_else(|| {
                    anyhow::anyhow!("Missing E2E operation {name}")
                })?;
                let tail = source.get(start..).ok_or_else(|| {
                    anyhow::anyhow!("Invalid operation position")
                })?;
                let mut depth = 0_usize;
                let mut quoted = false;
                let mut escaped = false;
                let mut end = None;
                // Read the exact Python fixture operation, including multiline
                // selections and quoted arguments.
                for (index, character) in tail.char_indices() {
                    if escaped {
                        escaped = false;
                        continue;
                    }
                    if quoted && character == '\\' {
                        escaped = true;
                        continue;
                    }
                    if character == '"' {
                        quoted = !quoted;
                        continue;
                    }
                    if quoted {
                        continue;
                    }
                    if character == '{' {
                        depth += 1;
                    }
                    if character == '}' {
                        depth = depth.checked_sub(1).ok_or_else(|| {
                            anyhow::anyhow!("Unbalanced E2E operation {name}")
                        })?;
                        if depth == 0 {
                            end = Some(index + 1);
                            break;
                        }
                    }
                }
                let operation = tail
                    .get(
                        ..end.ok_or_else(|| {
                            anyhow::anyhow!("Unclosed E2E operation {name}")
                        })?,
                    )
                    .ok_or_else(|| {
                        anyhow::anyhow!("Invalid E2E operation {name}")
                    })?;
                let document = juniper::parser::parse_document_source(
                    operation,
                    &schema.schema,
                )
                .map_err(|error| anyhow::anyhow!("{name}: {error:?}"))?;
                let mut context = juniper::validation::ValidatorContext::new(
                    &schema.schema,
                    &document,
                );
                juniper::validation::rules::visit_all_rules(
                    &mut context,
                    &document,
                );
                failures.extend(
                    context
                        .into_errors()
                        .into_iter()
                        .map(|error| format!("{name}: {}", error.message())),
                );
            }
        }
        anyhow::ensure!(failures.is_empty(), "{}", failures.join("\n"));
        Ok(())
    }

    #[test]
    fn dashboard_administration_documents_validate_against_native_schema()
    -> anyhow::Result<()> {
        let schema = create_schema();
        let sources = [
            (
                "settings/sso.vue",
                include_str!(
                    "../../../../../../front/dashboard/app/pages/settings/sso.vue"
                ),
            ),
            (
                "Administration/Permissions.vue",
                include_str!(
                    "../../../../../../front/dashboard/app/components/Administration/Permissions.vue"
                ),
            ),
            (
                "useCommandPaletteSearch.ts",
                include_str!(
                    "../../../../../../front/dashboard/app/composables/useCommandPaletteSearch.ts"
                ),
            ),
        ];
        let sources = sources.into_iter().chain([
            (
                "useAdministration.ts",
                include_str!("../../../../../../front/dashboard/app/composables/useAdministration.ts"),
            ),
            (
                "usePermissions.ts",
                include_str!("../../../../../../front/dashboard/app/composables/usePermissions.ts"),
            ),
        ]);
        let mut failures = Vec::new();
        let mut checked = 0;
        for (name, source) in sources {
            for operation in source
                .lines()
                .filter_map(|line| {
                    let start = line.find(['"', '\''])?;
                    let quoted = line.get(start..)?;
                    let delimiter = quoted.chars().next()?;
                    let content = quoted.strip_prefix(delimiter)?;
                    content.rsplit_once(delimiter).map(|(value, _)| value)
                })
                .filter(|value| {
                    value.starts_with("query ") ||
                        value.starts_with("query(") ||
                        value.starts_with("mutation(") ||
                        value.starts_with("mutation ")
                })
            {
                let document = juniper::parser::parse_document_source(
                    operation,
                    &schema.schema,
                )
                .map_err(|error| anyhow::anyhow!("{name}: {error:?}"))?;
                let mut context = juniper::validation::ValidatorContext::new(
                    &schema.schema,
                    &document,
                );
                juniper::validation::rules::visit_all_rules(
                    &mut context,
                    &document,
                );
                failures.extend(context.into_errors().into_iter().map(
                    |error| {
                        format!("{name}: {} ({operation})", error.message())
                    },
                ));
                checked += 1;
            }
        }
        anyhow::ensure!(
            checked >= 20,
            "Administration documents must remain visible to the native schema contract test"
        );
        anyhow::ensure!(failures.is_empty(), "{}", failures.join("\n"));
        Ok(())
    }

    #[test]
    fn administration_errors_preserve_recovery_codes_without_storage_details()
    {
        let denied =
            administration_error(UserMutationDenied::OwnAccount.into());
        assert!(denied.message().contains("Ask another administrator"));
        assert!(
            format!("{:?}", denied.extensions()).contains("SELF_SUSPENSION")
        );
        let precedence = administration_error(
            anyhow::Error::from(UserMutationDenied::InactiveAdministrator)
                .context("Authorization denied"),
        );
        assert!(
            format!("{:?}", precedence.extensions())
                .contains("LAST_ADMINISTRATOR")
        );
        let domain = administration_error(
            anyhow::anyhow!("ownership unavailable").context("domain"),
        );
        assert!(
            format!("{:?}", domain.extensions())
                .contains("DOMAIN_NOT_VERIFIED")
        );
        let identity = administration_error(
            anyhow::Error::from(IdentityUnavailable::Disabled)
                .context("private identity lookup"),
        );
        assert!(
            format!("{:?}", identity.extensions()).contains("UNAUTHENTICATED")
        );
        assert!(!identity.message().contains("private"));

        let internal = administration_error(anyhow::anyhow!(
            "SQL failed for postgres://secret@database and private table"
        ));
        assert!(!internal.message().contains("postgres"));
        assert!(!internal.message().contains("secret"));
        assert!(
            format!("{:?}", internal.extensions()).contains("INTERNAL_ERROR")
        );
    }

    #[test]
    fn acquisition_studio_documents_validate_against_the_schema()
    -> anyhow::Result<()> {
        let schema = create_schema();
        let source = include_str!(
            "../../../../../../front/dashboard/app/services/acquisition.ts"
        );
        let mut templates = source.split('`').skip(1).step_by(2);
        let projection = templates
            .next()
            .ok_or_else(|| anyhow::anyhow!("Missing acquisition fields"))?;
        let mut checked = 0;
        for template in templates.filter(|s| s.contains("${projection}")) {
            let operation = template.replace("${projection}", projection);
            let document = juniper::parser::parse_document_source(
                &operation,
                &schema.schema,
            )
            .map_err(|error| anyhow::anyhow!("{error:?}"))?;
            let mut context = juniper::validation::ValidatorContext::new(
                &schema.schema,
                &document,
            );
            juniper::validation::rules::visit_all_rules(
                &mut context,
                &document,
            );
            let errors = context.into_errors();
            anyhow::ensure!(errors.is_empty(), "{errors:?}");
            checked += 1;
        }
        assert_eq!(checked, 2);
        Ok(())
    }

    #[test]
    fn acquisition_exposes_only_typed_logical_bindings() {
        let schema = create_schema().as_sdl();
        for field in [
            "acquisitionSources: AcquisitionView!",
            "changeAcquisitionSource(",
            "spec: AcquisitionSpecInput",
            "catalog: [Connector!]!",
            "destinations: [AcquisitionDestination!]!",
            "items: [AcquisitionSource!]!",
            "connections: [AcquisitionConnection!]!",
            "intervalSeconds: Int!",
            "retentionDays: Int!",
        ] {
            assert!(schema.contains(field), "Missing {field}");
        }
        for kind in [
            "type AcquisitionConnection",
            "input AcquisitionSpecInput",
            "type AcquisitionSource",
        ] {
            let body = schema
                .split(&format!("{kind} {{"))
                .nth(1)
                .and_then(|tail| tail.split('}').next())
                .unwrap_or_default();
            assert!(!body.is_empty());
            for private in ["worker", "owner", "endpoint", "tenant", "secret"]
            {
                assert!(!body.contains(private));
            }
        }
    }

    #[test]
    fn administration_contracts_are_typed_and_paginated() {
        let schema = create_schema().as_sdl();
        for expected in [
            "ssoSettings: SsoSettings!",
            "type SsoSettings {",
            "organizationName: String!",
            "roleSyncConfigurations: [RoleSyncConfiguration!]!",
            "cedarPolicies: [CedarPolicy!]!",
            "type UserPage {",
            "type RolePage {",
            "after: String",
            "accessGraph(search: String, limit: Int): AccessGraph!",
            "type SearchPage {",
            "navigation: [NavigationHit!]!",
            "type NavigationHit {",
        ] {
            assert!(
                schema.contains(expected),
                "Missing typed contract: {expected}"
            );
        }
        assert!(!schema.contains("ssoSettings: JSON"));
    }

    #[test]
    fn administration_is_grouped_at_both_graphql_roots() {
        let schema = create_schema().as_sdl();
        for (root, nested) in [
            ("Query", "AdministrationQuery"),
            ("Mutation", "AdministrationMutation"),
        ] {
            let body = schema
                .split(&format!("type {root} {{"))
                .nth(1)
                .and_then(|tail| tail.split('}').next())
                .unwrap_or_default();
            assert!(body.contains(&format!("administration: {nested}!")));
            for orphan in [
                "ssoSettings",
                "setPasskeyMfa",
                "updateOrganization",
                "users(",
                "roles(",
                "setCedarPolicy",
            ] {
                assert!(
                    !body.contains(orphan),
                    "orphan administration field on {root}: {orphan}"
                );
            }
        }
        assert!(schema.contains(
            "accessGraph(search: String, limit: Int): AccessGraph!"
        ));
        assert!(schema.contains(
            "users(search: String, limit: Int, after: String): UserPage!"
        ));
        assert!(schema.contains(
            "roles(search: String, limit: Int, after: String): RolePage!"
        ));
    }

    #[test]
    fn schema_exposes_one_consistent_control_plane_vocabulary() {
        let schema = create_schema().as_sdl();
        for expected in [
            "scribeModels: ScribeModelCatalog!",
            "type ScribeModel",
            "specialistReport: PengoloSpecialistReport",
            "reasoningEfforts: [String!]!",
            "defaultReasoningEffort: String",
            "reasoningEffort: String",
            "type AuditEvent",
            "type GolSummary",
            "type GolWorkspace",
            "type GolPublication",
            "type GolValidation",
            "type GolSymbols",
            "type GolSourceFile",
            "input GolSourceFileInput",
            "enum GolSchemaProfile",
            "enum GolOntologyAccessAction",
            "type PipelineExecution",
            "sourceStoragePath: String",
            "sourceCollectionId: String",
            "sourceResourceId: String",
            "type PipelineOntologyBinding",
            "type RoleAssignment",
            "auditEvents(",
            "analyticalSnapshot(",
            "analyticalScope(",
            "analyticalDashboard(",
            "analyticalDashboards(",
            "saveAnalyticalDashboard(",
            "golOntologies(",
            "golOntologyWorkspace(",
            "golOntologySymbols(",
            "golOntologySchema(",
            "golOntologyCanManage(",
            "ontologyBindings(",
            "pipelineExecutions(",
            "structuredSearch(",
            "input: StructuredSearchInput!",
            "assignRoleToUser(",
            "setDataDomainGrant(",
            "enum DataDomainGrant",
            "unassignRoleFromUser(",
            "conversations(",
            "conversation(",
            "createConversation(",
            "updateConversation(",
            "deleteConversation(",
            "createMessage(",
            "updateMessage(",
            "deleteMessage(",
            "pipelineDefinitions(",
            "createPipeline(",
            "updatePipeline(",
            "deletePipeline(",
            "publishPipeline(",
            "updateOrganization(name: String!): Boolean!",
            "detectSsoProvider(domain: String!, address: String!): SsoProviderPreview!",
            "updateUser(",
            "deleteUser(",
            "deleteRole(",
            "conversationId",
            "messageId",
            "saveGolOntology(",
            "validateGolOntology(",
            "publishGolOntology(",
            "deleteGolOntology(",
            "bindGolOntology(",
        ] {
            assert!(
                schema.contains(expected),
                "missing schema contract: {expected}"
            );
        }
        assert!(schema.contains("type GraphGolReference"));
        assert!(schema.contains("ontologyVersion: String!"));
        assert!(schema.contains("sourceRevision: String!"));
        assert!(schema.contains("generationId: String!"));
        assert!(schema.contains("symbolKey: String!"));
        assert!(schema.contains("symbolKind: String!"));
        assert!(!schema.contains("type GraphOntologyReference"));
        assert!(!schema.contains("workflow"));
        for removed in [
            "type Ontology {",
            "type OntologyPublication",
            "pluginOntologies",
            "bindPluginOntology(",
            "ontologyWorkspace(",
            "ontologyHistory(",
            "ontologyDocument(",
            "authorOntology(",
            "saveOntologyDraft(",
            "savePluginOntology(",
            "publishOntology(",
            "retireOntology(",
        ] {
            assert!(
                !schema.contains(removed),
                "removed ontology contract: {removed}"
            );
        }
        assert!(schema.contains("sourceRevision: String!"));
        assert!(schema.contains("generation: String!"));
        assert!(schema.contains("references: [String!]!"));
    }
}
