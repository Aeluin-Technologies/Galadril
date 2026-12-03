//! Ephemeral least-authority delegation to existing authorized data services.

use std::collections::{HashMap, HashSet};
use std::io::{self, Write};
use std::sync::{Arc, Mutex, OnceLock, Weak};
use std::time::{Duration, Instant};

use anyhow::{Context, Result, bail, ensure};
use chrono::Timelike as _;
use galadril_document_compiler::tools::JobOperation;
use serde::Deserialize;
use serde_json::{Value, json};
use uuid::Uuid;

use crate::application::ports::conversation_store::{
    ConversationStore, EvidenceSource,
};
use crate::application::ports::document_compiler::DocumentCompiler;
use crate::application::ports::email::{EmailAuthority, EmailRejection};
use crate::application::ports::pengolo_store::Collection;
use crate::application::ports::relations_store::{
    GraphNode, GraphNodeKind, GraphSubgraph,
};
use crate::application::usecases::audit::{
    AuditAction, AuditService, AuditTarget,
};
use crate::application::usecases::authorization::{
    Authorization, Permission, QueryContext,
};
use crate::application::usecases::causal::{CausalService, EVIDENCE_TYPE};
use crate::application::usecases::explore::ExploreService;
use crate::application::usecases::identity::{
    IdentityService, IdentityUnavailable,
};
use crate::application::usecases::pengolo::{
    CompiledArtifact, PengoloService, Principal,
};
use crate::application::usecases::search::{
    GlobalSearchHit, SearchService, StructuredSearchQuery,
};
use crate::domain::pengolo::Record;

const MAX_CAPABILITIES: usize = 256;
const MAX_TOOL_OUTPUT_BYTES: usize = 262_144;

/// An operation-specific refusal established by trusted admission.
#[derive(Debug)]
enum ToolAccessRefused {
    EmailTenant,
    CompilerGeneration,
    TemplateGeneration,
}

impl std::fmt::Display for ToolAccessRefused {
    fn fmt(
        &self,
        formatter: &mut std::fmt::Formatter<'_>,
    ) -> std::fmt::Result {
        formatter.write_str(match self {
            Self::EmailTenant => "Email permission denied",
            Self::CompilerGeneration => {
                "Compilation requires a Pengolo generation"
            },
            Self::TemplateGeneration => {
                "Templates require a Pengolo generation"
            },
        })
    }
}

impl std::error::Error for ToolAccessRefused {}

#[path = "workspace_tools.rs"]
mod workspace;

pub use workspace::{WorkspaceIdentity, WorkspaceScope};

pub struct Scope {
    pub tenant_id: String,
    pub user_id: String,
    pub conversation_id: String,
    pub generation_id: String,
    pub context: QueryContext,
    pub expires: Instant,
    pub pengolo: bool,
    pub temporary: bool,
    pub workspace: Option<WorkspaceScope>,
}

#[derive(Default)]
pub struct Capabilities {
    scopes: Mutex<HashMap<String, Arc<Scope>>>,
}

pub struct CapabilityLease {
    token: String,
    registry: Arc<Capabilities>,
    revoke: bool,
}

impl CapabilityLease {
    pub fn token(&self) -> &str {
        &self.token
    }

    /// Queued compiler jobs retain bounded authority until expiry, not merely
    /// until HTTP returns.
    pub fn retain_until_expiry(mut self) -> String {
        self.revoke = false;
        std::mem::take(&mut self.token)
    }
}

impl Drop for CapabilityLease {
    /// Revocation follows stream ownership, including early transport
    /// failures.
    fn drop(&mut self) {
        if !self.revoke {
            return;
        }
        match self.registry.scopes.lock() {
            Ok(mut scopes) => {
                scopes.remove(&self.token);
            },
            Err(_) => tracing::error!(
                event.name = "chat.capability.revoke_failed",
                "Capability registry lock poisoned"
            ),
        }
    }
}

impl Capabilities {
    /// Binds a token to the authenticated actor rather than tool arguments.
    ///
    /// # Errors
    ///
    /// Returns an error when the live capability registry cannot admit the
    /// lease.
    pub fn delegate(
        self: &Arc<Self>,
        request: &crate::application::ports::conversation_agent::AgentRequest<
            '_,
        >,
    ) -> Result<CapabilityLease> {
        self.issue(Scope {
            tenant_id: request.tenant_id.to_owned(),
            user_id: request.user_id.to_owned(),
            conversation_id: request.conversation_id.to_owned(),
            generation_id: request.message_id.to_owned(),
            context: request.authorization.clone(),
            expires: Instant::now() + Duration::from_secs(900),
            pengolo: false,
            temporary: false,
            workspace: None,
        })
    }

    /// Registers a capability until its lease is revoked or the scope expires.
    /// Workspace callers may share an existing capability for the same scope.
    ///
    /// # Errors
    ///
    /// Returns an error if the scope has expired, the registry is full, or
    /// its lock is unavailable.
    pub fn issue(self: &Arc<Self>, scope: Scope) -> Result<CapabilityLease> {
        let mut scopes = self
            .scopes
            .lock()
            .map_err(|_| anyhow::anyhow!("Capability registry unavailable"))?;
        let now = Instant::now();
        ensure!(scope.expires > now, "Invalid chat capability");
        scopes.retain(|_, scope| scope.expires > now);

        if scope.workspace.is_some() &&
            let Some((token, _)) = scopes.iter().find(|(_, current)| {
                current.workspace == scope.workspace &&
                    current.tenant_id == scope.tenant_id &&
                    current.user_id == scope.user_id &&
                    current.conversation_id == scope.conversation_id &&
                    current.generation_id == scope.generation_id &&
                    current.pengolo == scope.pengolo &&
                    current.temporary == scope.temporary &&
                    current.context == scope.context &&
                    current.expires > now + Duration::from_secs(5) &&
                    current.expires <= scope.expires
            })
        {
            return Ok(CapabilityLease {
                token: token.clone(),
                registry: Arc::clone(self),
                revoke: false,
            });
        }
        ensure!(scopes.len() < MAX_CAPABILITIES, "Chat capacity exceeded");
        let token =
            format!("{}{}", Uuid::new_v4().simple(), Uuid::new_v4().simple());
        scopes.insert(token.clone(), Arc::new(scope));
        Ok(CapabilityLease {
            token,
            registry: Arc::clone(self),
            revoke: true,
        })
    }

    /// Obtains the live authority snapshot without holding the registry lock.
    ///
    /// # Errors
    ///
    /// Returns an error if the token is unknown, its deadline has elapsed,
    /// or the registry lock is unavailable.
    pub fn resolve(&self, token: &str) -> Result<Arc<Scope>> {
        let scopes = self
            .scopes
            .lock()
            .map_err(|_| anyhow::anyhow!("Capability registry unavailable"))?;
        let scope = scopes
            .get(token)
            .filter(|scope| scope.expires > Instant::now())
            .context("Invalid chat capability")?;
        Ok(Arc::clone(scope))
    }
}

#[derive(Deserialize)]
#[serde(tag = "operation", rename_all = "snake_case", deny_unknown_fields)]
pub enum ToolRequest {
    McpDelegate {
        capability_id: String,
        resource: String,
    },
    McpAuthorize {
        capability_id: String,
        resource: String,
    },
    ConversationMemory {
        id: Option<String>,
    },
    AgentState {
        key: String,
        value: Option<Value>,
    },
    RedactDocument {
        file_id: String,
        rules: Vec<crate::domain::redaction::RedactionRule>,
        request_id: String,
    },
    DocumentTemplates {
        request: galadril_document_compiler::tools::TemplateOperation,
    },
    CompileDocument {
        request: galadril_document_compiler::tools::CompileInput,
    },
    DocumentJob {
        request: JobOperation,
    },
    Email {
        request: Value,
    },
    Search {
        question: String,
        #[serde(default)]
        entity_id: Option<String>,
        #[serde(default = "default_limit")]
        limit: usize,
    },
    Graph {
        entity_id: String,
        #[serde(default = "default_depth")]
        depth: u8,
    },
    Causal {
        entity_id: String,
    },
    Context {
        kind: String,
        id: String,
    },
    Web {
        query: String,
    },
    ReadFile {
        file_id: String,
    },
    Evidence {
        filter: crate::domain::evidence::EvidenceFilter,
        query: Option<String>,
        after: Option<String>,
    },
    DocumentSearch {
        query: String,
        #[serde(default)]
        mode: crate::domain::document_retrieval::SearchMode,
    },
}

const fn default_limit() -> usize {
    10
}
const fn default_depth() -> u8 {
    1
}

pub struct ChatTools {
    mcp: super::mcp_delegation::McpDelegations,
    compiler: OnceLock<Arc<dyn DocumentCompiler>>,
    email: OnceLock<Arc<dyn crate::application::ports::email::EmailService>>,
    pub capabilities: Arc<Capabilities>,
    pengolo:
        OnceLock<Weak<crate::application::usecases::pengolo::PengoloService>>,
    identity: Arc<IdentityService>,
    auth: Arc<dyn Authorization>,
    audit: Arc<AuditService>,
    search: Arc<SearchService>,
    explore: Arc<ExploreService>,
    causal: Arc<CausalService>,
    store: Arc<dyn ConversationStore>,
}

impl ChatTools {
    /// Installs the compiler port used by document tools.
    ///
    /// # Errors
    ///
    /// Returns an error if a compiler has already been installed.
    pub fn set_document_compiler(
        &self,
        compiler: Arc<dyn DocumentCompiler>,
    ) -> Result<()> {
        self.compiler
            .set(compiler)
            .map_err(|_| anyhow::anyhow!("Compiler already configured"))
    }

    pub fn document_compiler_enabled(&self) -> bool {
        self.compiler.get().is_some()
    }

    /// Connects persisted generation tools without retaining their owning
    /// service.
    ///
    /// # Errors
    ///
    /// Returns an error if the generation service has already been registered.
    pub fn set_pengolo(
        &self,
        service: Weak<crate::application::usecases::pengolo::PengoloService>,
    ) -> Result<()> {
        self.pengolo
            .set(service)
            .map_err(|_| anyhow::anyhow!("Pengolo already initialized"))
    }

    fn pengolo_service(&self) -> Result<Arc<PengoloService>> {
        self.pengolo
            .get()
            .and_then(Weak::upgrade)
            .context("Pengolo unavailable")
    }

    /// Reads the exact generation bound to the capability's tenant and
    /// storage.
    async fn load_tool_generation(
        service: &PengoloService,
        scope: &Scope,
    ) -> Result<Record> {
        service
            .store
            .get(
                &scope.tenant_id,
                Collection::Generation,
                &scope.generation_id,
                scope.temporary,
            )
            .await?
            .context("Generation unavailable")
    }

    async fn record_sources(
        &self,
        scope: &Scope,
        sources: &[EvidenceSource],
    ) -> Result<()> {
        if scope.pengolo {
            self.pengolo_service()?
                .store
                .record_evidence(
                    &scope.tenant_id,
                    &scope.generation_id,
                    scope.temporary,
                    sources,
                )
                .await
        } else {
            self.store
                .record_generation_evidence(
                    &scope.tenant_id,
                    &scope.conversation_id,
                    &scope.generation_id,
                    sources,
                )
                .await
        }
    }

    /// Records the sources required to replay the projected neighborhood
    /// before disclosing it. A root resolved from a relation must have a
    /// source too.
    async fn record_tool_graph(
        &self,
        scope: &Scope,
        mut graph: GraphSubgraph,
        required_root: Option<&str>,
    ) -> Result<Value> {
        let sources = retain_replayable_graph(&mut graph, required_root)?;
        self.record_sources(scope, &sources).await?;
        Ok(graph_evidence(graph))
    }

    pub fn new(
        identity: Arc<IdentityService>,
        auth: Arc<dyn Authorization>,
        audit: Arc<AuditService>,
        search: Arc<SearchService>,
        explore: Arc<ExploreService>,
        causal: Arc<CausalService>,
        store: Arc<dyn ConversationStore>,
    ) -> Self {
        Self {
            mcp: super::mcp_delegation::McpDelegations::default(),
            compiler: OnceLock::new(),
            email: OnceLock::new(),
            capabilities: Arc::new(Capabilities::default()),
            pengolo: OnceLock::new(),
            identity,
            auth,
            audit,
            search,
            explore,
            causal,
            store,
        }
    }

    /// Installs the email port used by delegated tools.
    ///
    /// # Errors
    ///
    /// Returns an error if the email service has already been installed.
    pub fn set_email(
        &self,
        service: Arc<dyn crate::application::ports::email::EmailService>,
    ) -> Result<()> {
        self.email
            .set(service)
            .map_err(|_| anyhow::anyhow!("Email service already configured"))
    }

    /// Rechecks the parent generation before exposing delegated MCP scopes.
    ///
    /// # Errors
    ///
    /// Returns an error if the grant or parent is unavailable, live access is
    /// denied, or no full second remains when releasing the response.
    async fn authorize_mcp_delegation(
        &self,
        token: &str,
        capability_id: &str,
        resource: &str,
    ) -> Result<Value> {
        let grant = self.mcp.resolve(token, capability_id, resource)?;
        if self.authorize_conversation_mcp(&grant).await? {
            return mcp_authorization_response(
                &grant,
                ["workspace:use".into()],
                Instant::now(),
            );
        }
        let service = self.pengolo_service()?;
        let (generation, context) =
            Self::load_mcp_generation(&service, &grant).await?;
        let actor = Principal {
            tenant: &grant.tenant,
            user: &grant.user,
            context: &context,
        };
        self.identity
            .verify_user(&grant.tenant, &grant.user)
            .await?;
        let scopes = service
            .authorize_mcp(
                &actor,
                &generation,
                grant.temporary,
                capability_id,
                resource,
            )
            .await?;
        let response =
            mcp_authorization_response(&grant, scopes, Instant::now())?;
        tracing::info!(event.name="mcp.delegation.authorized", mcp_id=%capability_id, generation_id=%grant.generation);
        Ok(response)
    }

    /// Reauthorizes a persisted Pengolo capability before reconstructing its
    /// scope.
    async fn resolve_persisted_tool_scope(
        &self,
        token: &str,
    ) -> Result<Scope> {
        let service = self.pengolo_service()?;
        let (tenant, generation, temporary) =
            service.store.resolve_capability(token).await?;
        let context: QueryContext = generation
            .data
            .get("authorization")
            .map(QueryContext::deserialize)
            .transpose()?
            .unwrap_or_default();
        let actor = Principal {
            tenant: &tenant,
            user: &generation.owner_id,
            context: &context,
        };
        service
            .authorize_generation(&actor, &generation, temporary)
            .await?;
        Ok(Scope {
            tenant_id: tenant,
            user_id: generation.owner_id,
            conversation_id: generation
                .data
                .get("chatId")
                .and_then(Value::as_str)
                .context("Invalid generation chat")?
                .into(),
            generation_id: generation.id,
            context,
            expires: Instant::now() + Duration::from_secs(30),
            pengolo: true,
            temporary,
            workspace: None,
        })
    }

    /// Admits only generation-bound compiler calls before using the port.
    fn generation_compiler(
        &self,
        scope: &Scope,
        refusal: ToolAccessRefused,
    ) -> Result<&dyn DocumentCompiler> {
        ensure!(scope.pengolo, refusal);
        self.compiler
            .get()
            .map(Arc::as_ref)
            .context("Document compiler unavailable")
    }

    /// Handles compiler job actions after the caller's live identity check.
    async fn execute_document_job(
        &self,
        token: &str,
        scope: &Scope,
        context: &QueryContext,
        request: JobOperation,
    ) -> Result<Value> {
        let compiler = self.generation_compiler(
            scope,
            ToolAccessRefused::CompilerGeneration,
        )?;

        match request {
            JobOperation::Status { job_id } => {
                compiler.job(token, &job_id, false).await
            },
            JobOperation::Cancel { job_id } => {
                compiler.job(token, &job_id, true).await
            },
            JobOperation::SaveBatch { job_ids, name } => {
                self.pengolo_service()?
                    .save_compiled_batch(token, compiler, &job_ids, &name)
                    .await
            },
            JobOperation::Save { job_id, name } => {
                // A fetched PDF cannot be published without a destination.
                let service = self.pengolo_service()?;
                let pdf = compiler.pdf(token, &job_id).await?;
                let generation =
                    Self::load_tool_generation(&service, scope).await?;
                let actor = Principal {
                    tenant: &scope.tenant_id,
                    user: &scope.user_id,
                    context,
                };

                service
                    .save_compiled_artifact(
                        &actor,
                        &generation,
                        token,
                        CompiledArtifact {
                            id: &job_id,
                            name: &name,
                            mime: "application/pdf",
                            bytes: pdf,
                        },
                    )
                    .await
            },
        }
    }

    /// Rechecks live access for every call, including concurrent framework
    /// tools.
    ///
    /// # Errors
    ///
    /// Returns an error if the capability or live authorization is invalid,
    /// execution or audit recording fails, or the result exceeds its output
    /// limit.
    pub async fn execute(
        &self,
        token: &str,
        request: ToolRequest,
    ) -> Result<Value> {
        if let ToolRequest::McpAuthorize {
            capability_id,
            resource,
        } = &request
        {
            return self
                .authorize_mcp_delegation(token, capability_id, resource)
                .await;
        }
        let output_limit =
            if matches!(&request, ToolRequest::AgentState { .. }) {
                crate::domain::pengolo::MAX_AGENT_STATE_BYTES
            } else {
                MAX_TOOL_OUTPUT_BYTES
            };
        let cached_scope = self.capabilities.resolve(token);
        let persisted_scope;
        let scope = match &cached_scope {
            Ok(scope) => scope.as_ref(),
            Err(_) => {
                persisted_scope =
                    self.resolve_persisted_tool_scope(token).await?;
                &persisted_scope
            },
        };

        execute_audited_tool(
            &self.identity,
            self.auth.as_ref(),
            &self.audit,
            scope,
            output_limit,
            async move |context| {
                self.dispatch_tool(token, scope, context, request).await
            },
        )
        .await
    }

    /// Dispatches a scoped request after the common live access check.
    async fn dispatch_tool(
        &self,
        token: &str,
        scope: &Scope,
        context: &QueryContext,
        request: ToolRequest,
    ) -> Result<Value> {
        match request {
            ToolRequest::McpDelegate {
                capability_id,
                resource,
            } => {
                if scope.pengolo {
                    let service = self.pengolo_service()?;
                    let generation = service.store.get(&scope.tenant_id, crate::application::ports::pengolo_store::Collection::Generation, &scope.generation_id, scope.temporary).await?.context("MCP generation unavailable")?;
                    let actor = Principal {
                        tenant: &scope.tenant_id,
                        user: &scope.user_id,
                        context,
                    };
                    service
                        .authorize_mcp(
                            &actor,
                            &generation,
                            scope.temporary,
                            &capability_id,
                            &resource,
                        )
                        .await?;
                } else {
                    ensure!(
                        scope.workspace.is_none() &&
                            capability_id ==
                                crate::domain::mcp_workspace::CAPABILITY &&
                            resource ==
                                crate::domain::mcp_workspace::resource(),
                        "MCP delegation denied"
                    );
                }
                let issued =
                    self.mcp.issue(super::mcp_delegation::McpContext {
                        tenant: scope.tenant_id.clone(),
                        user: scope.user_id.clone(),
                        generation: scope.generation_id.clone(),
                        temporary: scope.temporary,
                        capability: capability_id,
                        resource,
                        expires: Instant::now() + Duration::from_secs(60),
                        parent: token.into(),
                    })?;
                Ok(
                    json!({"token": issued.token, "expires_in": issued.expires_in}),
                )
            },
            ToolRequest::McpAuthorize { .. } => {
                anyhow::bail!("MCP delegation denied")
            },
            ToolRequest::ConversationMemory { id } => {
                ensure!(
                    scope.pengolo && !scope.temporary,
                    "Conversation memory unavailable"
                );
                let service = self.pengolo_service()?;
                let generation =
                    Self::load_tool_generation(&service, scope).await?;
                let actor = Principal {
                    tenant: &scope.tenant_id,
                    user: &scope.user_id,
                    context,
                };
                service
                    .conversation_memory(&actor, &generation, id.as_deref())
                    .await
            },
            ToolRequest::AgentState { key, value } => {
                ensure!(scope.pengolo, "State requires a Pengolo generation");
                let service = self.pengolo_service()?;
                let generation =
                    Self::load_tool_generation(&service, scope).await?;
                let actor = Principal {
                    tenant: &scope.tenant_id,
                    user: &scope.user_id,
                    context,
                };
                service.agent_state(&actor, &generation, &key, value).await
            },
            ToolRequest::RedactDocument {
                file_id,
                rules,
                request_id,
            } => {
                ensure!(
                    scope.pengolo,
                    "Redaction requires a Pengolo generation"
                );
                let service = self.pengolo_service()?;
                let generation =
                    Self::load_tool_generation(&service, scope).await?;
                let actor = Principal {
                    tenant: &scope.tenant_id,
                    user: &scope.user_id,
                    context,
                };
                service
                    .redact_attached_document(
                        &actor,
                        &generation,
                        &file_id,
                        rules,
                        &request_id,
                    )
                    .await
            },
            ToolRequest::DocumentTemplates { request } => {
                let compiler = self.generation_compiler(
                    scope,
                    ToolAccessRefused::TemplateGeneration,
                )?;
                self.pengolo_service()?
                    .compiler_templates(token, compiler, request)
                    .await
            },
            ToolRequest::CompileDocument { request } => {
                self.generation_compiler(
                    scope,
                    ToolAccessRefused::CompilerGeneration,
                )?
                .compile(token, request)
                .await
            },
            ToolRequest::DocumentJob { request } => {
                self.execute_document_job(token, scope, context, request)
                    .await
            },
            ToolRequest::Email { request } => {
                ensure!(
                    self.auth
                        .is_authorized(
                            &scope.user_id,
                            &scope.tenant_id,
                            Permission::View,
                            "tenant",
                            &scope.tenant_id,
                            Some(context)
                        )
                        .await?,
                    ToolAccessRefused::EmailTenant
                );
                let service =
                    self.email.get().context("Email tools unavailable")?;
                service
                    .operation(
                        &scope.tenant_id,
                        &scope.user_id,
                        &request,
                        EmailAuthority::Delegated,
                    )
                    .await
            },
            ToolRequest::Context { kind, id } => {
                ensure!(
                    scope.pengolo,
                    "Graph context requires a Pengolo generation"
                );
                let service = self.pengolo_service()?;
                let generation =
                    Self::load_tool_generation(&service, scope).await?;
                ensure!(
                    generation
                        .data
                        .get("input")
                        .and_then(|input| input.get("graphContext")) ==
                        Some(&json!({"kind":kind,"id":id})),
                    "Graph context changed"
                );
                let resource = match kind.as_str() {
                    "entity" => "entity_state",
                    "event" => "event",
                    "relation" => "relation",
                    _ => bail!("Invalid graph context"),
                };
                let root = if resource == "relation" {
                    self.explore
                        .relation_context_root(
                            &scope.tenant_id,
                            &scope.user_id,
                            context,
                            &id,
                        )
                        .await?
                } else {
                    ensure!(
                        self.auth
                            .is_authorized(
                                &scope.user_id,
                                &scope.tenant_id,
                                Permission::View,
                                resource,
                                &id,
                                Some(context)
                            )
                            .await?,
                        "Graph context unavailable"
                    );
                    id
                };
                let graph = self
                    .explore
                    .entity_relations_filtered(
                        &scope.tenant_id,
                        &scope.user_id,
                        context,
                        &root,
                        2,
                        50,
                    )
                    .await?;
                let required_root =
                    (resource == "relation").then_some(root.as_str());
                let neighborhood = self
                    .record_tool_graph(scope, graph, required_root)
                    .await?;
                Ok(json!({"root": root, "neighborhood": neighborhood}))
            },
            ToolRequest::DocumentSearch { query, mode } => {
                ensure!(
                    scope.pengolo,
                    "Document search requires a Pengolo generation"
                );
                let service = self.pengolo_service()?;
                let generation =
                    Self::load_tool_generation(&service, scope).await?;
                let actor = Principal {
                    tenant: &scope.tenant_id,
                    user: &scope.user_id,
                    context,
                };
                service
                    .document_search_tool(&actor, &generation, &query, mode)
                    .await
            },
            ToolRequest::ReadFile { file_id } => {
                ensure!(
                    scope.pengolo,
                    "File reading requires a Pengolo generation"
                );
                let service = self.pengolo_service()?;
                let generation =
                    Self::load_tool_generation(&service, scope).await?;
                let actor = Principal {
                    tenant: &scope.tenant_id,
                    user: &scope.user_id,
                    context,
                };
                service.read_file_tool(&actor, &generation, &file_id).await
            },
            ToolRequest::Web { query } => {
                ensure!(
                    scope.pengolo,
                    "Web search requires a Pengolo generation"
                );
                let service = self.pengolo_service()?;
                let generation =
                    Self::load_tool_generation(&service, scope).await?;
                let input: crate::domain::pengolo::SendInput =
                    crate::domain::pengolo::SendInput::deserialize(
                        generation
                            .data
                            .get("input")
                            .context("Missing generation input")?,
                    )?;
                ensure!(
                    input.web_search ||
                        input.web_query.as_deref() == Some(query.as_str()),
                    "Web search is disabled"
                );
                service.web_search(&query).await
            },
            ToolRequest::Evidence {
                filter,
                query,
                after,
            } => {
                let page=self.search.evidence(&scope.tenant_id, &scope.user_id, context, crate::application::usecases::evidence::EvidenceRequest { filter, query: query.as_deref(), limit: 3, after: after.as_deref() }).await?;
                let sources = page
                    .items
                    .iter()
                    .map(|row| {
                        source("event", &row.event_id, None, None, None)
                    })
                    .collect::<Vec<_>>();
                self.record_sources(scope, &sources).await?;
                Ok(serde_json::to_value(page)?)
            },
            ToolRequest::Search {
                question,
                entity_id,
                limit,
            } => {
                ensure!(
                    !question.trim().is_empty() &&
                        question.len() <= 4096 &&
                        (1..=50).contains(&limit),
                    "Invalid search bounds"
                );
                ensure!(
                    entity_id
                        .as_deref()
                        .is_none_or(|value| !value.trim().is_empty() &&
                            value.len() <= 256),
                    "Invalid entity selector"
                );
                let hits = self
                    .search
                    .structured_search(
                        &scope.tenant_id,
                        &scope.user_id,
                        context,
                        StructuredSearchQuery {
                            text: if entity_id.is_some() {
                                None
                            } else {
                                Some(&question)
                            },
                            entity_id: entity_id.as_deref(),
                            ..StructuredSearchQuery::default()
                        },
                        limit,
                    )
                    .await?;
                let mut sources = Vec::with_capacity(hits.len() * 2);
                for hit in &hits {
                    match hit {
                        GlobalSearchHit::EntityState {
                            entity_id,
                            state_type,
                            state,
                        } => {
                            sources.push(source(
                                "entity_state",
                                entity_id,
                                Some(entity_id),
                                None,
                                state_type.as_deref(),
                            ));
                            if let Some(event_id) =
                                state.get("event_id").and_then(Value::as_str)
                            {
                                sources.push(source(
                                    "event",
                                    event_id,
                                    Some(entity_id),
                                    None,
                                    state_type.as_deref(),
                                ));
                            }
                        },
                        GlobalSearchHit::Event { event_id, .. } => sources
                            .push(source("event", event_id, None, None, None)),
                        GlobalSearchHit::Embedding {
                            entity_id,
                            modality,
                            metadata,
                            ..
                        } => {
                            sources.push(source(
                                "entity_state",
                                entity_id,
                                Some(entity_id),
                                Some(modality),
                                None,
                            ));
                            if let Some(event_id) = metadata
                                .get("event_id")
                                .and_then(Value::as_str)
                            {
                                sources.push(source(
                                    "event",
                                    event_id,
                                    Some(entity_id),
                                    Some(modality),
                                    None,
                                ));
                            }
                        },
                    }
                }
                self.record_sources(scope, &sources).await?;
                Ok(
                    json!({"evidence": hits.into_iter().map(evidence).collect::<Vec<_>>() }),
                )
            },
            ToolRequest::Graph { entity_id, depth } => {
                ensure!(
                    !entity_id.is_empty() &&
                        entity_id.len() <= 256 &&
                        (1..=2).contains(&depth),
                    "Invalid graph bounds"
                );
                let graph = self
                    .explore
                    .entity_relations_filtered(
                        &scope.tenant_id,
                        &scope.user_id,
                        context,
                        &entity_id,
                        depth,
                        50,
                    )
                    .await?;
                self.record_tool_graph(scope, graph, None).await
            },
            ToolRequest::Causal { entity_id } => {
                ensure!(
                    !entity_id.trim().is_empty() && entity_id.len() <= 256,
                    "Invalid causal target"
                );
                let analysis = self
                    .causal
                    .latest(
                        &scope.tenant_id,
                        &scope.user_id,
                        context,
                        &entity_id,
                    )
                    .await?;
                if let Some(analysis) = &analysis {
                    self.record_sources(
                        scope,
                        &[source(
                            EVIDENCE_TYPE,
                            &analysis.evidence_id(),
                            Some(&entity_id),
                            None,
                            None,
                        )],
                    )
                    .await?;
                }
                Ok(
                    json!({"analyses": analysis.into_iter().collect::<Vec<_>>() }),
                )
            },
        }
    }
}

/// Runs a tool with one audit identity and a freshly checked actor and policy.
///
/// Explicit live access refusals have a distinct audit outcome from dependency
/// failures. The tool runs only after an attempt is recorded and access is
/// verified.
async fn execute_audited_tool(
    identity: &IdentityService,
    authorization: &dyn Authorization,
    audit: &AuditService,
    scope: &Scope,
    output_limit: usize,
    run: impl AsyncFnOnce(&QueryContext) -> Result<Value>,
) -> Result<Value> {
    let mut context = scope.context.clone();
    context.hour_utc = i64::from(chrono::Utc::now().hour());
    let operation = audit
        .begin(
            &scope.tenant_id,
            &scope.user_id,
            AuditTarget::new(
                AuditAction::ScribeDatabaseQuery,
                "conversation",
                &scope.conversation_id,
            )
            .with_details(json!({"generation_id": scope.generation_id})),
            &context,
        )
        .await?;
    if let Err(error) =
        identity.verify_user(&scope.tenant_id, &scope.user_id).await
    {
        if error.is::<IdentityUnavailable>() {
            operation.denied("identity_denied").await?;
        } else {
            operation.failed("identity_dependency_failed").await?;
        }
        return Err(error);
    }

    if !scope.pengolo {
        match authorization
            .is_authorized(
                &scope.user_id,
                &scope.tenant_id,
                Permission::Edit,
                "conversation",
                &scope.conversation_id,
                Some(&context),
            )
            .await
        {
            Ok(true) => {},
            Ok(false) => {
                operation.denied("authorization_denied").await?;
                bail!("Authorization denied");
            },
            Err(error) => {
                operation.failed("authorization_dependency_failed").await?;
                return Err(error);
            },
        }
    }

    match run(&context).await {
        Ok(value) => {
            if !tool_output_fits(&value, output_limit)? {
                operation.failed("tool_output_limit").await?;
                bail!("Tool output exceeds limit");
            }
            operation.succeeded().await?;
            Ok(value)
        },
        Err(error) => {
            if error.is::<ToolAccessRefused>() ||
                matches!(
                    error.downcast_ref(),
                    Some(EmailRejection::Forbidden)
                )
            {
                operation.denied("authorization_denied").await?;
            } else {
                operation.failed("authorized_tool_failed").await?;
            }
            Err(error)
        },
    }
}

/// Checks the compact JSON wire size without allocating a second response.
fn tool_output_fits(value: &Value, limit: usize) -> Result<bool> {
    struct Budget(Option<usize>);

    impl Write for Budget {
        fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
            self.0 = self
                .0
                .and_then(|remaining| remaining.checked_sub(bytes.len()));
            if self.0.is_none() {
                return Err(io::ErrorKind::WriteZero.into());
            }
            Ok(bytes.len())
        }

        fn flush(&mut self) -> io::Result<()> {
            Ok(())
        }
    }

    let mut budget = Budget(Some(limit));
    let result = serde_json::to_writer(&mut budget, value);
    if budget.0.is_none() {
        return Ok(false);
    }
    result?;
    Ok(true)
}

/// Rechecks expiry after live authorization, which can outlast the grant.
///
/// # Errors
///
/// Returns an error when the response would report a zero-second lifetime.
fn mcp_authorization_response(
    grant: &super::mcp_delegation::McpContext,
    scopes: impl IntoIterator<Item = String>,
    now: Instant,
) -> Result<Value> {
    let expires_in = grant.remaining_seconds_at(now)?;
    let scopes = Value::Array(scopes.into_iter().map(Value::String).collect());
    Ok(json!({
        "active": true,
        "subject": grant.user,
        "tenant": grant.tenant,
        "generation": grant.generation,
        "resource": grant.resource,
        "scopes": scopes,
        "expires_in": expires_in,
    }))
}

/// Omits graph properties that can encode dependencies absent from node
/// grants.
fn graph_evidence(graph: GraphSubgraph) -> Value {
    json!({
        "nodes": graph.nodes.into_iter().map(|node| json!({"id": node.id, "kind": node.kind.as_str(), "label": node.kind.as_str(), "properties": {}})).collect::<Vec<_>>(),
        "edges": graph.edges.into_iter().map(|edge| json!({"from_id": edge.from_id, "to_id": edge.to_id, "label": edge.label, "properties": {}})).collect::<Vec<_>>()
    })
}

/// Keeps only nodes with their own replay authority and edges between them.
fn retain_replayable_graph(
    graph: &mut GraphSubgraph,
    required_root: Option<&str>,
) -> Result<Vec<EvidenceSource>> {
    let mut sources = Vec::with_capacity(graph.nodes.len());
    graph.nodes.retain(|node| {
        let Some(source) = graph_source(node) else {
            return false;
        };
        sources.push(source);
        true
    });

    let node_ids: HashSet<_> =
        graph.nodes.iter().map(|node| node.id.as_str()).collect();
    ensure!(
        required_root.is_none_or(|root| node_ids.contains(root)),
        "Graph context unavailable"
    );
    graph.edges.retain(|edge| {
        node_ids.contains(edge.from_id.as_str()) &&
            node_ids.contains(edge.to_id.as_str())
    });
    Ok(sources)
}

/// Uses structural roles for authority. States depend on multiple resources
/// whose identifiers the filtered neighborhood can omit.
fn graph_source(node: &GraphNode) -> Option<EvidenceSource> {
    let resource_type = match node.kind {
        GraphNodeKind::Entity => "entity_state",
        GraphNodeKind::Event => "event",
        _ => return None,
    };
    Some(source(resource_type, &node.id, Some(&node.id), None, None))
}

fn evidence(hit: GlobalSearchHit) -> Value {
    match hit {
        GlobalSearchHit::EntityState {
            entity_id, state, ..
        } => {
            json!({"kind": "entity_state", "entity_id": entity_id, "state": state})
        },
        GlobalSearchHit::Event {
            event_id,
            event_type,
            event_time_ms,
            properties,
        } => {
            json!({"kind": "event", "event_id": event_id, "event_type": event_type, "event_time_ms": event_time_ms, "properties": properties})
        },
        GlobalSearchHit::Embedding {
            entity_id,
            modality,
            created_at_ms,
            metadata,
            score,
        } => {
            json!({"kind": "embedding", "entity_id": entity_id, "modality": modality, "created_at_ms": created_at_ms, "metadata": metadata, "score": score})
        },
    }
}

fn source(
    resource_type: &str,
    resource_id: &str,
    entity_id: Option<&str>,
    modality: Option<&str>,
    state_type: Option<&str>,
) -> EvidenceSource {
    EvidenceSource {
        resource_type: resource_type.to_owned(),
        resource_id: resource_id.to_owned(),
        manage: false,
        entity_id: entity_id.map(str::to_owned),
        modality: modality.map(str::to_owned),
        state_type: state_type.map(str::to_owned),
    }
}

#[cfg(test)]
mod tests {
    use std::cell::Cell;
    use std::sync::Arc;
    use std::time::{Duration, Instant};

    use anyhow::{Result, ensure};
    use testcontainers_modules::postgres::Postgres;
    use testcontainers_modules::testcontainers::ContainerAsync;

    use super::*;
    use crate::adapters::outbound::database::conversations::PgConversationStore;
    use crate::application::ports::audit_store::AuditOutcome;
    use crate::application::ports::conversation_store::{
        MessageRole, MessageStatus, NewConversation, NewConversationMessage,
    };
    use crate::application::ports::relations_store::{
        GraphEdge, RelationsStore,
    };
    use crate::application::ports::user_directory::{
        UserDirectory, UserStatus,
    };
    use crate::application::test_support::{
        AuthorizationDecision, TestAuditStore, TestAuthorization, audit,
        identity,
    };

    struct ToolFixture {
        tools: ChatTools,
        authorization: Arc<TestAuthorization>,
        audit: Arc<TestAuditStore>,
        conversations: Arc<PgConversationStore>,
        _database: ContainerAsync<Postgres>,
    }

    async fn tool_fixture(
        relations: Option<Arc<dyn RelationsStore>>,
    ) -> Result<ToolFixture> {
        use galadril_registry::grpc::registry_client;
        use testcontainers_modules::testcontainers::ImageExt as _;
        use testcontainers_modules::testcontainers::runners::AsyncRunner as _;

        use crate::adapters::outbound::database::causal::PgCausalStore;
        use crate::adapters::outbound::database::connection::Database;
        use crate::adapters::outbound::database::entity_states::PgEntityStateStore;
        use crate::adapters::outbound::database::iam::PgIamStore;
        use crate::adapters::outbound::database::relations_age::PgAgeRelationsStore;
        use crate::adapters::outbound::database::search::PgSearchStore;
        use crate::adapters::outbound::embedding::text::FakeEmbeddingGenerator;
        use crate::application::usecases::gol::GolService;

        let role = "CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app;";
        let container = Postgres::default()
            .with_init_sql(role.as_bytes().to_vec())
            .with_tag("18.6-alpine")
            .start()
            .await?;
        let database = Database::connect(&format!(
            "postgres://galadril_app:galadril_app@{}:{}/postgres",
            container.get_host().await?,
            container.get_host_port_ipv4(5432).await?,
        ))
        .await?;
        let (audit, recorded) = audit();
        let identity = identity(true);
        let authorization =
            TestAuthorization::new(AuthorizationDecision::Allow);
        let states = Arc::new(PgEntityStateStore::new(database.clone()));
        let gol = Arc::new(
            GolService::from_environment(
                registry_client("http://127.0.0.1:1")?,
                Arc::clone(&identity),
                Arc::new(PgIamStore::new(database.clone())),
                authorization.clone(),
                None,
                "http://127.0.0.1:1",
                "unused",
            )
            .await?,
        );
        let relations = relations.unwrap_or_else(|| {
            Arc::new(PgAgeRelationsStore::new(database.clone()))
        });
        let conversations =
            Arc::new(PgConversationStore::new(database.clone()));
        let tools = ChatTools::new(
            identity,
            authorization.clone(),
            audit,
            Arc::new(SearchService::new(
                states.clone(),
                Arc::new(PgSearchStore::new(database.clone())),
                Arc::new(FakeEmbeddingGenerator::new()),
                authorization.clone(),
            )),
            Arc::new(ExploreService::new(
                states,
                relations,
                authorization.clone(),
                "graph",
            )),
            Arc::new(CausalService::new(
                Arc::new(PgCausalStore::new(database.clone())),
                authorization.clone(),
                gol,
            )),
            conversations.clone(),
        );
        Ok(ToolFixture {
            tools,
            authorization,
            audit: recorded,
            conversations,
            _database: container,
        })
    }

    struct MixedGraph(GraphSubgraph);

    #[async_trait::async_trait]
    impl RelationsStore for MixedGraph {
        async fn k_hop_neighbors(
            &self,
            tenant_id: &str,
            graph_name: &str,
            entity_id: &str,
            depth: u8,
            limit: usize,
        ) -> Result<GraphSubgraph> {
            ensure!((tenant_id, graph_name) == ("tenant_a", "graph"));
            ensure!((entity_id, depth, limit) == ("entity_a", 1, 50));
            Ok(self.0.clone())
        }
    }

    #[tokio::test]
    async fn execute_graph_records_only_replayable_neighborhood() -> Result<()>
    {
        let node = |id: &str, kind, properties| GraphNode {
            id: id.into(),
            kind,
            ontology_ref: None,
            properties,
        };
        let edge = |from: &str, to: &str, label: &str| GraphEdge {
            from_id: from.into(),
            to_id: to.into(),
            label: label.into(),
            properties: json!({"details": "not projected"}),
        };
        let fixture = tool_fixture(Some(Arc::new(MixedGraph(GraphSubgraph {
            nodes: vec![
                node("entity_a", GraphNodeKind::Entity, json!({"name": "example"})),
                node("event_a", GraphNodeKind::Event, json!({"details": "example"})),
                node(
                    "state_a",
                    GraphNodeKind::State,
                    json!({"entity_id": "entity_a", "event_id": "event_a"}),
                ),
            ],
            edges: vec![
                edge("entity_a", "event_a", "APPEARS_IN"),
                edge("event_a", "state_a", "LEADS_TO"),
            ],
        }))))
        .await?;
        let conversation_id = "dddddddddddddddddddddddddddddddd";
        let generation_id = "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee";
        fixture
            .conversations
            .create_conversation(
                "tenant_a",
                &NewConversation {
                    conversation_id,
                    owner_id: "user_a",
                    title: "Graph evidence",
                },
            )
            .await?;
        fixture
            .conversations
            .begin_generation(
                "tenant_a",
                conversation_id,
                generation_id,
                &NewConversationMessage {
                    message_id: generation_id,
                    role: MessageRole::User,
                    content: "Show graph evidence",
                    model_alias: None,
                    status: MessageStatus::Pending,
                    created_by: "user_a",
                    attachments: &[],
                },
            )
            .await?;
        let lease = fixture.tools.capabilities.issue(Scope {
            conversation_id: conversation_id.into(),
            generation_id: generation_id.into(),
            ..scope()
        })?;

        let graph_request = || ToolRequest::Graph {
            entity_id: "entity_a".into(),
            depth: 1,
        };
        let result = fixture
            .tools
            .execute(lease.token(), graph_request())
            .await?;

        assert_eq!(
            result,
            json!({
                "nodes": [
                    {"id": "entity_a", "kind": "Entity", "label": "Entity", "properties": {}},
                    {"id": "event_a", "kind": "Event", "label": "Event", "properties": {}}
                ],
                "edges": [
                    {"from_id": "entity_a", "to_id": "event_a", "label": "APPEARS_IN", "properties": {}}
                ]
            })
        );
        let mut sources = fixture
            .conversations
            .generation_evidence(
                "tenant_a",
                conversation_id,
                generation_id,
                "user_a",
            )
            .await?
            .context("Missing persisted graph evidence")?;
        sources.sort_unstable_by(|left, right| {
            left.resource_type.cmp(&right.resource_type)
        });
        assert_eq!(
            sources,
            [
                source(
                    "entity_state",
                    "entity_a",
                    Some("entity_a"),
                    None,
                    None
                ),
                source("event", "event_a", Some("event_a"), None, None),
            ]
        );

        fixture
            .conversations
            .fail_generation(
                "tenant_a",
                conversation_id,
                generation_id,
                generation_id,
                "user_a",
            )
            .await?;
        let Err(error) =
            fixture.tools.execute(lease.token(), graph_request()).await
        else {
            bail!("A graph response requires a writable evidence ledger");
        };
        assert_eq!(
            error.to_string(),
            "Generation evidence is no longer writable"
        );
        Ok(())
    }

    #[derive(Default)]
    struct MailOperations {
        calls: Mutex<Vec<String>>,
    }

    #[async_trait::async_trait]
    impl crate::application::ports::email::EmailService for MailOperations {
        fn authenticates(&self, _supplied: &str) -> bool {
            false
        }

        async fn operation(
            &self,
            tenant: &str,
            user: &str,
            request: &Value,
            authority: EmailAuthority,
        ) -> Result<Value> {
            ensure!(tenant == "tenant_a" && user == "user_a");
            ensure!(authority == EmailAuthority::Delegated);
            let operation = request
                .get("operation")
                .and_then(Value::as_str)
                .context("Missing email operation")?;
            self.calls
                .lock()
                .map_err(|error| {
                    anyhow::anyhow!("email test lock poisoned: {error}")
                })?
                .push(operation.into());
            if operation == "label" {
                bail!(EmailRejection::Forbidden);
            }
            Ok(json!({"accounts": []}))
        }
    }

    #[tokio::test]
    async fn execute_distinguishes_mail_policy_refusals() -> Result<()> {
        let fixture = tool_fixture(None).await?;
        let mail = Arc::new(MailOperations::default());
        fixture.tools.set_email(mail.clone())?;
        let lease = fixture.tools.capabilities.issue(scope())?;
        let email = |name| ToolRequest::Email {
            request: json!({"operation": name}),
        };
        assert_eq!(
            fixture
                .tools
                .execute(lease.token(), email("accounts"))
                .await?,
            json!({"accounts": []})
        );
        assert!(
            fixture
                .tools
                .execute(lease.token(), email("label"))
                .await
                .is_err()
        );

        fixture
            .authorization
            .denied_permissions
            .lock()
            .map_err(|error| {
                anyhow::anyhow!("authorization test lock poisoned: {error}")
            })?
            .push(Permission::View);
        assert!(
            fixture
                .tools
                .execute(lease.token(), email("accounts"))
                .await
                .is_err()
        );
        assert_eq!(
            mail.calls
                .lock()
                .map_err(|error| {
                    anyhow::anyhow!("email test lock poisoned: {error}")
                })?
                .as_slice(),
            ["accounts", "label"]
        );
        assert_tool_audit(
            &fixture.audit,
            &[
                AuditOutcome::Succeeded,
                AuditOutcome::Denied,
                AuditOutcome::Denied,
            ],
        )
    }

    #[derive(Debug, PartialEq, Eq)]
    enum CompilerCall {
        Job { cancel: bool },
        Pdf,
    }

    #[derive(Default)]
    struct CompilerOperations {
        calls: Mutex<Vec<CompilerCall>>,
    }

    #[async_trait::async_trait]
    impl DocumentCompiler for CompilerOperations {
        async fn templates(
            &self,
            _capability: &str,
            _operation: galadril_document_compiler::tools::TemplateOperation,
        ) -> Result<Value> {
            bail!("Unexpected templates call")
        }

        async fn compile(
            &self,
            _capability: &str,
            _input: galadril_document_compiler::tools::CompileInput,
        ) -> Result<Value> {
            bail!("Unexpected compile call")
        }

        async fn job(
            &self,
            capability: &str,
            id: &str,
            cancel: bool,
        ) -> Result<Value> {
            ensure!(
                capability.len() == 64 &&
                    id.len() == 64 &&
                    id.bytes().all(|byte| byte == b'a')
            );
            self.calls
                .lock()
                .map_err(|error| {
                    anyhow::anyhow!("compiler test lock poisoned: {error}")
                })?
                .push(CompilerCall::Job { cancel });
            Ok(json!({"cancel": cancel}))
        }

        async fn template(
            &self,
            _capability: &str,
            _id: &str,
            _version: &str,
        ) -> Result<galadril_document_compiler::domain::Template> {
            bail!("Unexpected template call")
        }

        async fn pdf(&self, _capability: &str, _id: &str) -> Result<Vec<u8>> {
            self.calls
                .lock()
                .map_err(|error| {
                    anyhow::anyhow!("compiler test lock poisoned: {error}")
                })?
                .push(CompilerCall::Pdf);
            Ok(Vec::new())
        }
    }

    #[tokio::test]
    async fn execute_checks_compiler_publication_dependencies_before_fetching()
    -> Result<()> {
        let fixture = tool_fixture(None).await?;
        let compiler = Arc::new(CompilerOperations::default());
        fixture.tools.set_document_compiler(compiler.clone())?;
        let mut generation = scope();
        generation.pengolo = true;
        let lease = fixture.tools.capabilities.issue(generation)?;
        let job = |request| ToolRequest::DocumentJob { request };

        for cancel in [false, true] {
            let job_id = "a".repeat(64);
            let operation = if cancel {
                JobOperation::Cancel { job_id }
            } else {
                JobOperation::Status { job_id }
            };
            assert_eq!(
                fixture.tools.execute(lease.token(), job(operation)).await?,
                json!({"cancel": cancel})
            );
        }
        let save = || {
            job(JobOperation::Save {
                job_id: "a".repeat(64),
                name: "artifact.pdf".into(),
            })
        };
        assert!(fixture.tools.execute(lease.token(), save()).await.is_err());

        let conversation = fixture.tools.capabilities.issue(scope())?;
        assert!(
            fixture
                .tools
                .execute(conversation.token(), save())
                .await
                .is_err()
        );
        assert_eq!(
            compiler
                .calls
                .lock()
                .map_err(|error| {
                    anyhow::anyhow!("compiler test lock poisoned: {error}")
                })?
                .as_slice(),
            [
                CompilerCall::Job { cancel: false },
                CompilerCall::Job { cancel: true }
            ]
        );
        assert_tool_audit(
            &fixture.audit,
            &[
                AuditOutcome::Succeeded,
                AuditOutcome::Succeeded,
                AuditOutcome::Failed,
                AuditOutcome::Denied,
            ],
        )
    }

    fn assert_tool_audit(
        audit: &TestAuditStore,
        outcomes: &[AuditOutcome],
    ) -> Result<()> {
        let events = audit.events.lock().map_err(|error| {
            anyhow::anyhow!("audit test lock poisoned: {error}")
        })?;
        assert_eq!(events.len(), outcomes.len() * 2);
        for ([attempt, terminal], outcome) in
            events.as_chunks::<2>().0.iter().zip(outcomes)
        {
            assert_eq!(attempt.outcome, AuditOutcome::Attempted);
            assert_eq!(terminal.outcome, *outcome);
            assert_eq!(attempt.operation_id, terminal.operation_id);
            if *outcome == AuditOutcome::Denied {
                assert_eq!(
                    terminal.failure_kind.as_deref(),
                    Some("authorization_denied")
                );
            }
        }
        Ok(())
    }

    #[tokio::test]
    async fn execute_audits_mcp_delegation_and_rechecks_conversation_access()
    -> Result<()> {
        use crate::domain::mcp_workspace::{CAPABILITY, resource};

        let ToolFixture {
            tools,
            authorization,
            audit: recorded,
            conversations: _,
            _database,
        } = tool_fixture(None).await?;
        let lease = tools.capabilities.issue(scope())?;
        let delegate = || ToolRequest::McpDelegate {
            capability_id: CAPABILITY.into(),
            resource: resource(),
        };
        let grant = tools.execute(lease.token(), delegate()).await?;
        let token = grant
            .get("token")
            .and_then(Value::as_str)
            .context("Missing delegated token")?;
        let check_grant = || ToolRequest::McpAuthorize {
            capability_id: CAPABILITY.into(),
            resource: resource(),
        };
        let active = tools.execute(token, check_grant()).await?;
        assert_eq!(active.get("active"), Some(&json!(true)));
        assert_eq!(active.get("subject"), Some(&json!("user_a")));
        assert_eq!(active.get("tenant"), Some(&json!("tenant_a")));

        authorization
            .denied_permissions
            .lock()
            .map_err(|error| {
                anyhow::anyhow!("authorization test lock poisoned: {error}")
            })?
            .push(Permission::Edit);
        assert!(tools.execute(token, check_grant()).await.is_err());
        assert!(tools.execute(lease.token(), delegate()).await.is_err());

        let events = recorded.events.lock().map_err(|error| {
            anyhow::anyhow!("audit test lock poisoned: {error}")
        })?;
        let [allowed, success, refused, denial] = events.as_slice() else {
            bail!("Expected the initial and refused delegation audits");
        };
        assert_eq!(allowed.outcome, AuditOutcome::Attempted);
        assert_eq!(success.outcome, AuditOutcome::Succeeded);
        assert_eq!(allowed.operation_id, success.operation_id);
        assert_eq!(refused.outcome, AuditOutcome::Attempted);
        assert_eq!(denial.outcome, AuditOutcome::Denied);
        assert_eq!(
            denial.failure_kind.as_deref(),
            Some("authorization_denied")
        );
        assert_eq!(refused.operation_id, denial.operation_id);
        assert_ne!(allowed.operation_id, refused.operation_id);
        Ok(())
    }

    #[tokio::test]
    async fn audited_tools_distinguish_denials_from_dependency_failures()
    -> Result<()> {
        struct UnavailableDirectory;

        #[async_trait::async_trait]
        impl UserDirectory for UnavailableDirectory {
            async fn get_user_status(
                &self,
                _tenant: &str,
                _user: &str,
            ) -> Result<UserStatus> {
                bail!("directory unavailable")
            }
        }

        let scope = scope();
        for (active, decision, outcome, reason) in [
            (
                Some(false),
                AuthorizationDecision::Allow,
                AuditOutcome::Denied,
                "identity_denied",
            ),
            (
                None,
                AuthorizationDecision::Allow,
                AuditOutcome::Failed,
                "identity_dependency_failed",
            ),
            (
                Some(true),
                AuthorizationDecision::Deny,
                AuditOutcome::Denied,
                "authorization_denied",
            ),
            (
                Some(true),
                AuthorizationDecision::Fail,
                AuditOutcome::Failed,
                "authorization_dependency_failed",
            ),
        ] {
            let (audit, recorded) = audit();
            let called = Cell::new(false);
            let identity = match active {
                Some(active) => identity(active),
                None => Arc::new(IdentityService::new(Arc::new(
                    UnavailableDirectory,
                ))),
            };
            let error = execute_audited_tool(
                &identity,
                TestAuthorization::new(decision).as_ref(),
                &audit,
                &scope,
                MAX_TOOL_OUTPUT_BYTES,
                async |_| {
                    called.set(true);
                    Ok(Value::Null)
                },
            )
            .await;

            assert!(error.is_err());
            assert!(!called.get());
            let events = recorded.events.lock().map_err(|error| {
                anyhow::anyhow!("audit test lock poisoned: {error}")
            })?;
            let [attempt, terminal] = events.as_slice() else {
                bail!("Expected one attempt and one terminal event");
            };
            assert_eq!(attempt.outcome, AuditOutcome::Attempted);
            assert_eq!(terminal.outcome, outcome);
            assert_eq!(terminal.failure_kind.as_deref(), Some(reason));
            assert_eq!(attempt.operation_id, terminal.operation_id);
            assert_eq!(terminal.tenant_id, scope.tenant_id);
            assert_eq!(terminal.actor_id, scope.user_id);
            assert_eq!(terminal.resource_id, scope.conversation_id);
        }
        Ok(())
    }

    #[tokio::test]
    async fn audited_tools_check_the_output_budget_before_success()
    -> Result<()> {
        let scope = scope();
        let response = json!({"value": "é\n"});
        let wire_size = serde_json::to_vec(&response)?.len();
        for (limit, expected, reason) in [
            (wire_size, AuditOutcome::Succeeded, None),
            (
                wire_size - 1,
                AuditOutcome::Failed,
                Some("tool_output_limit"),
            ),
        ] {
            let (audit, recorded) = audit();
            let result = execute_audited_tool(
                &identity(true),
                TestAuthorization::new(AuthorizationDecision::Allow).as_ref(),
                &audit,
                &scope,
                limit,
                async |context| {
                    assert!((0..24).contains(&context.hour_utc));
                    Ok(response.clone())
                },
            )
            .await;

            if expected == AuditOutcome::Succeeded {
                assert_eq!(result?, response);
            } else {
                assert!(result.is_err());
            }
            let events = recorded.events.lock().map_err(|error| {
                anyhow::anyhow!("audit test lock poisoned: {error}")
            })?;
            let [attempt, terminal] = events.as_slice() else {
                bail!("Expected one attempt and one terminal event");
            };
            assert_eq!(attempt.outcome, AuditOutcome::Attempted);
            assert_eq!(terminal.outcome, expected);
            assert_eq!(terminal.failure_kind.as_deref(), reason);
            assert_eq!(attempt.operation_id, terminal.operation_id);
        }
        Ok(())
    }

    #[test]
    fn tool_output_budget_counts_utf8_and_json_escaping() -> Result<()> {
        let response = json!({"value": "é\n\""});
        let exact = serde_json::to_vec(&response)?.len();

        assert!(tool_output_fits(&response, exact)?);
        assert!(tool_output_fits(&response, exact + 1)?);
        assert!(!tool_output_fits(&response, exact - 1)?);
        assert!(!tool_output_fits(&response, 0)?);
        Ok(())
    }

    #[test]
    fn mcp_authorization_checks_expiry_at_release() -> Result<()> {
        let now = Instant::now();
        let grant = super::super::mcp_delegation::McpContext {
            tenant: "tenant".into(),
            user: "actor".into(),
            generation: "run".into(),
            temporary: false,
            capability: "fixture".into(),
            resource: "resource".into(),
            expires: now + Duration::from_secs(2),
            parent: "private".into(),
        };
        let response =
            mcp_authorization_response(&grant, ["workspace:use".into()], now)?;
        assert_eq!(response.get("expires_in"), Some(&json!(2)));
        assert_eq!(response.get("resource"), Some(&json!("resource")));
        assert!(response.get("parent").is_none());
        assert!(
            mcp_authorization_response(&grant, [], grant.expires).is_err()
        );
        assert!(
            mcp_authorization_response(
                &grant,
                [],
                grant.expires - Duration::from_millis(1),
            )
            .is_err()
        );
        Ok(())
    }

    #[test]
    fn chatbot_graph_excludes_unattributed_properties_for_every_actor() {
        use crate::application::ports::relations_store::{
            GolReference, GraphEdge, GraphNode, GraphNodeKind, GraphSubgraph,
        };

        let projection = super::graph_evidence(GraphSubgraph {
            nodes: vec![GraphNode {
                id: "entity_a".into(),
                kind: GraphNodeKind::Entity,
                ontology_ref: Some(GolReference {
                    tenant_id: "tenant_a".into(),
                    ontology_id: "operations.people".into(),
                    ontology_version: "1.0.0".into(),
                    source_revision: "a".repeat(32),
                    generation_id: "b".repeat(32),
                    symbol_key: "operations.people::Customer".into(),
                    symbol_kind: "entity".into(),
                }),
                properties: serde_json::json!({"private_neighbor": "entity_b"}),
            }],
            edges: vec![GraphEdge {
                from_id: "entity_a".into(),
                to_id: "evt_visible".into(),
                label: "OBSERVED".into(),
                properties: serde_json::json!({"private_source": "raw_a"}),
            }],
        });
        assert_eq!(
            projection,
            serde_json::json!({
                "nodes": [{"id": "entity_a", "kind": "Entity", "label": "Entity", "properties": {}}],
                "edges": [{"from_id": "entity_a", "to_id": "evt_visible", "label": "OBSERVED", "properties": {}}],
            })
        );
    }

    #[test]
    fn graph_sources_use_structural_roles_for_opaque_identifiers() -> Result<()>
    {
        use crate::application::ports::relations_store::{
            GraphNode, GraphNodeKind,
        };
        let mut node = GraphNode {
            id: "evt_entity".into(),
            kind: GraphNodeKind::Entity,
            ontology_ref: None,
            properties: json!({}),
        };
        let entity =
            super::graph_source(&node).context("Entity source missing")?;
        assert_eq!(entity.resource_type, "entity_state");
        assert_eq!(entity.resource_id, "evt_entity");
        node.id = "opaque-event".into();
        node.kind = GraphNodeKind::Event;
        let event =
            super::graph_source(&node).context("Event source missing")?;
        assert_eq!(event.resource_type, "event");
        assert_eq!(event.resource_id, "opaque-event");
        node.kind = GraphNodeKind::State;
        assert!(super::graph_source(&node).is_none());
        Ok(())
    }

    #[test]
    fn relation_context_root_must_have_replay_authority() -> Result<()> {
        let mut graph = GraphSubgraph {
            nodes: vec![
                GraphNode {
                    id: "state_a".into(),
                    kind: GraphNodeKind::State,
                    ontology_ref: None,
                    properties: json!({}),
                },
                GraphNode {
                    id: "event_a".into(),
                    kind: GraphNodeKind::Event,
                    ontology_ref: None,
                    properties: json!({}),
                },
            ],
            edges: Vec::new(),
        };
        assert!(
            retain_replayable_graph(&mut graph.clone(), Some("state_a"))
                .is_err()
        );
        assert!(
            retain_replayable_graph(&mut graph.clone(), Some("absent"))
                .is_err()
        );
        let sources = retain_replayable_graph(&mut graph, Some("event_a"))?;
        assert_eq!(
            sources,
            [source("event", "event_a", Some("event_a"), None, None)]
        );
        Ok(())
    }

    fn scope() -> Scope {
        Scope {
            tenant_id: "tenant_a".to_owned(),
            user_id: "user_a".to_owned(),
            conversation_id: "conversation_a".to_owned(),
            generation_id: "generation_a".to_owned(),
            context: QueryContext::default(),
            expires: Instant::now() + Duration::from_secs(60),
            pengolo: false,
            temporary: false,
            workspace: None,
        }
    }

    #[test]
    fn workspace_compiler_jobs_reuse_scoped_authority_without_consuming_chat_capacity()
    -> Result<()> {
        let registry = Arc::new(Capabilities::default());
        let make = || {
            let mut value = scope();
            value.workspace = Some(WorkspaceScope { project_id: None });
            value
        };
        let token = registry.issue(make())?.retain_until_expiry();
        for _ in 0..512 {
            assert_eq!(registry.issue(make())?.retain_until_expiry(), token);
        }
        let mut other = make();
        other.user_id = "foreign_user".into();
        assert_ne!(registry.issue(other)?.retain_until_expiry(), token);
        let mut other = make();
        other.context.role = Some("changed_role".into());
        assert_ne!(registry.issue(other)?.retain_until_expiry(), token);
        let mut other = make();
        other.conversation_id = "another_conversation".into();
        assert_ne!(registry.issue(other)?.retain_until_expiry(), token);
        let mut other = make();
        other.temporary = true;
        assert_ne!(registry.issue(other)?.retain_until_expiry(), token);
        let mut other = make();
        other.pengolo = true;
        assert_ne!(registry.issue(other)?.retain_until_expiry(), token);
        Ok(())
    }

    #[test]
    fn capability_is_unforgeable_and_is_revoked_when_lease_drops() -> Result<()>
    {
        let registry = Arc::new(Capabilities::default());
        let lease = registry.issue(scope())?;
        let token = lease.token().to_owned();
        ensure!(registry.resolve("forged").is_err());
        let resolved = registry.resolve(&token)?;
        ensure!(resolved.tenant_id == "tenant_a");
        ensure!(resolved.user_id == "user_a");
        drop(lease);
        ensure!(registry.resolve(&token).is_err());
        Ok(())
    }

    #[test]
    fn expired_capability_is_denied() -> Result<()> {
        let registry = Arc::new(Capabilities::default());
        let mut expired = scope();
        expired.expires = Instant::now() - Duration::from_secs(1);
        ensure!(registry.issue(expired).is_err());
        ensure!(
            registry
                .scopes
                .lock()
                .map_err(|_| anyhow::anyhow!("Fixture lock poisoned"))?
                .is_empty()
        );
        Ok(())
    }

    #[test]
    fn search_accepts_a_bounded_entity_selector() -> Result<()> {
        let request = serde_json::from_value::<ToolRequest>(
            json!({"operation":"search", "question":"evidence", "entity_id":"entity_a", "limit":1}),
        )?;
        assert!(matches!(
            request,
            ToolRequest::Search {
                entity_id: Some(_),
                ..
            }
        ));
        Ok(())
    }

    #[test]
    fn tools_reject_identity_and_arbitrary_query_arguments() {
        for value in [
            serde_json::json!({"operation": "search", "question": "q", "tenant_id": "other"}),
            serde_json::json!({"operation": "graph", "entity_id": "e", "cypher": "MATCH (n) RETURN n"}),
            serde_json::json!({"operation": "sql", "query": "SELECT * FROM secrets"}),
        ] {
            assert!(serde_json::from_value::<ToolRequest>(value).is_err());
        }
    }
}

#[cfg(test)]
mod library_retirement_tests {
    #[test]
    fn agent_requests_cannot_enumerate_the_library() {
        assert!(
            serde_json::from_value::<super::ToolRequest>(
                serde_json::json!({"operation":"library","query":""})
            )
            .is_err()
        );
        assert!(serde_json::from_value::<super::ToolRequest>(serde_json::json!({"operation":"document_search","query":"cat"})).is_ok());
    }
}
