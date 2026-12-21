//! Compare-and-swap source commands against the canonical tenant snapshot.

use anyhow::{Context, Result, ensure};

use super::ports::revision::{RevisionStore, Snapshot};
use super::registry::Registry;
use crate::domain::acquisition::{
    SourceChange, SourceError, SourceSpec, SourceState, Sources,
};
use crate::domain::identity::{valid_revision, valid_tenant};
use crate::domain::ingestion::PublishedIngestion;

fn project(snapshot: Snapshot) -> Sources {
    Sources {
        revision: snapshot.revision_id,
        items: snapshot.state.sources.into_values().collect(),
    }
}

impl<S: RevisionStore> Registry<S> {
    pub(crate) async fn sources(&self, tenant: &str) -> Result<Sources> {
        ensure!(valid_tenant(tenant), "Invalid tenant");
        Ok(project(self.store.load(tenant, None).await?))
    }

    pub(crate) async fn change_source(
        &self,
        tenant: &str,
        author: &str,
        expected: &str,
        change: SourceChange,
    ) -> Result<Sources> {
        ensure!(
            valid_tenant(tenant) && valid_revision(expected),
            "Invalid source scope"
        );
        let mut snapshot = self.store.load(tenant, None).await?;
        ensure!(snapshot.revision_id == expected, SourceError::Conflict);
        let source = change.apply(&snapshot.state.sources, author)?;
        if matches!(source.state, SourceState::Validated | SourceState::Active)
        {
            self.check_publication(tenant, &snapshot, &source.spec)
                .await?;
        }
        snapshot.state.sources.insert(source.id.clone(), source);
        snapshot.revision_id = self
            .store
            .commit(
                tenant,
                expected,
                &snapshot.state,
                author,
                "Change acquisition source",
            )
            .await?;
        Ok(project(snapshot))
    }

    async fn check_publication(
        &self,
        tenant: &str,
        snapshot: &Snapshot,
        spec: &SourceSpec,
    ) -> Result<()> {
        let pipeline = &spec.pipeline_id;
        let revision = &spec.revision_id;
        let deployed =
            self.runtime_pipeline(tenant, pipeline, revision).await?;
        let routes = PublishedIngestion::from_pipeline(
            pipeline,
            revision,
            &deployed.definition,
        )?;
        let mut selected = routes.into_iter().filter(|route| {
            route.source_id == spec.source_id && !route.is_secondary()
        });
        let route = selected.next().context("Source unavailable")?;
        ensure!(selected.next().is_none(), "Ambiguous source");
        let binding = self
            .compiled_gol_binding(
                tenant,
                pipeline,
                revision,
                &route.block_id,
                &deployed.definition,
            )
            .await?
            .binding;
        spec.verify_route(tenant, route, &binding)?;
        let ontology = snapshot
            .state
            .ontologies
            .get(&binding.ontology_id)
            .filter(|record| record.deletion_base.is_none())
            .context("Source ontology unavailable")?;
        let active = self
            .gol_summary(tenant, &snapshot.revision_id, ontology)
            .await?;
        ensure!(
            active.status == "published" &&
                active.active_generation.as_ref() ==
                    Some(&binding.generation) &&
                active.active_source_revision.as_ref() ==
                    Some(&binding.source_revision),
            "Source publication unavailable"
        );
        Ok(())
    }
}
