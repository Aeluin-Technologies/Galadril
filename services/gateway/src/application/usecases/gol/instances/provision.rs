//! Create-only writer grants for a host-selected identity. The operator
//! controls the authoring project and source for each installation.
use anyhow::{Context, Result, ensure};
use galadril_ontology::instance::DefinitionPin;
use uuid::Uuid;

use super::super::{GolService, Permission};
use super::policy::instance_resource;
use crate::application::ports::instances::InstanceScope;
use crate::application::usecases::pengolo::Principal;
use crate::domain::instance_workspace::Workspace;

impl GolService {
    /// Provision a writer only. The new object receives no owner, transfer,
    /// execution, metadata or application-specific permissions.
    pub(crate) async fn reserve_instance(
        &self,
        actor: &Principal<'_>,
        scope: &InstanceScope,
        pin: &DefinitionPin,
    ) -> Result<Uuid> {
        ensure!(scope.tenant_id == actor.tenant, "Invalid tenant");
        let project = if scope.owner_id == actor.user {
            ensure!(!actor.user.starts_with("project:"), "Invalid principal");
            format!("gol-{}", scope.installation_id)
        } else {
            let Workspace::Project(id) = Workspace::parse(&scope.owner_id)?
            else {
                anyhow::bail!("Invalid namespace")
            };
            ensure!(id.to_string() == scope.workspace_id, "Invalid workspace");
            id.simple().to_string()
        };
        let id = Uuid::new_v4();
        let object = instance_resource(
            actor.tenant,
            &scope.owner_id,
            &scope.installation_id,
            &scope.workspace_id,
            &id.to_string(),
            &pin.target()?,
        )?;
        let ontology = pin.ontology_id.as_str();
        for (permission, kind, key) in [
            (Permission::View, "tenant", actor.tenant),
            (Permission::Edit, "project", project.as_str()),
            (Permission::Edit, "ontology", ontology),
        ] {
            ensure!(
                self.auth
                    .is_authorized(
                        actor.user,
                        actor.tenant,
                        permission,
                        kind,
                        key,
                        Some(actor.context)
                    )
                    .await?,
                "Authoring unavailable"
            );
        }
        let source = self
            .auth
            .authoring_source(
                actor.user,
                actor.tenant,
                Uuid::parse_str(&scope.installation_id)?,
                actor.context,
            )
            .await?
            .context("Authoring unavailable")?;
        self.backend()?
            .provider
            .reserve_writer(
                &object,
                &format!("raw:{source}"),
                actor.user,
                ontology,
            )
            .await?;
        tracing::info!(event.name = "plugin.instance.reserved");
        Ok(id)
    }
}
