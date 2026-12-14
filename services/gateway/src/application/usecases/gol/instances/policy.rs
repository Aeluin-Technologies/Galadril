use anyhow::{Result, ensure};
use galadril_ontology::authorization::{
    Access, Decision, Denial, Instance, Operation, Route,
};
use galadril_ontology::export::SymbolDescription;
use galadril_ontology::instance::{self, Instance as Record};
use galadril_ontology::{FieldKind, FieldRef, Reference, SymbolRef};
use sha2::{Digest, Sha256};

use super::super::snapshot::{DataSnapshotEvidence, Snapshot};
use super::service::Admission;

/// Reads and writes include human visibility. Model disclosure additionally
/// requires transfer authority for the complete record.
#[derive(Clone, Copy, PartialEq, Eq)]
pub(crate) enum InstanceOperation {
    Read,
    Write,
    Model,
    DocumentImport,
    MigrateFrom,
}

/// A conclusive policy refusal on a concrete candidate. Only this error is
/// eligible for filtering. Unknown policy, stale evidence and outages fail
/// the whole request.
#[derive(Debug)]
pub(crate) struct Denied;

impl std::fmt::Display for Denied {
    fn fmt(
        &self,
        formatter: &mut std::fmt::Formatter<'_>,
    ) -> std::fmt::Result {
        formatter.write_str("Instance denied")
    }
}

impl std::error::Error for Denied {}

fn require_decision(decision: Decision) -> Result<()> {
    match decision {
        Decision::Allow => Ok(()),
        Decision::Deny(
            Denial::Relationship |
            Denial::Cedar |
            Denial::Conditional |
            Denial::Flow,
        ) => Err(Denied.into()),
        _ => anyhow::bail!("GOL authorization unavailable"),
    }
}

/// A distinct bridge namespace from ingestion IDs and schema resources.
/// The namespace and durable installation are authenticated before binding.
pub(in crate::application::usecases::gol) fn resource(
    record: &Record,
    target: &SymbolRef,
) -> Result<Instance> {
    instance_resource(
        &record.tenant_id,
        &record.actor_id,
        &record.installation_id,
        &record.workspace_id,
        &record.instance_id,
        target,
    )
}

/// Reservations and persisted records must use identical bridge keys.
pub(super) fn instance_resource(
    tenant: &str,
    namespace: &str,
    installation: &str,
    workspace: &str,
    id: &str,
    target: &SymbolRef,
) -> Result<Instance> {
    ensure!(
        !namespace.is_empty() &&
            !tenant.is_empty() &&
            instance::valid_instance_id(installation) &&
            instance::valid_instance_id(workspace) &&
            instance::valid_instance_id(id),
        "Invalid instance namespace"
    );
    let identity =
        serde_json::to_vec(&[namespace, installation, workspace, id])?;
    Ok(Instance {
        tenant: tenant.into(),
        owner: target.clone(),
        id: format!("instance:{:x}", Sha256::digest(identity)).into(),
    })
}

pub(super) struct Data<'a> {
    pub(super) admission: &'a Admission<'a>,
    pub(super) object: Instance,
    pub(super) revision: &'a str,
    pub(super) operation: InstanceOperation,
}

impl Data<'_> {
    pub(super) fn access(
        &self,
        target: Reference,
        operation: Operation,
    ) -> Result<Access> {
        let (destination, purpose) = match operation {
            Operation::Read => ("browser", "ontology_exploration"),
            Operation::Write => ("registry", "persistence"),
            Operation::Transfer
                if self.operation == InstanceOperation::DocumentImport =>
            {
                ("registry", "persistence")
            },
            Operation::Transfer => ("llm", "extraction"),
            _ => anyhow::bail!("Invalid instance destination"),
        };
        Ok(Access {
            route: Route::new(target, operation),
            instance: self.object.clone(),
            destination: destination.parse()?,
            purpose: purpose.parse()?,
        })
    }

    pub(super) async fn snapshot<'a>(
        &'a self,
        access: &'a Access,
    ) -> Result<Snapshot<'a>> {
        let snapshot = Snapshot::prepare_data(
            self.admission.request(access),
            DataSnapshotEvidence::new(self.revision, None)?,
        )
        .await?
        .at_consistency(&self.admission.relationships.consistency);
        self.admission.check_bindings(&snapshot)?;
        Ok(snapshot)
    }

    async fn authorize(
        &self,
        target: Reference,
        operation: Operation,
    ) -> Result<()> {
        let access = self.access(target, operation)?;
        let snapshot = self.snapshot(&access).await?;
        let decision = self
            .admission
            .archive
            .authorize_checked(
                &access,
                &snapshot,
                &self.admission.relationships,
            )
            .await?;
        require_decision(decision)
    }

    pub(super) async fn check(
        &self,
        description: &SymbolDescription,
        operation: InstanceOperation,
    ) -> Result<()> {
        let routes: &[Operation] = match operation {
            InstanceOperation::Read => &[Operation::Read],
            InstanceOperation::Write | InstanceOperation::MigrateFrom => {
                &[Operation::Read, Operation::Write]
            },
            InstanceOperation::Model | InstanceOperation::DocumentImport => {
                &[Operation::Read, Operation::Transfer]
            },
        };
        for route in routes {
            self.authorize(description.target.clone(), *route).await?;
            for field in &description.properties {
                // The aggregate owns key creation. The read route above
                // checks the key guard and label. Replacements retain keys.
                if *route == Operation::Write &&
                    matches!(field.kind, FieldKind::Key(_))
                {
                    continue;
                }
                let target = FieldRef::new(
                    self.object.owner.clone(),
                    field.name.clone(),
                );
                self.authorize(target.into(), *route).await?;
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use anyhow::Context;
    use galadril_ontology::instance::DefinitionPin;

    use super::*;

    #[test]
    fn bridge_identity_is_stable_across_revisions_and_scoped_to_the_owner()
    -> Result<()> {
        let mut row = Record {
            tenant_id: "tenant".into(),
            actor_id: "owner".into(),
            installation_id: "a0000000-0000-4000-8000-000000000001".into(),
            workspace_id: "b0000000-0000-4000-8000-000000000002".into(),
            instance_id: "c0000000-0000-4000-8000-000000000003".into(),
            revision: 1,
            state: "active".into(),
            body: instance::InstanceBody::default(),
            definition: DefinitionPin {
                ontology_id: "prism.samples".into(),
                module_version: "1.0.0".into(),
                source_revision: "commit".into(),
                generation: "a".repeat(32),
                sha256: "b".repeat(64),
                symbol: "Sample".into(),
                kind: "entity".into(),
            },
        };
        let target = row.definition.target()?;
        let original = resource(&row, &target)?;
        assert_eq!(
            original.id.as_ref(),
            "instance:9b4e7ac6630c54e2fef0932a465f6cae1bd3bf631dfb17593ee96d198c10b102"
        );
        row.revision += 1;
        assert_eq!(resource(&row, &target)?, original);
        for field in 0..5 {
            let mut other = row.clone();
            match field {
                0 => other.tenant_id.push('b'),
                1 => other.actor_id.push('b'),
                2 => other.installation_id = row.workspace_id.clone(),
                3 => other.workspace_id = row.installation_id.clone(),
                _ => other.instance_id = row.installation_id.clone(),
            }
            assert_ne!(
                resource(&other, &target)?.object_id(),
                original.object_id()
            );
        }
        Ok(())
    }

    #[test]
    fn only_deterministic_data_denials_may_be_filtered() -> Result<()> {
        require_decision(Decision::Allow)?;
        for reason in [
            Denial::Relationship,
            Denial::Conditional,
            Denial::Cedar,
            Denial::Flow,
        ] {
            let error = require_decision(Decision::Deny(reason))
                .err()
                .context("missing denial")?;
            assert!(error.is::<Denied>());
        }
        for reason in [
            Denial::Runtime,
            Denial::Version,
            Denial::Unavailable,
            Denial::Freshness,
            Denial::CedarError,
        ] {
            let error = require_decision(Decision::Deny(reason))
                .err()
                .context("missing failure")?;
            assert!(!error.is::<Denied>());
        }
        Ok(())
    }
}
