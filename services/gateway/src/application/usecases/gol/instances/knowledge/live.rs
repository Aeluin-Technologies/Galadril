//! One exact permission revision per complete ledger cut. Historical records
//! are never exposed to the caller, even if a predecessor was previously read.

use anyhow::{Context, Result, ensure};
use galadril_ontology::authorization::{
    Clearance, Computation, Flow, Operation, SinkKind,
};
use galadril_ontology::export::SymbolDescription;
use galadril_ontology::instance::{self, Instance};
use galadril_ontology::rules::Program;
use galadril_ontology::{FieldKind, Name, Primitive, TypeRef};

use super::super::super::{Backend, GolService, owner};
use super::super::policy::{Data, InstanceOperation, resource};
use super::super::service::Admission as Decision;
use super::custody::History;
use super::solve::{Admission, Gate};
use crate::application::ports::instances::{InstanceScope, InstanceStore};
use crate::application::usecases::pengolo::Principal;

pub(super) struct Live<'a> {
    pub service: &'a GolService,
    pub actor: &'a Principal<'a>,
    pub scope: &'a InstanceScope,
    pub store: &'a dyn InstanceStore,
    pub history: &'a History,
    pub name: Name,
    pub audience: super::Audience,
}

fn is_observation_anchor(description: &SymbolDescription) -> bool {
    description.properties.iter().any(|property| {
        property.name.as_str() == "observations" &&
            matches!(
                property.kind,
                FieldKind::Value(TypeRef::Primitive(Primitive::String))
            )
    })
}

impl Live<'_> {
    fn operation(&self) -> InstanceOperation {
        match self.audience {
            super::Audience::Browser => InstanceOperation::Read,
            super::Audience::Model => InstanceOperation::Model,
        }
    }

    pub(super) async fn admit(&self) -> Result<Admission> {
        let row = self.history.rows.last().context("No active anchor")?;
        let pin = &row.definition;
        self.service
            .check_instance_namespace(
                self.actor.tenant,
                self.actor.user,
                self.actor.context,
                row,
                self.operation(),
            )
            .await?;
        let decision = self
            .service
            .instance_admission(
                self.actor.tenant,
                self.actor.user,
                self.actor.context,
                &pin.ontology_id,
            )
            .await?;
        let (active, description) =
            decision.definition(&pin.ontology_id, &pin.symbol).await?;
        ensure!(
            &active == pin && is_observation_anchor(&description),
            "Missing active observation schema"
        );
        if let Some(record) = &self.history.previous {
            decision.state.include_input(&record.flow)?;
        }
        let program = self.authorize(&decision, &description, row).await?;
        let current = self.store.get(self.scope, &row.instance_id).await?;
        ensure!(
            current.as_ref() == Some(row) && decision.archive.is_live(),
            "Stale anchor"
        );
        let flow = decision.state.current_label()?;
        let (destination, purpose) = self.audience.channel();
        check_sink(decision.backend, &flow, destination, purpose)?;
        check_sink(decision.backend, &flow, "registry", "persistence")?;
        Ok(Admission {
            program,
            archive: decision.archive.archive_sha256(),
            clearance: decision.actor.clearance,
            flow,
        })
    }

    async fn authorize(
        &self,
        decision: &Decision<'_>,
        description: &SymbolDescription,
        head: &Instance,
    ) -> Result<Program> {
        let target = owner(&description.target)?;
        let named = decision.named_types(description).await?;
        let mut program = None;
        for row in &self.history.rows {
            let revision = row.revision.to_string();
            let data = Data {
                admission: decision,
                object: resource(row, target)?,
                revision: &revision,
                operation: self.operation(),
            };
            data.check(description, self.operation()).await?;
            let read =
                data.access(description.target.clone(), Operation::Read)?;
            let snapshot = data.snapshot(&read).await?;
            let contract = decision
                .archive
                .invariant_contract_checked(
                    &read,
                    &snapshot,
                    &decision.relationships,
                )
                .await
                .map_err(|_| anyhow::anyhow!("Snapshot unavailable"))?;
            let checked = instance::validate_with_definitions(
                &row.body,
                description,
                &contract,
                &named,
            )?;
            ensure!(
                checked.references.is_empty() &&
                    row.body.documents.is_empty() &&
                    row.body.assertions.is_empty() &&
                    row.body.roles.is_empty(),
                "Outside the observation partition"
            );
            if row.revision == head.revision {
                program = decision
                    .archive
                    .program(
                        &read,
                        &self.name,
                        &snapshot,
                        &decision.relationships,
                    )
                    .await;
            }
        }
        program.context("Program unavailable")
    }
}

#[async_trait::async_trait]
impl Gate for Live<'_> {
    async fn persist(
        &self,
        expected: &Admission,
        receipt: &mut super::Receipt,
    ) -> Result<()> {
        super::projection::publish(self, expected, receipt).await
    }

    async fn recheck(&self, expected: &Admission) -> Result<()> {
        let fresh = self.admit().await?;
        ensure!(
            fresh.archive == expected.archive &&
                fresh.program.digest()? == expected.program.digest()? &&
                fresh.flow == expected.flow &&
                fresh.clearance == expected.clearance,
            "Changed authority"
        );
        Ok(())
    }
}

/// Storage, model transfer and browser delivery have separate allowlists. The
/// durable envelope retains the exact label including all purpose
/// restrictions.
fn check_sink(
    backend: &Backend,
    flow: &Flow,
    destination: &str,
    purpose: &str,
) -> Result<()> {
    let kind = if destination == "llm" {
        SinkKind::External
    } else {
        SinkKind::Internal
    };
    let destination =
        destination.parse::<galadril_ontology::QualifiedName>()?;
    let purpose = purpose.parse::<galadril_ontology::QualifiedName>()?;
    let sink = backend
        .authority
        .sinks
        .get(&destination)
        .context("Unknown channel")?;
    ensure!(
        sink.kind == kind && sink.purposes.contains(&purpose),
        "Unapproved disclosure"
    );
    let mut clearance = Clearance::new(sink.clearance);
    clearance.compartments.clone_from(&sink.compartments);
    let context = Computation::from_inputs(clearance, flow.clone())?;
    context.check_write(flow, &destination, &purpose)?;
    Ok(())
}
