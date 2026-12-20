//! Gateway retains identity, scope, IAM, and Pengolo publication authority.
use galadril_document_compiler::delegation::{
    Action, AuthorizationRequest, Grant, TemplatePolicy,
};
use galadril_document_compiler::domain::{MAX_PDF_BYTES, Scope, validate_id};
use galadril_document_compiler::tools::{
    PluginTemplate, TemplateOperation, plugin_template_id,
};
use sha2::Digest as _;

use super::*;
use crate::application::ports::access_store::AccessTuple;
use crate::application::ports::document_compiler::DocumentCompiler;

pub struct CompiledArtifact<'a> {
    pub id: &'a str,
    pub name: &'a str,
    pub mime: &'a str,
    pub bytes: Vec<u8>,
}

/// Compiler authority is shared by chat generations and authenticated MCP
/// sessions.
pub struct CompilerExecution {
    grant: Grant,
    context: QueryContext,
    project_id: Option<String>,
    execution_context: Option<String>,
    is_chat_generation: bool,
    temporary: bool,
}

impl CompilerExecution {
    fn actor(&self) -> Principal<'_> {
        Principal {
            tenant: &self.grant.tenant,
            user: &self.grant.actor,
            context: &self.context,
        }
    }
}

/// Validate request shape before joining the bounded archive queue.
async fn admit_archive_jobs<'a>(
    limit: &'a tokio::sync::Semaphore,
    jobs: &[String],
) -> Result<tokio::sync::SemaphorePermit<'a>> {
    ensure!(
        (2..=8).contains(&jobs.len()),
        "Batch archives require two to eight documents"
    );
    let unique: std::collections::BTreeSet<&str> =
        jobs.iter().map(String::as_str).collect();
    ensure!(unique.len() == jobs.len(), "Duplicate compilation job");
    for job in jobs {
        validate_id(job, 64)?;
    }
    Ok(limit.acquire().await?)
}

fn compiled_artifact_response(file: Record, session: Option<&str>) -> Value {
    let download = download_projection(&file, session);
    json!({"file":file_projection(file),"download":download})
}

impl PengoloService {
    /// Resolves the persisted delegation before accepting any compiler claims.
    pub async fn authorize_compiler(
        &self,
        capability: &str,
        request: &AuthorizationRequest,
    ) -> Result<Grant> {
        let scope = self.compiler_context(capability).await?;
        self.authorize_compiler_execution(&scope, request).await
    }

    /// Keep identity, current request facts and generation from the same
    /// authoritative delegation read.
    async fn compiler_context(
        &self,
        capability: &str,
    ) -> Result<CompilerExecution> {
        ensure!(capability.len() == 64, "Invalid compiler delegation");
        let (tenant, generation, temporary) =
            self.store.resolve_capability(capability).await?;
        let mut context = QueryContext::deserialize(
            generation
                .data
                .get("authorization")
                .context("Missing authorization context")?,
        )?;
        context.hour_utc = chrono::Timelike::hour(&chrono::Utc::now()).into();
        let actor = Principal {
            tenant: &tenant,
            user: &generation.owner_id,
            context: &context,
        };
        let chat = self
            .authorize_generation(&actor, &generation, temporary)
            .await?;
        let project = if let Some(id) = &generation.project_id {
            Some(self.project(&actor, id).await?)
        } else {
            None
        };
        let execution = project
            .as_ref()
            .map(execution_context)
            .transpose()?
            .flatten();
        let project = project
            .filter(|project| {
                project.data.get("contextMode").and_then(Value::as_str) !=
                    Some("personal")
            })
            .map(|project| project.id);
        let grant = Grant {
            tenant,
            actor: generation.owner_id.clone(),
            generation: generation.id.clone(),
            project,
            temporary_session: temporary.then_some(chat.id),
            bindings: Default::default(),
        };
        Ok(CompilerExecution {
            grant,
            context,
            project_id: generation.project_id.clone(),
            execution_context: execution,
            is_chat_generation: true,
            temporary,
        })
    }

    /// External clients reuse project IAM and vault binding without
    /// manufacturing a chat.
    pub async fn compiler_workspace(
        &self,
        actor: &Principal<'_>,
        project_id: Option<&str>,
        execution_id: &str,
    ) -> Result<CompilerExecution> {
        self.verify(actor).await?;
        let project = match project_id {
            Some(id) => Some(self.project(actor, id).await?),
            None => None,
        };
        let execution = project
            .as_ref()
            .map(execution_context)
            .transpose()?
            .flatten();
        let library = project
            .filter(|item| {
                item.data.get("contextMode").and_then(Value::as_str) !=
                    Some("personal")
            })
            .map(|item| item.id);
        Ok(CompilerExecution {
            grant: Grant {
                tenant: actor.tenant.into(),
                actor: actor.user.into(),
                generation: execution_id.into(),
                project: library,
                temporary_session: None,
                bindings: Default::default(),
            },
            context: actor.context.clone(),
            project_id: project_id.map(str::to_owned),
            execution_context: execution,
            is_chat_generation: false,
            temporary: false,
        })
    }

    #[tracing::instrument(skip_all)]
    pub async fn authorize_compiler_execution(
        &self,
        scope: &CompilerExecution,
        request: &AuthorizationRequest,
    ) -> Result<Grant> {
        let actor = scope.actor();
        if let Some(project) = scope.project_id.as_deref() {
            self.project(&actor, project).await?;
        } else {
            self.verify(&actor).await?;
        }

        let mut grant = scope.grant.clone();
        let Some(policy) = &request.template else {
            ensure!(
                matches!(request.action, Action::Resolve | Action::PublishPdf),
                "Template policy required"
            );
            return Ok(grant);
        };
        validate_id(&policy.id, 32)?;
        if request.action == Action::Create {
            self.authorize_template_creation(&actor, scope.temporary, policy)
                .await?;
            self.access
                .set_many(
                    actor.tenant,
                    &template_relationships(&actor, policy),
                    true,
                )
                .await?;
        } else {
            self.authorize_existing_template(
                &actor,
                scope,
                request.action,
                policy,
            )
            .await?;
        }

        if request.action == Action::Bind {
            ensure!(
                !policy.owner.is_empty() &&
                    policy.scope == Scope::Plugin &&
                    !scope.temporary,
                "Bindings require a published plugin template"
            );
            let project_id = grant
                .project
                .as_deref()
                .context("Document bindings require a project")?;
            grant.bindings =
                self.bind_document(&actor, project_id, &policy.id).await?;
        }
        tracing::info!(event.name = "document_compiler.delegation.authorized");
        Ok(grant)
    }

    /// Checks who can create each template scope before writing its
    /// relationships.
    async fn authorize_template_creation(
        &self,
        actor: &Principal<'_>,
        temporary_session: bool,
        policy: &TemplatePolicy,
    ) -> Result<()> {
        ensure!(
            !temporary_session &&
                (policy.owner == actor.user ||
                    policy.scope == Scope::Plugin),
            "Template creation unavailable"
        );
        match policy.scope {
            Scope::Personal => ensure!(
                policy.project.is_none() && policy.plugin.is_none(),
                "Invalid personal template"
            ),
            Scope::Project => {
                let project = self
                    .project(
                        actor,
                        policy
                            .project
                            .as_deref()
                            .context("Project required")?,
                    )
                    .await?;
                ensure!(
                    project.owner_id == actor.user,
                    "Project template editing requires ownership"
                );
            },
            Scope::Tenant => {
                ensure!(
                    self.auth
                        .is_authorized(
                            actor.user,
                            actor.tenant,
                            Permission::Manage,
                            "tenant",
                            actor.tenant,
                            Some(actor.context)
                        )
                        .await?,
                    "Tenant template administration denied"
                );
            },
            Scope::Plugin => {
                let plugin =
                    policy.plugin.as_deref().context("Plugin required")?;
                ensure!(
                    self.auth
                        .is_authorized(
                            actor.user,
                            actor.tenant,
                            Permission::Use,
                            "document_plugin",
                            plugin,
                            Some(actor.context)
                        )
                        .await?,
                    "Plugin is not enabled for this tenant"
                );
                let catalog = self.agent.document_templates().await?;
                ensure!(
                    catalog.iter().any(|entry| entry.plugin_id == plugin &&
                        plugin_template_id(
                            actor.tenant,
                            plugin,
                            &entry.key
                        ) == policy.id),
                    "Plugin template is not installed"
                );
            },
        }
        Ok(())
    }

    /// Checks both the template relationship and its current source scope.
    async fn authorize_existing_template(
        &self,
        actor: &Principal<'_>,
        scope: &CompilerExecution,
        action: Action,
        policy: &TemplatePolicy,
    ) -> Result<()> {
        let permission = match action {
            Action::View => Permission::View,
            Action::Use | Action::Bind => Permission::Use,
            Action::Edit => Permission::Edit,
            Action::Publish => Permission::Publish,
            Action::Delete => Permission::Delete,
            _ => anyhow::bail!("Unsupported template action"),
        };
        ensure!(
            self.auth
                .is_authorized(
                    actor.user,
                    actor.tenant,
                    permission,
                    "document_template",
                    &policy.id,
                    Some(actor.context)
                )
                .await?,
            "Template permission denied"
        );
        if !policy.owner.is_empty() {
            validate_scope(&scope.grant, policy)?;
            if let Some(project) = &policy.project {
                self.project(actor, project).await?;
            }
            if let Some(plugin) = policy.plugin.as_deref() {
                self.authorize_published_template(
                    actor,
                    plugin,
                    &policy.id,
                    scope.execution_context.as_deref(),
                )
                .await?;
            }
        }
        Ok(())
    }

    /// Resolves plugin identity in the installed catalog and checks the
    /// execution context declared by that catalog.
    async fn authorize_published_template(
        &self,
        actor: &Principal<'_>,
        plugin: &str,
        template_id: &str,
        execution: Option<&str>,
    ) -> Result<()> {
        ensure!(
            self.auth
                .is_authorized(
                    actor.user,
                    actor.tenant,
                    Permission::Use,
                    "document_plugin",
                    plugin,
                    Some(actor.context)
                )
                .await?,
            "Plugin no longer enabled"
        );
        let catalog = self.agent.document_templates().await?;
        let published = catalog
            .iter()
            .find(|entry| {
                entry.plugin_id == plugin &&
                    plugin_template_id(actor.tenant, plugin, &entry.key) ==
                        template_id
            })
            .context("Plugin template no longer installed")?;
        if let Some(expected) = &published.execution_context {
            let actual =
                execution.context("Template requires a project context")?;
            if actual != expected {
                let catalog = self.agent.capabilities().await?;
                ensure!(
                    &catalog.resolve_execution_context(actual)?.id == expected,
                    "Template is unavailable in this execution context"
                );
            }
        }
        Ok(())
    }

    /// Recover the installed bytes for a single template. Never trust a
    /// previous publication of the same stable ID after a package update.
    ///
    /// # Errors
    /// Rejects a missing, invalid or foreign plugin revision.
    pub(crate) async fn installed_document(
        &self,
        tenant: &str,
        plugin: &str,
        template_id: &str,
    ) -> Result<galadril_document_compiler::domain::Template> {
        self.agent
            .document_templates()
            .await?
            .into_iter()
            .find(|item| {
                item.plugin_id == plugin &&
                    plugin_template_id(tenant, plugin, &item.key) ==
                        template_id
            })
            .context("Missing installed document")?
            .installed(tenant)
    }

    /// Publishes a compiler result for the chat generation named by the
    /// verified delegation.
    pub async fn save_compiled_artifact(
        &self,
        actor: &Principal<'_>,
        generation: &Record,
        capability: &str,
        artifact: CompiledArtifact<'_>,
    ) -> Result<Value> {
        let grant = self
            .authorize_compiler(
                capability,
                &AuthorizationRequest {
                    action: Action::PublishPdf,
                    template: None,
                },
            )
            .await?;
        ensure!(
            grant.tenant == actor.tenant &&
                grant.actor == actor.user &&
                grant.generation == generation.id,
            "Compiler delegation scope changed"
        );
        self.save_generated_artifact(actor, generation, artifact)
            .await
    }

    pub(super) async fn save_generated_artifact(
        &self,
        actor: &Principal<'_>,
        generation: &Record,
        artifact: CompiledArtifact<'_>,
    ) -> Result<Value> {
        let CompiledArtifact {
            id: job,
            name,
            mime,
            bytes: pdf,
        } = artifact;
        validate_id(job, 64)?;
        ensure!(pdf.len() <= MAX_PDF_BYTES, "Artifact exceeds limit");
        crate::domain::pengolo::validate_file_prefix(mime, &pdf)?;
        validate_upload(name, mime, i64::try_from(pdf.len())?)?;
        let temporary = generation
            .data
            .get("input")
            .and_then(|input| input.get("temporary"))
            .and_then(Value::as_bool)
            .unwrap_or(false);
        let chat = self
            .authorize_generation(actor, generation, temporary)
            .await?;
        let mut project_id = generation.project_id.clone();
        let mut execution = None;
        if let Some(id) = &project_id {
            let project = self.project(actor, id).await?;
            execution = execution_context(&project)?;
            let private = execution.is_some();
            if private ||
                project.data.get("contextMode").and_then(Value::as_str) ==
                    Some("personal")
            {
                project_id = None;
            }
        }
        let session = temporary.then_some(chat.id);
        let scope = CompilerExecution {
            grant: Grant {
                tenant: actor.tenant.into(),
                actor: actor.user.into(),
                generation: generation.id.clone(),
                project: project_id,
                temporary_session: session,
                bindings: Default::default(),
            },
            context: actor.context.clone(),
            project_id: generation.project_id.clone(),
            execution_context: execution,
            is_chat_generation: true,
            temporary,
        };
        self.publish_compiler_artifact(
            &scope,
            CompiledArtifact {
                id: job,
                name,
                mime,
                bytes: pdf,
            },
        )
        .await
    }

    /// Checks current project and generation authority independently of the
    /// output library. A private project's output may live in the owner's
    /// personal library.
    async fn authorize_compiler_origin(
        &self,
        actor: &Principal<'_>,
        scope: &CompilerExecution,
    ) -> Result<()> {
        if scope.is_chat_generation {
            let generation = self
                .store
                .get(
                    actor.tenant,
                    Collection::Generation,
                    &scope.grant.generation,
                    scope.temporary,
                )
                .await?
                .context("Generation unavailable")?;
            ensure!(
                generation.owner_id == actor.user &&
                    generation.project_id == scope.project_id &&
                    matches!(
                        generation.data.get("status").and_then(Value::as_str),
                        Some("pending" | "running")
                    ),
                "Compiler generation is no longer active in this scope"
            );
            self.authorize_generation(actor, &generation, scope.temporary)
                .await?;
        } else if let Some(project) = scope.project_id.as_deref() {
            self.project(actor, project).await?;
        } else {
            self.verify(actor).await?;
        }
        Ok(())
    }

    /// Publication shares checksums, retention and live IAM across MCP and
    /// chat callers. Origin authority is required for ready-file replay and
    /// rechecked after staging, before promotion.
    pub async fn publish_compiler_artifact(
        &self,
        scope: &CompilerExecution,
        artifact: CompiledArtifact<'_>,
    ) -> Result<Value> {
        use sha2::{Digest, Sha256};
        let actor = &scope.actor();
        self.authorize_compiler_origin(actor, scope).await?;
        let CompiledArtifact {
            id: job,
            name,
            mime,
            bytes: pdf,
        } = artifact;
        validate_id(job, 64)?;
        ensure!(pdf.len() <= MAX_PDF_BYTES, "Artifact exceeds limit");
        crate::domain::pengolo::validate_file_prefix(mime, &pdf)?;
        let extension =
            validate_upload(name, mime, i64::try_from(pdf.len())?)?;
        let temporary = scope.temporary;
        let session = scope.grant.temporary_session.as_deref();
        let private = scope.execution_context.is_some();
        let project_id = if private {
            None
        } else {
            scope.grant.project.clone()
        };
        let digest = format!(
            "{:x}",
            Sha256::digest(
                format!(
                    "document-compiler/{}/{}/{job}",
                    actor.tenant, actor.user
                )
                .as_bytes()
            )
        );
        let id = digest
            .get(..32)
            .context("Invalid generated file ID")?
            .to_owned();
        let checksum = base64::engine::general_purpose::STANDARD
            .encode(Sha256::digest(&pdf));
        let key = if let Some(session) = session {
            format!(
                "{}/temporary/{}/{session}/{id}.{extension}",
                actor.tenant,
                urlencoding::encode(actor.user)
            )
        } else if let Some(project) = &project_id {
            format!(
                "{}/projects/{project}/pengolo/{id}.{extension}",
                actor.tenant
            )
        } else {
            format!(
                "{}/{}/pengolo/{id}.{extension}",
                actor.tenant,
                urlencoding::encode(actor.user)
            )
        };
        let policy = self
            .uploads
            .as_ref()
            .context("Document admission unavailable")?
            .policy
            .document(
                actor.tenant,
                actor.user,
                actor.context,
                crate::application::ports::upload_policy::DocumentClaim {
                    scope: super::document_scope(
                        project_id.is_some(),
                        temporary,
                    ),
                    name,
                    mime,
                    size: i64::try_from(pdf.len())?,
                },
            )
            .await?;
        let record = Record {
            id,
            owner_id: actor.user.into(),
            project_id,
            expires_at: Some(now() + STAGING_TTL_MS),
            revision: 1,
            updated_at: now(),
            data: json!({"name":name,"originalName":name,"mime":mime,"size":pdf.len(),"key":key,"stagingKey":format!("{}/{}/pengolo/{}",actor.tenant,urlencoding::encode(actor.user),digest.get(..32).context("Invalid generated ID")?),"stagingExpiresAt":now()+STAGING_TTL_MS,"checksum":checksum,"status":"uploading","temporarySession":session,"compilerConfidential":private,"privateContext":private,"uploadPolicy":policy,"uploadContext":document_context(actor.context)?,"compilationJob":job,"artifactTtlMs":7_i64*24*60*60*1000}),
        };
        let file = self
            .store
            .reserve_file(actor.tenant, &record, temporary)
            .await?;
        ensure!(
            file.owner_id == actor.user &&
                file.data.get("checksum") == record.data.get("checksum") &&
                file.data.get("originalName") ==
                    record.data.get("originalName"),
            "Compilation publication conflict"
        );
        let ready =
            file.data.get("status").and_then(Value::as_str) == Some("ready");
        let file = if ready {
            file
        } else {
            let staged = staged_file(actor.tenant, &file)?;
            self.objects
                .write_staging(&staged, axum::body::Bytes::from(pdf))
                .await?;
            self.authorize_compiler_origin(actor, scope).await?;
            self.store
                .promote_file(
                    actor.tenant,
                    &file,
                    temporary,
                    &staged,
                    self.objects.as_ref(),
                    Some(&super::DocumentGuard {
                        service: self,
                        actor,
                        file: &file,
                    }),
                )
                .await?
        };
        self.authorize_record(actor, &file).await?;
        self.authorize_document(actor, &file, false).await?;
        if scope.is_chat_generation {
            self.store
                .record_generated_file(
                    actor.tenant,
                    &scope.grant.generation,
                    temporary,
                    &file.id,
                )
                .await?;
        }
        if !ready {
            tracing::info!(event.name = "document_compiler.pdf.published");
        }
        Ok(compiled_artifact_response(file, session))
    }
}

/// Builds the access relationships of an authorized template creation.
fn template_relationships(
    actor: &Principal<'_>,
    policy: &TemplatePolicy,
) -> Vec<AccessTuple> {
    let tenant = actor.tenant;
    let tuple =
        |relation: &str, subject_type: &str, subject_id: &str| AccessTuple {
            resource_type: "document_template".into(),
            resource_id: policy.id.clone(),
            relation: relation.into(),
            subject_type: subject_type.into(),
            subject_id: subject_id.into(),
            subject_relation: String::new(),
        };
    let mut tuples = vec![tuple("parent", "tenant", tenant)];
    if policy.scope != Scope::Plugin {
        tuples.push(tuple("owner", "user", actor.user));
    }
    if let Some(project) = &policy.project {
        tuples.push(tuple("library", "project", project));
    }
    if policy.scope == Scope::Tenant {
        tuples.push(tuple("tenant_access", "tenant", tenant));
    }
    if let Some(plugin) = &policy.plugin {
        tuples.push(tuple("plugin_source", "document_plugin", plugin));
    }
    tuples
}

/// Personal and project content cannot be widened through a shared generation.
fn validate_scope(grant: &Grant, policy: &TemplatePolicy) -> Result<()> {
    match policy.scope {
        Scope::Personal => ensure!(
            policy.owner == grant.actor && grant.project.is_none(),
            "Personal template unavailable in this library"
        ),
        Scope::Project => ensure!(
            policy.project.is_some() && policy.project == grant.project,
            "Project template is outside the generation library"
        ),
        Scope::Tenant | Scope::Plugin => {},
    }
    Ok(())
}

struct TemplateExport {
    template_id: String,
    version: String,
    paths: Vec<String>,
    name: String,
}

static ARCHIVE_LIMIT: std::sync::OnceLock<tokio::sync::Semaphore> =
    std::sync::OnceLock::new();

impl PengoloService {
    pub async fn compiler_templates(
        &self,
        token: &str,
        compiler: &dyn DocumentCompiler,
        operation: TemplateOperation,
    ) -> Result<Value> {
        let scope = self.compiler_context(token).await?;
        self.compiler_templates_execution(&scope, token, compiler, operation)
            .await
    }

    /// Routes a scoped compiler operation after live authorization of its
    /// workspace or chat origin.
    pub async fn compiler_templates_execution(
        &self,
        scope: &CompilerExecution,
        token: &str,
        compiler: &dyn DocumentCompiler,
        operation: TemplateOperation,
    ) -> Result<Value> {
        let actor = scope.actor();
        self.authorize_compiler_origin(&actor, scope).await?;
        let execution = match scope.execution_context.as_deref() {
            Some(execution) => registered_context(
                &self.agent.capabilities().await?,
                Some(execution),
            )?,
            None => None,
        };
        if execution.is_some() {
            ensure!(
                matches!(
                    &operation,
                    TemplateOperation::List { .. } |
                        TemplateOperation::Read { .. } |
                        TemplateOperation::DocumentCase { .. } |
                        TemplateOperation::Export { .. }
                ),
                "Template administration is unavailable inside specialized chats"
            );
        }
        match operation {
            TemplateOperation::DocumentCase {
                template_id,
                fields,
            } => {
                let project = scope
                    .project_id
                    .as_deref()
                    .context("Document case requires a project")?;
                self.document_case(&actor, project, &template_id, fields)
                    .await
            },
            TemplateOperation::PluginCatalog => {
                let mut items = Vec::new();
                for item in self.agent.document_templates().await? {
                    let enabled = self
                        .auth
                        .is_authorized(
                            actor.user,
                            actor.tenant,
                            Permission::Use,
                            "document_plugin",
                            &item.plugin_id,
                            Some(actor.context),
                        )
                        .await?;
                    items.push(json!({"plugin_id":item.plugin_id,"plugin_version":item.plugin_version,"key":item.key,"name":item.template.name,"enabled":enabled}));
                }
                Ok(json!({"items":items}))
            },
            TemplateOperation::EnablePlugin { plugin_id, enabled } => {
                ensure!(
                    self.auth
                        .is_authorized(
                            actor.user,
                            actor.tenant,
                            Permission::Manage,
                            "tenant",
                            actor.tenant,
                            Some(actor.context)
                        )
                        .await?,
                    "Plugin administration denied"
                );
                ensure!(
                    self.agent
                        .document_templates()
                        .await?
                        .iter()
                        .any(|item| item.plugin_id == plugin_id),
                    "Plugin template inventory unavailable"
                );
                let tuple = |relation: &str| AccessTuple {
                    resource_type: "document_plugin".into(),
                    resource_id: plugin_id.clone(),
                    relation: relation.into(),
                    subject_type: "tenant".into(),
                    subject_id: actor.tenant.into(),
                    subject_relation: String::new(),
                };
                self.access
                    .set(actor.tenant, &tuple("parent"), true)
                    .await?;
                self.access
                    .set(actor.tenant, &tuple("enabled"), enabled)
                    .await?;
                Ok(json!({"enabled":enabled}))
            },
            TemplateOperation::List { after } => {
                self.list_compiler_templates(
                    &actor,
                    execution.as_deref(),
                    token,
                    compiler,
                    after,
                )
                .await
            },
            TemplateOperation::Put { template } => {
                ensure!(
                    template.scope != Scope::Plugin &&
                        template.plugin.is_none(),
                    "Plugin templates must come from the installed package"
                );
                compiler
                    .templates(token, TemplateOperation::Put { template })
                    .await
            },
            TemplateOperation::Export {
                template_id,
                version,
                paths,
                name,
            } => {
                self.export_compiler_template(
                    scope,
                    token,
                    compiler,
                    TemplateExport {
                        template_id,
                        version,
                        paths,
                        name,
                    },
                )
                .await
            },
            operation => compiler.templates(token, operation).await,
        }
    }

    /// Reconciles only installed templates visible to the current scope.
    async fn list_compiler_templates(
        &self,
        actor: &Principal<'_>,
        execution: Option<&str>,
        token: &str,
        compiler: &dyn DocumentCompiler,
        after: String,
    ) -> Result<Value> {
        for item in self.agent.document_templates().await? {
            if item.execution_context.is_some() &&
                item.execution_context.as_deref() != execution
            {
                continue;
            }

            if !self
                .auth
                .is_authorized(
                    actor.user,
                    actor.tenant,
                    Permission::Use,
                    "document_plugin",
                    &item.plugin_id,
                    Some(actor.context),
                )
                .await?
            {
                continue;
            }
            self.sync_installed_compiler_template(
                actor, item, token, compiler,
            )
            .await?;
        }
        compiler
            .templates(token, TemplateOperation::List { after })
            .await
    }

    /// Publishes the exact installed template revision returned by the
    /// compiler. A failed upsert does not hide the rest of the catalog.
    async fn sync_installed_compiler_template(
        &self,
        actor: &Principal<'_>,
        item: PluginTemplate,
        token: &str,
        compiler: &dyn DocumentCompiler,
    ) -> Result<()> {
        let mut template = item.template;
        let id = plugin_template_id(actor.tenant, &item.plugin_id, &item.key);
        template.id = Some(id.clone());
        template.scope = Scope::Plugin;
        template.plugin = Some(item.plugin_id);
        template.project = None;
        match compiler
            .templates(token, TemplateOperation::Put { template })
            .await
        {
            Ok(reference) => {
                ensure!(
                    reference.get("template_id").and_then(Value::as_str) ==
                        Some(id.as_str()),
                    "Compiler returned a different plugin template"
                );
                let version = reference
                    .get("version")
                    .and_then(Value::as_str)
                    .context("Invalid plugin revision")?;
                compiler
                    .templates(
                        token,
                        TemplateOperation::Publish {
                            template_id: id,
                            version: version.into(),
                        },
                    )
                    .await?;
            },
            Err(_) => tracing::warn!(
                event.name = "document_compiler.plugin.template_unavailable"
            ),
        }
        Ok(())
    }

    /// Resolves an authorized compiler revision and copies the selected
    /// assets into a bounded archive.
    async fn export_compiler_template(
        &self,
        scope: &CompilerExecution,
        token: &str,
        compiler: &dyn DocumentCompiler,
        export: TemplateExport,
    ) -> Result<Value> {
        let TemplateExport {
            template_id,
            version,
            paths,
            name,
        } = export;
        ensure!(
            !paths.is_empty() && paths.len() <= 64,
            "Invalid export selection"
        );
        let _permit = ARCHIVE_LIMIT
            .get_or_init(|| tokio::sync::Semaphore::new(2))
            .acquire()
            .await?;
        self.authorize_compiler_origin(&scope.actor(), scope)
            .await?;
        let template =
            compiler.template(token, &template_id, &version).await?;
        let mut archive = galadril_document_compiler::archive::Archive::new();
        for path in &paths {
            let asset = template
                .assets
                .iter()
                .find(|asset| asset.path == *path)
                .context("Export file unavailable")?;
            archive.add(path, &asset.data)?;
        }
        let identity = format!(
            "{:x}",
            sha2::Sha256::digest(serde_json::to_vec(&(
                template_id,
                version,
                paths
            ))?)
        );
        self.publish_compiler_artifact(
            scope,
            CompiledArtifact {
                id: &identity,
                name: &name,
                mime: "application/zip",
                bytes: archive.finish()?,
            },
        )
        .await
    }

    pub async fn save_compiled_batch(
        &self,
        token: &str,
        compiler: &dyn DocumentCompiler,
        jobs: &[String],
        name: &str,
    ) -> Result<Value> {
        let scope = self.compiler_context(token).await?;
        self.save_compiled_batch_execution(&scope, token, compiler, jobs, name)
            .await
    }

    pub async fn save_compiled_batch_execution(
        &self,
        scope: &CompilerExecution,
        token: &str,
        compiler: &dyn DocumentCompiler,
        jobs: &[String],
        name: &str,
    ) -> Result<Value> {
        use sha2::Digest;
        let _permit = admit_archive_jobs(
            ARCHIVE_LIMIT.get_or_init(|| tokio::sync::Semaphore::new(2)),
            jobs,
        )
        .await?;
        self.authorize_compiler_origin(&scope.actor(), scope)
            .await?;
        let mut archive = galadril_document_compiler::archive::Archive::new();
        for (index, job) in jobs.iter().enumerate() {
            let pdf = compiler.pdf(token, job).await?;
            archive.add(&format!("document-{}.pdf", index + 1), &pdf)?;
        }
        let identity =
            format!("{:x}", sha2::Sha256::digest(serde_json::to_vec(jobs)?));
        self.publish_compiler_artifact(
            scope,
            CompiledArtifact {
                id: &identity,
                name,
                mime: "application/zip",
                bytes: archive.finish()?,
            },
        )
        .await
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn compiler_response_keeps_download_scope_and_omits_storage_keys() {
        let file = Record {
            id: "artifact".into(),
            owner_id: "reader".into(),
            project_id: None,
            expires_at: Some(1),
            revision: 1,
            updated_at: 0,
            data: json!({"name":"document.pdf","mime":"application/pdf","size":512,"key":"private-storage","stagingKey":"private-staging"}),
        };
        let response = compiled_artifact_response(file, Some("session"));
        assert_eq!(
            response.pointer("/download/url").and_then(Value::as_str),
            Some("/pengolo/files/artifact?session=session")
        );
        assert_eq!(
            response.pointer("/file/data/name").and_then(Value::as_str),
            Some("document.pdf")
        );
        assert!(response.pointer("/file/data/key").is_none());
        assert!(response.pointer("/file/data/stagingKey").is_none());
    }

    #[tokio::test]
    async fn malformed_archive_jobs_do_not_wait_for_a_slot() {
        let limit = tokio::sync::Semaphore::new(0);
        for jobs in [
            vec!["single".into()],
            vec!["duplicate".into(), "duplicate".into()],
        ] {
            let mut request = Box::pin(admit_archive_jobs(&limit, &jobs));
            let mut context =
                std::task::Context::from_waker(std::task::Waker::noop());
            assert!(matches!(
                request.as_mut().poll(&mut context),
                std::task::Poll::Ready(Err(_))
            ));
        }
    }

    #[tokio::test]
    async fn cancelling_an_admitted_archive_releases_its_slot() {
        let limit = tokio::sync::Semaphore::new(1);
        let jobs = ["1".repeat(64), "2".repeat(64)];
        let mut assembly = Box::pin(async {
            let _permit = admit_archive_jobs(&limit, &jobs).await?;
            std::future::pending::<Result<()>>().await
        });
        let mut context =
            std::task::Context::from_waker(std::task::Waker::noop());
        assert!(assembly.as_mut().poll(&mut context).is_pending());
        assert_eq!(limit.available_permits(), 0);
        drop(assembly);
        assert_eq!(limit.available_permits(), 1);
    }

    #[test]
    fn templates_cannot_widen_personal_or_project_content() {
        let mut grant = Grant {
            tenant: "tenant".into(),
            actor: "alice".into(),
            generation: "run".into(),
            project: None,
            temporary_session: None,
            bindings: Default::default(),
        };
        let mut policy = TemplatePolicy {
            version: String::new(),
            id: "a".repeat(32),
            scope: Scope::Personal,
            owner: "alice".into(),
            project: None,
            plugin: None,
        };
        assert!(validate_scope(&grant, &policy).is_ok());
        grant.actor = "admin".into();
        assert!(validate_scope(&grant, &policy).is_err());
        grant.actor = "alice".into();
        grant.project = Some("project".into());
        assert!(validate_scope(&grant, &policy).is_err());
        policy.scope = Scope::Project;
        policy.project = Some("other".into());
        assert!(validate_scope(&grant, &policy).is_err());
        policy.project = grant.project.clone();
        assert!(validate_scope(&grant, &policy).is_ok());
    }
}

#[cfg(test)]
#[path = "../../../adapters/outbound/database/pengolo_compiler_tests.rs"]
mod workflow_tests;
