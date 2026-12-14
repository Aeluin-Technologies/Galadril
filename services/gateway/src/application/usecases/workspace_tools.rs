//! MCP reuses live workspace IAM and compiler publication without a model
//! execution.

use galadril_document_compiler::delegation::{AuthorizationRequest, Grant};
use galadril_document_compiler::domain::validate_id;
use galadril_document_compiler::tools::JobOperation;

use super::*;
use crate::application::usecases::pengolo::{CompiledArtifact, Principal};
use crate::domain::mcp_workspace::{
    WorkspaceRequest, execution_id, required_scope,
};

pub struct WorkspaceScope {
    pub(super) document: Option<Arc<plugin_documents::Permit>>,
    pub project_id: Option<String>,
}

pub struct WorkspaceIdentity {
    pub tenant: String,
    pub user: String,
    pub client: String,
    pub scopes: Vec<String>,
    pub context: QueryContext,
    pub lifetime: Duration,
}

fn reference_selection(
    input: &Value,
) -> Result<crate::domain::pengolo::PluginSelection> {
    let invalid = || anyhow::anyhow!("Invalid plugin reference request");
    let request = input.as_object().ok_or_else(invalid)?;
    ensure!(
        request.len() == 2 &&
            request.get("operation").and_then(Value::as_str) ==
                Some("plugin_references"),
        "Invalid plugin reference envelope"
    );
    let fields = request
        .get("selection")
        .and_then(Value::as_object)
        .filter(|fields| fields.len() == 5)
        .ok_or_else(invalid)?;
    let field = |key: &str, limit: usize| {
        fields
            .get(key)
            .and_then(Value::as_str)
            .filter(|value| (1..=limit).contains(&value.len()))
            .map(str::to_owned)
            .ok_or_else(invalid)
    };
    let selection = crate::domain::pengolo::PluginSelection {
        capability_id: field("capability_id", 128)?,
        version: field("version", 64)?,
        revision: field("revision", 36)?,
        workspace_id: field("workspace_id", 44)?,
        instance_id: field("instance_id", 36)?,
        facts: None,
    };
    selection.validate()?;
    Ok(selection)
}

impl ChatTools {
    pub(super) async fn authorize_conversation_mcp(
        &self,
        grant: &super::super::mcp_delegation::McpContext,
    ) -> Result<bool> {
        let Ok(scope) = self.capabilities.resolve(&grant.parent) else {
            return Ok(false);
        };
        ensure!(
            scope.workspace.is_none() &&
                !scope.pengolo &&
                grant.capability ==
                    crate::domain::mcp_workspace::CAPABILITY &&
                grant.resource == crate::domain::mcp_workspace::resource() &&
                scope.tenant_id == grant.tenant &&
                scope.user_id == grant.user &&
                scope.generation_id == grant.generation,
            "MCP parent scope changed"
        );
        self.identity
            .verify_user(&scope.tenant_id, &scope.user_id)
            .await?;
        ensure!(
            self.auth
                .is_authorized(
                    &scope.user_id,
                    &scope.tenant_id,
                    Permission::Edit,
                    "conversation",
                    &scope.conversation_id,
                    Some(&scope.context)
                )
                .await?,
            "MCP conversation unavailable"
        );
        Ok(true)
    }

    /// Loads the persisted authority snapshot before live checks on a grant.
    pub(super) async fn load_mcp_generation(
        service: &super::super::pengolo::PengoloService,
        grant: &super::super::mcp_delegation::McpContext,
    ) -> Result<(crate::domain::pengolo::Record, QueryContext)> {
        let generation = service
            .store
            .get(
                &grant.tenant,
                crate::application::ports::pengolo_store::Collection::Generation,
                &grant.generation,
                grant.temporary,
            )
            .await?
            .context("MCP generation unavailable")?;
        let mut context = QueryContext::deserialize(
            generation
                .data
                .get("authorization")
                .context("Missing MCP authority")?,
        )?;
        context.hour_utc = i64::from(chrono::Utc::now().hour());

        Ok((generation, context))
    }

    /// The MCP receives only an attenuated grant; parent authority stays
    /// inside Gateway.
    pub async fn invoke_workspace_grant(
        &self,
        token: &str,
        input: WorkspaceRequest,
    ) -> Result<Value> {
        ensure!(
            input.project_id.is_none(),
            "Generation project cannot be overridden"
        );
        let grant = self.mcp.resolve(
            token,
            crate::domain::mcp_workspace::CAPABILITY,
            &crate::domain::mcp_workspace::resource(),
        )?;
        let operation = input
            .request
            .get("operation")
            .and_then(Value::as_str)
            .context("Missing operation")?;
        if self.authorize_conversation_mcp(&grant).await? {
            ensure!(
                crate::domain::mcp_workspace::generation_operation_allowed(
                    operation, false, false
                ),
                "MCP tool outside conversation scope"
            );
        } else {
            let service = self.pengolo_service()?;
            let (generation, context) =
                Self::load_mcp_generation(&service, &grant).await?;
            let actor = Principal {
                tenant: &grant.tenant,
                user: &grant.user,
                context: &context,
            };
            service
                .authorize_mcp(
                    &actor,
                    &generation,
                    grant.temporary,
                    crate::domain::mcp_workspace::CAPABILITY,
                    &grant.resource,
                )
                .await?;
            service
                .authorize_workspace_operation(
                    &actor,
                    &generation,
                    grant.temporary,
                    operation,
                )
                .await?;
        }

        let request = serde_json::from_value(input.request)?;
        grant.remaining_at(Instant::now())?;
        self.execute(&grant.parent, request).await
    }

    /// OAuth grants attenuate IAM and cannot supply tenant, actor or approval
    /// claims.
    #[tracing::instrument(skip_all)]
    pub async fn execute_workspace(
        &self,
        identity: WorkspaceIdentity,
        input: WorkspaceRequest,
    ) -> Result<Value> {
        let required = required_scope(&input.request)?;
        ensure!(
            identity.scopes.iter().any(|scope| scope == "workspace:use") &&
                identity.scopes.iter().any(|scope| scope == required),
            "MCP scope denied"
        );
        self.identity
            .verify_user(&identity.tenant, &identity.user)
            .await?;
        let actor = Principal {
            tenant: &identity.tenant,
            user: &identity.user,
            context: &identity.context,
        };
        ensure!(
            self.auth
                .is_authorized(
                    actor.user,
                    actor.tenant,
                    Permission::View,
                    "tenant",
                    actor.tenant,
                    Some(actor.context)
                )
                .await?,
            "MCP tenant denied"
        );
        if let Some(project) = input.project_id.as_deref() {
            self.pengolo_service()?.project(&actor, project).await?;
        }
        let audit = self
            .audit
            .begin(
                actor.tenant,
                actor.user,
                AuditTarget::new(
                    AuditAction::ScribeDatabaseQuery,
                    "mcp_client",
                    &identity.client,
                ),
                actor.context,
            )
            .await?;
        let result = self.workspace_operation(&identity, input).await;
        match result {
            Ok(value) => {
                if !super::tool_output_fits(
                    &value,
                    super::MAX_TOOL_OUTPUT_BYTES,
                )? {
                    audit.failed("tool_output_limit").await?;
                    bail!("MCP output exceeds limit");
                }
                audit.succeeded().await?;
                Ok(value)
            },
            Err(error) => {
                audit.failed("mcp_tool_failed").await?;
                Err(error)
            },
        }
    }

    async fn workspace_operation(
        &self,
        identity: &WorkspaceIdentity,
        input: WorkspaceRequest,
    ) -> Result<Value> {
        let actor = Principal {
            tenant: &identity.tenant,
            user: &identity.user,
            context: &identity.context,
        };
        if input.request.get("operation").and_then(Value::as_str) ==
            Some("plugin_references")
        {
            ensure!(input.project_id.is_none(), "Project override denied");
            let selection = reference_selection(&input.request)?;
            return self
                .pengolo_service()?
                .plugin_references(&actor, &selection)
                .await;
        }
        if input.request.get("operation").and_then(Value::as_str) ==
            Some("request_document_signature")
        {
            let id = input
                .request
                .get("file_id")
                .and_then(Value::as_str)
                .context("Invalid document identifier")?;
            validate_id(id, 32)?;
            let file = self
                .pengolo_service()?
                .download(&actor, json!({"id": id}))
                .await?;
            ensure!(
                file.get("mime").and_then(Value::as_str) ==
                    Some("application/pdf"),
                "Only PDFs can be signed"
            );
            let origin = workspace_public_origin()?;
            return Ok(json!({
                "status": "signature_required",
                "review_url": format!("{}/mcp/sign/{id}", origin.trim_end_matches('/')),
                "message": "Open this PDF in Galadril to review and sign it. Signing requires your own credential."
            }));
        }
        let request: ToolRequest = serde_json::from_value(input.request)?;
        match request {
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
                        .is_none_or(|id| !id.is_empty() && id.len() <= 256),
                    "Invalid entity selector"
                );
                let query = StructuredSearchQuery {
                    text: if entity_id.is_some() {
                        None
                    } else {
                        Some(&question)
                    },
                    entity_id: entity_id.as_deref(),
                    ..StructuredSearchQuery::default()
                };
                let hits = self
                    .search
                    .structured_search(
                        actor.tenant,
                        actor.user,
                        actor.context,
                        query,
                        limit,
                    )
                    .await?;
                Ok(
                    json!({"evidence": hits.into_iter().map(evidence).collect::<Vec<_>>()}),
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
                        actor.tenant,
                        actor.user,
                        actor.context,
                        &entity_id,
                        depth,
                        50,
                    )
                    .await?;
                Ok(graph_evidence(graph))
            },
            ToolRequest::Causal { entity_id } => {
                ensure!(
                    !entity_id.is_empty() && entity_id.len() <= 256,
                    "Invalid causal target"
                );
                let analysis = self
                    .causal
                    .latest(
                        actor.tenant,
                        actor.user,
                        actor.context,
                        &entity_id,
                    )
                    .await?;
                Ok(
                    json!({"analyses": analysis.into_iter().collect::<Vec<_>>()}),
                )
            },
            ToolRequest::Evidence {
                filter,
                query,
                after,
            } => {
                let request =
                    crate::application::usecases::evidence::EvidenceRequest {
                        filter,
                        query: query.as_deref(),
                        limit: 3,
                        after: after.as_deref(),
                    };
                Ok(serde_json::to_value(
                    self.search
                        .evidence(
                            actor.tenant,
                            actor.user,
                            actor.context,
                            request,
                        )
                        .await?,
                )?)
            },
            request => {
                self.workspace_document(identity, input.project_id, request)
                    .await
            },
        }
    }

    async fn workspace_document(
        &self,
        identity: &WorkspaceIdentity,
        project_id: Option<String>,
        request: ToolRequest,
    ) -> Result<Value> {
        let actor = Principal {
            tenant: &identity.tenant,
            user: &identity.user,
            context: &identity.context,
        };
        let id = execution_id(
            actor.tenant,
            actor.user,
            &identity.client,
            project_id.as_deref(),
        );
        let service = self.pengolo_service()?;
        let scope = service
            .compiler_workspace(&actor, project_id.as_deref(), &id)
            .await?;
        let compiler = self
            .compiler
            .get()
            .context("Document compiler unavailable")?;
        let token = self
            .capabilities
            .issue(Scope {
                tenant_id: identity.tenant.clone(),
                user_id: identity.user.clone(),
                conversation_id: id.clone(),
                generation_id: id,
                context: identity.context.clone(),
                expires: Instant::now() +
                    identity.lifetime.min(Duration::from_secs(900)),
                pengolo: false,
                temporary: false,
                workspace: Some(WorkspaceScope {
                    project_id,
                    document: None,
                }),
            })?
            .retain_until_expiry();
        match request {
            ToolRequest::DocumentTemplates { request } => {
                service
                    .compiler_templates_execution(
                        &scope,
                        &token,
                        compiler.as_ref(),
                        request,
                    )
                    .await
            },
            ToolRequest::CompileDocument { request } => {
                compiler.compile(&token, request).await
            },
            ToolRequest::DocumentJob { request } => match request {
                JobOperation::Status { job_id } => {
                    compiler.job(&token, &job_id, false).await
                },
                JobOperation::Cancel { job_id } => {
                    compiler.job(&token, &job_id, true).await
                },
                JobOperation::Save { job_id, name } => {
                    let bytes = compiler.pdf(&token, &job_id).await?;
                    service
                        .publish_compiler_artifact(
                            &scope,
                            CompiledArtifact {
                                id: &job_id,
                                name: &name,
                                mime: "application/pdf",
                                bytes,
                            },
                        )
                        .await
                },
                JobOperation::SaveBatch { job_ids, name } => {
                    service
                        .save_compiled_batch_execution(
                            &scope,
                            &token,
                            compiler.as_ref(),
                            &job_ids,
                            &name,
                        )
                        .await
                },
            },
            _ => bail!("MCP operation unavailable"),
        }
    }

    /// Compiler callbacks recheck the live principal and project before
    /// releasing any vault bindings.
    pub async fn authorize_workspace_compiler(
        &self,
        token: &str,
        request: &AuthorizationRequest,
    ) -> Result<Option<Grant>> {
        let Ok(scope) = self.capabilities.resolve(token) else {
            return Ok(None);
        };
        let Some(workspace) = &scope.workspace else {
            return Ok(None);
        };
        self.identity
            .verify_user(&scope.tenant_id, &scope.user_id)
            .await?;
        let actor = Principal {
            tenant: &scope.tenant_id,
            user: &scope.user_id,
            context: &scope.context,
        };
        let service = self.pengolo_service()?;
        let execution = service
            .compiler_workspace(
                &actor,
                workspace.project_id.as_deref(),
                &scope.generation_id,
            )
            .await?;
        if let Some(permit) = &workspace.document {
            let admitted = permit.admit(request)?;
            let mut grant = service
                .authorize_compiler_execution(&execution, &admitted)
                .await?;
            let fields = permit.check(&actor, &service, request).await?;
            self.capabilities.resolve(token)?;
            fields.attach(&mut grant);
            return Ok(Some(grant));
        }
        Ok(Some(
            service
                .authorize_compiler_execution(&execution, request)
                .await?,
        ))
    }
}

fn workspace_public_origin() -> Result<String> {
    let origin = std::env::var("MCP_DOWNLOAD_ORIGIN")
        .context("MCP public origin unavailable")?;
    let url = reqwest::Url::parse(&origin)?;
    ensure!(
        url.scheme() == "https" &&
            url.host_str().is_some() &&
            url.username().is_empty() &&
            url.password().is_none() &&
            url.query().is_none() &&
            url.fragment().is_none() &&
            matches!(url.path(), "" | "/"),
        "Invalid MCP public origin"
    );
    Ok(origin)
}

#[cfg(test)]
mod reference_tests {
    use super::*;

    #[test]
    fn only_the_complete_scoped_selection_is_accepted() -> Result<()> {
        let id = uuid::Uuid::new_v4().to_string();
        let selection = json!({"capability_id":"test.records","version":"1.0.0",
            "revision":id,"workspace_id":id,"instance_id":id});
        let mut input =
            json!({"operation":"plugin_references","selection":selection});
        assert!(reference_selection(&input).is_ok());
        let mut scoped = selection;
        let fields = scoped.as_object_mut().context("Missing selector")?;
        fields.insert("workspace_id".into(), json!(format!("project:{id}")));
        let request = |selection: &Value| json!({"operation":"plugin_references","selection":selection});
        assert!(reference_selection(&request(&scoped)).is_ok());
        scoped
            .as_object_mut()
            .context("Missing selector")?
            .insert("include_facts".into(), json!(true));
        assert!(reference_selection(&request(&scoped)).is_err());
        for key in
            ["revision", "instance_id", "workspace_id", "tenant", "owner"]
        {
            let mut invalid = input.clone();
            invalid
                .get_mut("selection")
                .and_then(Value::as_object_mut)
                .context("Missing selection in test request")?
                .insert(key.to_owned(), json!("invalid"));
            assert!(reference_selection(&invalid).is_err());
        }
        input
            .as_object_mut()
            .context("Expected a test request object")?
            .insert("project_id".to_owned(), json!(id));
        assert!(reference_selection(&input).is_err());
        Ok(())
    }
}
