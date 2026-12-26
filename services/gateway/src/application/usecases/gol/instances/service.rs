use std::sync::Arc;

use anyhow::{Context, Result, ensure};
use galadril_ontology::archive::remote::RemoteArchive;
use galadril_ontology::authorization::{Access, ExecutionContext, Operation};
use galadril_ontology::instance::{
    self, DefinitionPin, Instance as Record, Validated,
};

use super::super::admission::Actor;
use super::super::snapshot::{Snapshot, SnapshotRequest};
use super::super::spicedb::DecisionProvider;
use super::super::{Backend, GolService, QueryContext, owner};
use super::policy::{Data, InstanceOperation};
use super::resource;
use super::schema::InstanceSymbol;
use crate::application::usecases::authorization::Permission;
use crate::domain::instance_workspace::Workspace;

pub(super) struct Admission<'a> {
    pub(super) backend: &'a Backend,
    pub(super) actor: Actor,
    facts: &'a QueryContext,
    pub(super) state: Arc<ExecutionContext>,
    pub(super) relationships: DecisionProvider<'a>,
    pub(super) archive: RemoteArchive,
}

impl GolService {
    /// Resolve authorized metadata only for the active artifact named by a
    /// signed observation, including declarations from companion modules.
    pub(in crate::application::usecases::gol) async fn analytical_symbol(
        &self,
        (tenant, user): (&str, &str),
        facts: &QueryContext,
        key: &str,
        generation: &str,
        revision: &str,
    ) -> Result<super::super::GolSymbol> {
        let (module, _) = key.split_once("::").context("Unknown symbol")?;
        let ontology = self
            .backend()?
            .authority
            .module_owners
            .get(&module.parse()?)
            .map_or_else(|| module.to_owned(), ToString::to_string);
        let admission = self
            .instance_admission(tenant, user, facts, &ontology)
            .await?;
        ensure!(
            admission.archive.generation().to_string() == generation &&
                admission
                    .archive
                    .provenance()
                    .is_some_and(|p| p.source_revision.as_ref() == revision),
            "Inactive analytical revision"
        );
        let target = super::super::resolve(&admission.archive, key)?;
        let access = admission.backend.metadata_access(tenant, target)?;
        super::super::symbol(admission.project(access, false).await?)
    }

    pub(super) async fn instance_admission<'a>(
        &'a self,
        tenant: &str,
        user: &str,
        facts: &'a QueryContext,
        ontology: &str,
    ) -> Result<Admission<'a>> {
        self.ontology_access(tenant, user, facts, ontology).await?;
        let actor = self.actor(tenant, user).await?;
        let backend = self.backend()?;
        let archive = backend.open(tenant, ontology, None).await?;
        let state = Arc::new(ExecutionContext::from_inputs(
            &actor.principal(),
            actor.clearance.clone(),
            backend.profile.context_floor.clone(),
        )?);
        let relationships = backend
            .provider
            .read_snapshot(user)
            .await
            .context("GOL relationship snapshot unavailable")?;
        Ok(Admission {
            backend,
            actor,
            facts,
            state,
            relationships,
            archive,
        })
    }

    /// Resolve a local declaration at the current publication, without
    /// reopening source files or accepting caller-selected generations.
    pub(crate) async fn instance_definition(
        &self,
        tenant: &str,
        user: &str,
        facts: &QueryContext,
        ontology: &str,
        name: &str,
    ) -> Result<(DefinitionPin, InstanceSymbol)> {
        let admission = self
            .instance_admission(tenant, user, facts, ontology)
            .await?;
        let (pin, description) = admission.definition(ontology, name).await?;
        Ok((pin, description.try_into()?))
    }

    /// A shared workspace needs both live project membership and
    /// independent authorization of every individual GOL object.
    async fn check_instance_project(
        &self,
        tenant: &str,
        user: &str,
        facts: &QueryContext,
        id: uuid::Uuid,
        permission: Permission,
    ) -> Result<()> {
        ensure!(
            self.auth
                .is_authorized(
                    user,
                    tenant,
                    permission,
                    "project",
                    &id.simple().to_string(),
                    Some(facts)
                )
                .await?,
            "Project unavailable"
        );
        Ok(())
    }

    pub(super) async fn check_instance_namespace(
        &self,
        tenant: &str,
        user: &str,
        facts: &QueryContext,
        record: &Record,
        operation: InstanceOperation,
    ) -> Result<()> {
        ensure!(
            record.tenant_id == tenant &&
                !user.starts_with("project:") &&
                record.revision > 0,
            "GOL instance scope unavailable"
        );
        if record.actor_id != user {
            let Workspace::Project(id) = Workspace::parse(&record.actor_id)?
            else {
                anyhow::bail!("Invalid workspace")
            };
            ensure!(
                id.to_string() == record.workspace_id,
                "Invalid workspace"
            );
            let permission = match operation {
                InstanceOperation::Write | InstanceOperation::MigrateFrom => {
                    Permission::Edit
                },
                InstanceOperation::Read |
                InstanceOperation::Model |
                InstanceOperation::DocumentImport => Permission::View,
            };
            self.check_instance_project(tenant, user, facts, id, permission)
                .await?;
        }
        Ok(())
    }

    /// Join the model-authorized root into an existing worker calculation.
    /// The caller obtained this exact revision through the live model context.
    pub(in crate::application::usecases::gol) async fn include_instance(
        &self,
        principal: (&str, &str),
        facts: &QueryContext,
        record: &Record,
        context: &ExecutionContext,
    ) -> Result<()> {
        let expected = &record.definition;
        let admission = self
            .instance_admission(
                principal.0,
                principal.1,
                facts,
                &expected.ontology_id,
            )
            .await?;
        let (active, description) = admission
            .definition(&expected.ontology_id, &expected.symbol)
            .await?;
        ensure!(&active == expected, "Stale model context");
        let revision = record.revision.to_string();
        let data = Data {
            admission: &admission,
            object: resource(record, owner(&description.target)?)?,
            revision: &revision,
            operation: InstanceOperation::Model,
        };
        data.check(&description, InstanceOperation::Model).await?;
        context.include_input(&admission.state.current_label()?)?;
        Ok(())
    }

    /// Validate the complete replacement or persisted value before use.
    /// Each participant and attached resource still needs separate admission.
    pub(crate) async fn admit_instance(
        &self,
        tenant: &str,
        user: &str,
        facts: &QueryContext,
        record: &Record,
        operation: InstanceOperation,
    ) -> Result<Validated> {
        self.check_instance_namespace(tenant, user, facts, record, operation)
            .await?;
        let expected = &record.definition;
        expected.target()?;
        let admission = self
            .instance_admission(tenant, user, facts, &expected.ontology_id)
            .await?;
        let (active, description) = admission
            .definition(&expected.ontology_id, &expected.symbol)
            .await?;
        if operation == InstanceOperation::MigrateFrom {
            // The retired artifact is not a read capability. Only the locked
            // identity may be replaced. No old value is returned or copied.
            ensure!(
                expected.kind == active.kind &&
                    expected.generation != active.generation,
                "Invalid migration"
            );
        } else {
            ensure!(
                &active == expected,
                "GOL instance definition unavailable"
            );
        }
        let target = owner(&description.target)?;
        let object = resource(record, target)?;
        let revision = record.revision.to_string();
        let data = Data {
            admission: &admission,
            object,
            revision: &revision,
            operation,
        };
        data.check(&description, operation).await?;
        if matches!(
            operation,
            InstanceOperation::Model | InstanceOperation::DocumentImport
        ) {
            let mut metadata = admission.backend.metadata_access(
                &admission.actor.tenant,
                description.target.clone(),
            )?;
            metadata.route.operation = Operation::DescribeTransfer;
            let sink =
                data.access(description.target.clone(), Operation::Transfer)?;
            metadata.destination = sink.destination;
            metadata.purpose = sink.purpose;
            admission.project(metadata, true).await?;
        }
        if operation == InstanceOperation::MigrateFrom {
            return Ok(Validated {
                references: Vec::new(),
                business_key: None,
            });
        }
        let read = data.access(description.target.clone(), Operation::Read)?;
        let snapshot = data.snapshot(&read).await?;
        let contract = admission
            .archive
            .invariant_contract_checked(
                &read,
                &snapshot,
                &admission.relationships,
            )
            .await
            .map_err(|_| anyhow::anyhow!("GOL invariant unavailable"))?;
        let named = admission.named_types(&description).await?;
        Ok(instance::validate_with_definitions(
            &record.body,
            &description,
            &contract,
            &named,
        )?)
    }
}

impl Admission<'_> {
    /// Require the standard operation in addition to any plugin guards.
    /// An ontology author cannot substitute a description or read grant for
    /// the relationship and contextual action needed to change a record.
    pub(super) fn check_bindings(
        &self,
        snapshot: &Snapshot<'_>,
    ) -> Result<()> {
        for (route, descriptor) in snapshot.obligations() {
            let operation = self
                .backend
                .authority
                .operations
                .get(&route.operation)
                .context("GOL operation unavailable")?;
            let relationship = match route.operation {
                Operation::Describe => "describe",
                Operation::Read => "read",
                Operation::Write => "write",
                Operation::Transfer | Operation::DescribeTransfer => {
                    "transfer"
                },
                _ => anyhow::bail!("Unsupported GOL instance operation"),
            };
            ensure!(
                descriptor.bindings().any(|binding| {
                    binding.relationship.permission.as_str() == relationship &&
                        binding.context.action.as_ref() ==
                            operation.cedar_action
                }),
                "GOL operation binding unavailable"
            );
        }
        Ok(())
    }

    pub(super) fn request<'actor: 'request, 'request>(
        &'actor self,
        access: &'request Access,
    ) -> SnapshotRequest<'request, 'actor> {
        SnapshotRequest {
            archive: &self.archive,
            access,
            actor: &self.actor,
            state: Arc::clone(&self.state),
            facts: self.facts,
            authority: &self.backend.authority,
            context_flow: &self.backend.profile.context_floor,
        }
    }
}
