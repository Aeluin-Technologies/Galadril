//! An owner requests one PDF. A nonreusable lease holds the exact references
//! in Gateway while the compiler persists only the unbound submission.

use std::collections::{BTreeMap, BTreeSet};

use galadril_document_compiler::delegation::{
    Action, AuthorizationRequest, Grant,
};
use galadril_document_compiler::domain::{
    Document, Scope as TemplateScope, Template, validate_id,
};
use galadril_document_compiler::tools::CompileInput;
use galadril_registry::domain::frontend::{BusinessContext, VaultRequirement};
use secrecy::ExposeSecret as _;
use secrecy::zeroize::Zeroizing;

use super::*;
use crate::application::usecases::extension_frontend::FrontendRelease;
use crate::application::usecases::instances::{
    DocumentOrigin, Installation, InstanceService,
};
use crate::application::usecases::vault::Vault;
use crate::application::usecases::vault::envelope::PrivateText;
use crate::domain::plugin_vault::{Handle, Scope as VaultScope};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Binding {
    slot: String,
    reference: String,
    revision: i64,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct SourcePin {
    instance_id: String,
    instance_revision: u64,
}

#[derive(Deserialize)]
#[serde(untagged, deny_unknown_fields)]
enum SourcePins {
    Direct(Vec<SourcePin>),
    Paged {
        count: usize,
        pages: Vec<Vec<(String, u64)>>,
    },
}

impl SourcePins {
    fn origin(self, root: &str, revision: u64) -> Result<DocumentOrigin> {
        match self {
            Self::Direct(rows) => DocumentOrigin::parse(
                root,
                revision,
                rows.into_iter()
                    .map(|pin| (pin.instance_id, pin.instance_revision))
                    .collect(),
            ),
            Self::Paged { count, pages } => {
                DocumentOrigin::paged(root, revision, count, pages)
            },
        }
    }
}

/// Input from the authenticated owner. No source overrides, job IDs or
/// alternative output destinations can be supplied.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct DocumentRequest {
    pub(crate) installation: Installation,
    instance_id: String,
    instance_revision: u64,
    sources: SourcePins,
    project_id: Option<String>,
    template_id: String,
    template_version: String,
    bindings: Vec<Binding>,
    variables: BTreeMap<String, Value>,
}

struct TemplatePin {
    plugin: String,
    id: String,
    version: String,
}

type Fields = BTreeMap<String, (VaultRequirement, Handle)>;

pub(super) struct Permit {
    instances: Arc<InstanceService>,
    vault: Arc<Vault>,
    installation: Installation,
    installation_id: Uuid,
    installation_version: String,
    workspace: Uuid,
    origin: DocumentOrigin,
    template: TemplatePin,
    fields: Fields,
    bound: OnceLock<()>,
}

fn matches_fields<'a>(
    declarations: impl IntoIterator<Item = (&'a str, bool)>,
    keys: impl Iterator<Item = &'a str>,
) -> bool {
    let mut supplied: BTreeSet<_> = keys.collect();
    for (name, required) in declarations {
        if !supplied.remove(name) && (required || !name.starts_with("vault_"))
        {
            return false;
        }
    }
    supplied.is_empty()
}

fn fields_for(
    template: &Template,
    context: &BusinessContext,
    bindings: &[Binding],
) -> Result<Fields> {
    ensure!(
        context.documents && (1..=16).contains(&bindings.len()),
        "Invalid document scope"
    );
    let mut fields = BTreeMap::new();
    for field in bindings {
        let requirement = context
            .vault
            .iter()
            .find(|slot| slot.slot == field.slot)
            .context("Undeclared document field")?;
        Vault::require_document_use(requirement)?;
        let handle = Handle::parse(&field.reference, field.revision)?;
        let name = format!("vault_{}", field.slot);
        ensure!(
            fields.insert(name, (requirement.clone(), handle)).is_none(),
            "Repeated binding"
        );
    }
    ensure!(
        matches_fields(
            template.bound_variables().map(|(name, variable)| {
                (name.as_str(), variable.required)
            }),
            fields.keys().map(String::as_str),
        ),
        "Invalid document binding set"
    );
    Ok(fields)
}

impl TemplatePin {
    fn admit(
        &self,
        request: &AuthorizationRequest,
    ) -> Result<AuthorizationRequest> {
        match (&request.template, request.action) {
            (None, Action::Resolve | Action::PublishPdf) => {},
            (Some(policy), Action::Use | Action::Bind) => {
                let structural = policy.owner.is_empty() &&
                    request.action == Action::Use &&
                    policy.scope == TemplateScope::Tenant &&
                    policy.plugin.is_none();
                ensure!(
                    policy.id == self.id &&
                        policy.version == self.version &&
                        policy.project.is_none() &&
                        (structural ||
                            (policy.scope == TemplateScope::Plugin &&
                                policy.plugin.as_deref() ==
                                    Some(self.plugin.as_str()) &&
                                policy.owner ==
                                    format!(
                                        "plugin:{}",
                                        self.plugin
                                    ))),
                    "Wrong compiler template"
                );
            },
            _ => bail!("Operation outside document delegation"),
        }
        let mut admitted = request.clone();
        if admitted.action == Action::Bind {
            // Reuse live template IAM, without resolving project/profile
            // fields.
            admitted.action = Action::Use;
        }
        Ok(admitted)
    }
}

impl Permit {
    pub(super) fn admit(
        &self,
        request: &AuthorizationRequest,
    ) -> Result<AuthorizationRequest> {
        self.template.admit(request)
    }

    async fn origin(&self, actor: &Principal<'_>) -> Result<()> {
        let current = self
            .instances
            .document_sources(
                actor,
                &self.installation,
                &self.origin,
                self.installation_id,
            )
            .await?;
        ensure!(
            self.fields
                .values()
                .all(|(requirement, _)| current.vault.contains(requirement)),
            "Changed vault policy"
        );
        Ok(())
    }

    fn scope<'a>(
        &'a self,
        actor: &Principal<'a>,
        slot: &'a str,
    ) -> VaultScope<'a> {
        VaultScope {
            tenant: actor.tenant,
            owner: actor.user,
            capability: &self.installation.capability_id,
            installation: self.installation_id,
            version: &self.installation_version,
            workspace: self.workspace,
            resource: self.origin.root(),
            slot,
        }
    }

    async fn current(&self, actor: &Principal<'_>) -> Result<()> {
        self.origin(actor).await?;
        for (requirement, handle) in self.fields.values() {
            self.vault
                .check_handle(&self.scope(actor, &requirement.slot), *handle)
                .await?;
        }
        Ok(())
    }

    pub(super) async fn check(
        &self,
        actor: &Principal<'_>,
        service: &PengoloService,
        request: &AuthorizationRequest,
    ) -> Result<PrivateBindings> {
        if request.action == Action::Resolve ||
            request
                .template
                .as_ref()
                .is_some_and(|policy| policy.owner.is_empty())
        {
            return Ok(PrivateBindings::default());
        }
        self.current(actor).await?;
        if request.action != Action::Bind {
            return Ok(PrivateBindings::default());
        }
        self.bound
            .set(())
            .map_err(|()| anyhow::anyhow!("Binding already consumed"))?;
        let installed = service
            .installed_document(
                actor.tenant,
                &self.template.plugin,
                &self.template.id,
            )
            .await?;
        ensure!(
            installed.version == self.template.version,
            "Changed package"
        );
        drop(installed);
        let mut private = BTreeMap::new();
        let mut bytes = 0;
        for (name, (requirement, handle)) in &self.fields {
            let field = self
                .vault
                .document_field(
                    &self.scope(actor, &requirement.slot),
                    requirement,
                    *handle,
                )
                .await?;
            let text = field.expose_secret();
            ensure!(
                !text.trim().is_empty() && !text.chars().any(char::is_control),
                "Invalid private text"
            );
            bytes += name.len() + 2 * text.len() + 8;
            ensure!(
                bytes <= 12 * 1024,
                "Document bindings exceed callback limit"
            );
            private.insert(name.clone(), field);
        }
        self.current(actor).await?;
        Ok(PrivateBindings(private))
    }
}

/// Keep decrypted fields guarded until the last lease check has succeeded.
#[derive(Default)]
pub(super) struct PrivateBindings(BTreeMap<String, PrivateText>);

impl PrivateBindings {
    pub(super) fn attach(self, grant: &mut Grant) {
        grant.bindings = self
            .0
            .into_iter()
            .map(|(name, field)| {
                (name, Value::String(field.expose_secret().to_owned()))
            })
            .collect();
    }
}

impl ChatTools {
    /// Compile one installed template under the shorter of the remaining
    /// session lifetime and the synchronous request budget.
    ///
    /// # Errors
    /// Rejects invalid scope, unavailable authorities, cancellation and
    /// timeout.
    pub(crate) async fn private_document(
        &self,
        actor: &Principal<'_>,
        request: DocumentRequest,
        release: &FrontendRelease,
        instances: &Arc<InstanceService>,
        vault: &Arc<Vault>,
        lifetime: Duration,
    ) -> Result<Zeroizing<Vec<u8>>> {
        let selection = &request.installation;
        ensure!(
            selection.capability_id == release.capability_id &&
                selection.version == release.version &&
                selection.revision == release.revision.to_string() &&
                request.instance_revision > 0,
            "Wrong release"
        );
        let origin = request
            .sources
            .origin(&request.instance_id, request.instance_revision)?;
        let plugin = selection
            .capability_id
            .split_once('.')
            .context("Missing plugin")?
            .0
            .to_owned();
        validate_id(&request.template_id, 32)?;
        validate_id(&request.template_version, 64)?;
        let service = self.pengolo_service()?;
        let generation = Uuid::new_v4().simple().to_string();
        service
            .compiler_workspace(
                actor,
                request.project_id.as_deref(),
                &generation,
            )
            .await?;
        let installed = service
            .installed_document(actor.tenant, &plugin, &request.template_id)
            .await?;
        ensure!(
            installed.version == request.template_version,
            "Wrong template"
        );
        let declaration = release
            .frontend
            .business_context()
            .context("Missing business context")?;
        let fields = fields_for(&installed, declaration, &request.bindings)?;
        let input = CompileInput {
            template_id: request.template_id.clone(),
            version: request.template_version.clone(),
            idempotency_key: Uuid::new_v4().to_string(),
            document: Document {
                variables: request.variables,
                source: None,
            },
        };
        installed.validate_submission(&input.document)?;
        drop(installed);
        let permit = Arc::new(Permit {
            instances: Arc::clone(instances),
            vault: Arc::clone(vault),
            installation_id: release.installation_id,
            installation_version: release.installation_version.clone(),
            workspace: Uuid::parse_str(&selection.workspace_id)?,
            installation: request.installation,
            origin,
            template: TemplatePin {
                plugin,
                id: request.template_id,
                version: request.template_version,
            },
            fields,
            bound: OnceLock::new(),
        });
        permit.current(actor).await?;
        let lease = self.capabilities.issue(Scope {
            tenant_id: actor.tenant.to_owned(),
            user_id: actor.user.to_owned(),
            conversation_id: generation.clone(),
            generation_id: generation,
            context: actor.context.clone(),
            expires: Instant::now() + lifetime,
            pengolo: false,
            temporary: false,
            workspace: Some(WorkspaceScope {
                project_id: request.project_id,
                document: Some(Arc::clone(&permit)),
            }),
        })?;
        let compiler = self.compiler.get().context("Compiler unavailable")?;
        let job =
            await_completion(compiler.as_ref(), lease.token(), input).await?;
        permit.current(actor).await?;
        let pdf = Zeroizing::new(compiler.pdf(lease.token(), &job).await?);
        // The installed bytes or IAM decision can change during the PDF
        // transfer. Rebuild the policy from the current catalog and run the
        // exact lease checks again before the owner can receive it.
        let current = service
            .installed_document(
                actor.tenant,
                &permit.template.plugin,
                &permit.template.id,
            )
            .await?;
        let verify = AuthorizationRequest {
            action: Action::Use,
            template: Some((&current).into()),
        };
        drop(current);
        self.authorize_workspace_compiler(lease.token(), &verify)
            .await?
            .context("Expired compiler delegation")?;
        Ok(pdf)
    }
}

async fn await_completion(
    compiler: &dyn DocumentCompiler,
    token: &str,
    input: CompileInput,
) -> Result<String> {
    let submitted = compiler.compile(token, input).await?;
    let id = submitted
        .get("job_id")
        .and_then(Value::as_str)
        .context("Missing compilation job")?;
    validate_id(id, 64)?;
    loop {
        tokio::time::sleep(Duration::from_millis(400)).await;
        let job = compiler.job(token, id, false).await?;
        ensure!(
            job.get("job_id").and_then(Value::as_str) == Some(id),
            "Wrong compilation"
        );
        match job.get("status").and_then(Value::as_str) {
            Some("queued" | "running") => {},
            Some("completed") => return Ok(id.to_owned()),
            _ => bail!("Compilation failed"),
        }
    }
}

#[cfg(test)]
mod tests {
    use galadril_document_compiler::delegation::TemplatePolicy;

    use super::*;

    #[test]
    fn paged_source_sets_are_complete_ordered_and_bounded() -> Result<()> {
        let pins: Vec<_> = (1..=257)
            .map(|index| (Uuid::from_u128(index).to_string(), 1_u64))
            .collect();
        let root = Uuid::from_u128(1).to_string();
        let parse = |rows: &[(String, u64)],
                     size: usize,
                     count: usize|
         -> Result<DocumentOrigin> {
            let pages = rows.chunks(size).collect::<Vec<_>>();
            let value = serde_json::json!({"count":count,"pages":pages});
            serde_json::from_value::<SourcePins>(value)?.origin(&root, 1)
        };
        for size in [65, 86, 128, 129, 256] {
            let rows = pins.get(..size).context("Missing sources")?;
            parse(rows, 64, size)?;
            ensure!(parse(rows, 63, size).is_err());
            ensure!(parse(rows, 64, size + 1).is_err());
        }
        ensure!(parse(&pins, 64, 257).is_err());
        ensure!(
            parse(pins.get(1..).context("Missing pins")?, 64, 256).is_err()
        );
        let mut rows = pins.into_iter().take(65).collect::<Vec<_>>();
        rows.reverse();
        ensure!(parse(&rows, 64, 65).is_err());
        rows.reverse();
        rows.truncate(64);
        let mut duplicate = rows.clone();
        duplicate.push(rows.last().context("Missing last pin")?.clone());
        ensure!(parse(&duplicate, 64, 65).is_err());
        ensure!(parse(&rows, 64, 64).is_err());
        for invalid in [
            serde_json::json!({"count":65,"pages":[],"tenant":"other"}),
            serde_json::json!({"count":65,"pages":[[[root,1,"other"]]]}),
            serde_json::json!({"count":65,"pages":[[[root,true]]]}),
        ] {
            ensure!(serde_json::from_value::<SourcePins>(invalid).is_err());
        }
        Ok(())
    }

    #[test]
    fn only_optional_vault_fields_may_be_omitted() {
        let matches = |keys: &[&str]| {
            matches_fields(
                [
                    ("vault_name", true),
                    ("vault_number", false),
                    ("profile_id", false),
                ],
                keys.iter().copied(),
            )
        };
        assert!(matches(&["vault_name", "profile_id"]));
        assert!(matches(&["vault_name", "profile_id", "vault_number"]));
        assert!(!matches(&["profile_id"]));
        assert!(!matches(&["vault_name"]));
        assert!(!matches(&["vault_name", "profile_id", "vault_other"]));
    }

    #[test]
    fn only_a_bound_plugin_revision_can_request_substitution() -> Result<()> {
        let pin = TemplatePin {
            plugin: "prism".into(),
            id: "1".repeat(32),
            version: "2".repeat(64),
        };
        let request = AuthorizationRequest {
            action: Action::Bind,
            template: Some(TemplatePolicy {
                id: pin.id.clone(),
                version: pin.version.clone(),
                owner: "plugin:prism".into(),
                scope: TemplateScope::Plugin,
                project: None,
                plugin: Some(pin.plugin.clone()),
            }),
        };
        let mut delivery = pin.admit(&request)?;
        ensure!(delivery.action == Action::Use);
        delivery
            .template
            .as_mut()
            .context("Missing template")?
            .version = "3".repeat(64);
        ensure!(pin.admit(&delivery).is_err());
        for change in [
            "owner", "plugin", "id", "version", "scope", "project", "publish",
            "edit", "delete",
        ] {
            let mut other = request.clone();
            let policy =
                other.template.as_mut().context("Missing template")?;
            match change {
                "owner" => policy.owner.clear(),
                "plugin" => policy.plugin = Some("foreign".into()),
                "id" => policy.id = "3".repeat(32),
                "version" => policy.version = "4".repeat(64),
                "scope" => policy.scope = TemplateScope::Tenant,
                "project" => policy.project = Some("5".repeat(32)),
                "publish" => other.action = Action::Publish,
                "edit" => other.action = Action::Edit,
                _ => other.action = Action::Delete,
            }
            ensure!(pin.admit(&other).is_err());
        }
        Ok(())
    }
}
