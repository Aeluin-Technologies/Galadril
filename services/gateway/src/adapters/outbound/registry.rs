//! Registry gRPC adapter with PostgreSQL retained only for execution records.

use anyhow::{Context, Result};
use galadril_registry::domain::acquisition::{SourceChange, Sources};
use galadril_registry::domain::models::{Capability, ModelPlan, ModelProfile};
use galadril_registry::grpc::RegistryClient;
use galadril_registry::proto;
use sqlx::Row;
use tonic::Code;

use crate::adapters::outbound::database::connection::Database;
use crate::application::ports::control_plane_store::{
    ControlPlaneStore, GolCompileApproval, GolDependencyPreview,
    GolDiagnostic, GolFile, GolPackageOrigin, GolPublication, GolSummary,
    GolValidation, GolWorkspace, GolWrite, PipelineExecution,
    PipelineOntologyBinding,
};
use crate::application::ports::embedding_profiles::{
    EmbeddingProfile, EmbeddingProfiles, EmbeddingUse,
};
use crate::application::ports::pipeline_store::{
    NewPipelineRevision, PipelineDefinition, PipelineStore,
};
use crate::application::ports::sources::{Rejection, SourceRegistry};

const HARD_LIMIT: usize = 100;

#[async_trait::async_trait]
impl EmbeddingProfiles for RegistryClient {
    async fn profiles(
        &self,
        tenant: &str,
        role: EmbeddingUse,
    ) -> Result<Vec<EmbeddingProfile>> {
        let slot = match role {
            EmbeddingUse::Document => "document.embedding",
            EmbeddingUse::Entity => "entity.embedding",
        };
        let plan =
            match self.model_plan(tenant, Capability::Embedding, slot).await {
                Ok(plan) => plan,
                Err(error)
                    if error
                        .downcast_ref::<tonic::Status>()
                        .is_some_and(|s| s.code() == Code::NotFound) =>
                {
                    // Registry checks for the absence of both model profiles.
                    return self.legacy_embedding_profiles(tenant).await;
                },
                Err(error) => return Err(error),
            };
        Ok(vec![
            plan.embedding_profile.context("Missing embedding pair")?,
        ])
    }
}

pub struct RegistryStore {
    client: RegistryClient,
    model_writer: RegistryClient,
    database: Database,
}

#[async_trait::async_trait]
impl SourceRegistry for RegistryStore {
    async fn get(&self, tenant: &str) -> Result<Sources> {
        self.client.tenant_sources(tenant).await
    }

    async fn change(
        &self,
        tenant: &str,
        author: &str,
        expected: &str,
        change: SourceChange,
    ) -> Result<Sources> {
        self.client
            .change_tenant_source(tenant, author, expected, &change)
            .await
            .map_err(|error| {
                let code = error
                    .downcast_ref::<tonic::Status>()
                    .map(tonic::Status::code);
                match code {
                    Some(Code::Aborted) => Rejection::Conflict.into(),
                    Some(Code::ResourceExhausted) => Rejection::Quota.into(),
                    Some(Code::FailedPrecondition) => {
                        Rejection::Transition.into()
                    },
                    _ => error,
                }
            })
    }
}

impl RegistryStore {
    /// Composes remote artifact persistence with local audit/execution reads.
    pub fn new(client: RegistryClient, database: Database) -> Self {
        Self {
            model_writer: client.clone(),
            client,
            database,
        }
    }

    /// Use a longer deadline only for an operator-staged artifact import.
    pub(crate) fn with_model_writer(mut self, writer: RegistryClient) -> Self {
        self.model_writer = writer;
        self
    }

    /// Converts a Registry pipeline message into the Gateway domain model.
    fn pipeline(value: proto::Pipeline) -> Result<PipelineDefinition> {
        Ok(PipelineDefinition {
            authoring: if value.authoring_json.is_empty() {
                Default::default()
            } else {
                serde_json::from_slice(&value.authoring_json)?
            },
            previous_revision_id: value.previous_revision_id,
            pipeline_id: value.pipeline_id,
            name: value.name,
            owner_id: value.owner_id,
            head_revision_id: value.head_revision_id,
            published_revision_id: value.published_revision_id,
            definition: serde_json::from_slice(&value.definition_json)?,
            author_id: value.author_id,
            message: value.message,
            created_at_ms: value.created_at_ms,
            updated_at_ms: value.updated_at_ms,
            deleted_at_ms: value.deleted_at_ms,
        })
    }

    /// Converts Registry failures without exposing transport internals
    /// upstream.
    #[expect(
        clippy::needless_pass_by_value,
        reason = "Result::map_err consumes the source error at this transport boundary"
    )]
    fn request_error(status: tonic::Status) -> anyhow::Error {
        anyhow::anyhow!("Registry request failed: {}", status.message())
    }

    /// Converts PostgreSQL timestamps to the API's Unix-millisecond form.
    fn to_ms(value: sqlx::types::time::OffsetDateTime) -> i64 {
        value.unix_timestamp() * 1000 +
            i64::from(value.nanosecond()) / 1_000_000
    }

    fn gol_summary(value: proto::GolSummary) -> GolSummary {
        GolSummary {
            ontology_id: value.ontology_id,
            display_name: value.display_name,
            source_revision: value.source_revision,
            active_generation: value.active_generation,
            active_source_revision: value.active_source_revision,
            status: value.status,
            origin: value.origin.map(|origin| GolPackageOrigin {
                plugin_id: origin.plugin_id,
                plugin_version: origin.plugin_version,
                package_version: origin.package_version,
            }),
        }
    }

    fn gol_diagnostic(value: proto::GolDiagnostic) -> Result<GolDiagnostic> {
        Ok(GolDiagnostic {
            code: value.code,
            message: value.message,
            path: value.path,
            start: usize::try_from(value.start)?,
            end: usize::try_from(value.end)?,
            severity: value.severity,
        })
    }

    fn gol_dependency(
        value: proto::GolDependency,
    ) -> galadril_registry::gol_service::GolDependency {
        galadril_registry::gol_service::GolDependency {
            ontology_id: value.ontology_id,
            generation: value.generation,
            source_revision: value.source_revision,
        }
    }

    fn gol_workspace(value: proto::GolWorkspace) -> Result<GolWorkspace> {
        Ok(GolWorkspace {
            summary: Self::gol_summary(
                value.summary.context("Registry GOL summary missing")?,
            ),
            files: value
                .files
                .into_iter()
                .map(|file| GolFile {
                    path: file.path,
                    text: file.text,
                })
                .collect(),
            diagnostics: value
                .diagnostics
                .into_iter()
                .map(Self::gol_diagnostic)
                .collect::<Result<Vec<_>>>()?,
            dependencies: value
                .dependencies
                .into_iter()
                .map(Self::gol_dependency)
                .collect(),
        })
    }
}

#[async_trait::async_trait]
impl PipelineStore for RegistryStore {
    async fn author(
        &self,
        tenant: &str,
        expected: Option<&str>,
        revision: &NewPipelineRevision<'_>,
        command: &galadril_registry::authoring::AuthoringCommand,
    ) -> Result<PipelineDefinition> {
        let response = self
            .client
            .clone()
            .put_pipeline(proto::PutPipelineRequest {
                tenant_id: tenant.to_owned(),
                pipeline_id: revision.pipeline_id.to_owned(),
                name: revision.name.to_owned(),
                owner_id: revision.owner_id.to_owned(),
                definition_json: serde_json::to_vec(revision.definition)?,
                author_id: revision.author_id.to_owned(),
                message: revision.message.to_owned(),
                expected_revision_id: expected.map(str::to_owned),
                create_only: expected.is_none(),
                authoring_command_json: Some(serde_json::to_vec(command)?),
            })
            .await
            .map_err(Self::request_error)?;
        Self::pipeline(response.into_inner())
    }

    async fn create(
        &self,
        tenant: &str,
        revision: &NewPipelineRevision<'_>,
    ) -> Result<PipelineDefinition> {
        let mut client = self.client.clone();
        let response = client
            .put_pipeline(proto::PutPipelineRequest {
                authoring_command_json: None,
                tenant_id: tenant.to_owned(),
                pipeline_id: revision.pipeline_id.to_owned(),
                name: revision.name.to_owned(),
                owner_id: revision.owner_id.to_owned(),
                definition_json: serde_json::to_vec(revision.definition)?,
                author_id: revision.author_id.to_owned(),
                message: revision.message.to_owned(),
                expected_revision_id: None,
                create_only: true,
            })
            .await
            .map_err(Self::request_error)?;
        Self::pipeline(response.into_inner())
    }

    async fn update(
        &self,
        tenant: &str,
        expected: &str,
        revision: &NewPipelineRevision<'_>,
    ) -> Result<PipelineDefinition> {
        let mut client = self.client.clone();
        let response = client
            .put_pipeline(proto::PutPipelineRequest {
                authoring_command_json: None,
                tenant_id: tenant.to_owned(),
                pipeline_id: revision.pipeline_id.to_owned(),
                name: revision.name.to_owned(),
                owner_id: revision.owner_id.to_owned(),
                definition_json: serde_json::to_vec(revision.definition)?,
                author_id: revision.author_id.to_owned(),
                message: revision.message.to_owned(),
                expected_revision_id: Some(expected.to_owned()),
                create_only: false,
            })
            .await
            .map_err(Self::request_error)?;
        Self::pipeline(response.into_inner())
    }

    async fn list(
        &self,
        tenant: &str,
        limit: usize,
    ) -> Result<Vec<PipelineDefinition>> {
        let mut client = self.client.clone();
        client
            .list_pipelines(proto::ListPipelinesRequest {
                tenant_id: tenant.to_owned(),
                limit: u32::try_from(limit.min(HARD_LIMIT))?,
            })
            .await
            .map_err(Self::request_error)?
            .into_inner()
            .pipelines
            .into_iter()
            .map(Self::pipeline)
            .collect()
    }

    async fn get(
        &self,
        tenant: &str,
        pipeline_id: &str,
    ) -> Result<Option<PipelineDefinition>> {
        let mut client = self.client.clone();
        match client
            .get_pipeline(proto::GetPipelineRequest {
                tenant_id: tenant.to_owned(),
                pipeline_id: pipeline_id.to_owned(),
                revision_id: None,
            })
            .await
        {
            Ok(response) => Self::pipeline(response.into_inner()).map(Some),
            Err(status) if status.code() == Code::NotFound => Ok(None),
            Err(status) => Err(Self::request_error(status)),
        }
    }

    async fn get_revision(
        &self,
        tenant: &str,
        pipeline_id: &str,
        revision_id: &str,
    ) -> Result<Option<PipelineDefinition>> {
        let mut client = self.client.clone();
        match client
            .get_pipeline(proto::GetPipelineRequest {
                tenant_id: tenant.to_owned(),
                pipeline_id: pipeline_id.to_owned(),
                revision_id: Some(revision_id.to_owned()),
            })
            .await
        {
            Ok(response) => Self::pipeline(response.into_inner()).map(Some),
            Err(status) if status.code() == Code::NotFound => Ok(None),
            Err(status) => Err(Self::request_error(status)),
        }
    }

    async fn publish(
        &self,
        tenant: &str,
        pipeline_id: &str,
        revision: &str,
    ) -> Result<PipelineDefinition> {
        let mut client = self.client.clone();
        let response = client
            .publish_pipeline(proto::PublishPipelineRequest {
                tenant_id: tenant.to_owned(),
                pipeline_id: pipeline_id.to_owned(),
                revision_id: revision.to_owned(),
            })
            .await
            .map_err(Self::request_error)?;
        Self::pipeline(response.into_inner())
    }

    async fn delete(
        &self,
        tenant: &str,
        pipeline_id: &str,
        expected: &str,
    ) -> Result<()> {
        let mut client = self.client.clone();
        client
            .delete_pipeline(proto::DeletePipelineRequest {
                tenant_id: tenant.to_owned(),
                pipeline_id: pipeline_id.to_owned(),
                expected_revision_id: expected.to_owned(),
            })
            .await
            .map_err(Self::request_error)?;
        Ok(())
    }
}

#[async_trait::async_trait]
impl ControlPlaneStore for RegistryStore {
    async fn gol_workspace(
        &self,
        tenant: &str,
        id: &str,
    ) -> Result<GolWorkspace> {
        let value = self
            .client
            .clone()
            .get_gol_workspace(proto::GetGolWorkspaceRequest {
                tenant_id: tenant.into(),
                ontology_id: id.into(),
                source_revision: None,
            })
            .await
            .map_err(Self::request_error)?
            .into_inner();
        Self::gol_workspace(value)
    }

    async fn save_gol_ontology(
        &self,
        tenant: &str,
        user: &str,
        input: GolWrite<'_>,
    ) -> Result<GolWorkspace> {
        let value = self
            .client
            .clone()
            .save_gol_ontology(proto::SaveGolOntologyRequest {
                tenant_id: tenant.into(),
                ontology_id: input.ontology_id.into(),
                display_name: input.display_name.into(),
                files: input
                    .files
                    .iter()
                    .map(|file| proto::GolFile {
                        path: file.path.clone(),
                        text: file.text.clone(),
                    })
                    .collect(),
                author: user.into(),
                expected_revision: input.expected_revision.map(str::to_owned),
                origin: input.origin.map(|origin| proto::GolPackageOrigin {
                    plugin_id: origin.plugin_id,
                    plugin_version: origin.plugin_version,
                    package_version: origin.package_version,
                }),
            })
            .await
            .map_err(Self::request_error)?
            .into_inner();
        Self::gol_workspace(value)
    }

    async fn preview_gol_dependencies(
        &self,
        tenant: &str,
        id: &str,
        revision: &str,
        approved: &[String],
    ) -> Result<GolDependencyPreview> {
        let value = self
            .client
            .clone()
            .preview_gol_dependencies(proto::PreviewGolDependenciesRequest {
                tenant_id: tenant.into(),
                ontology_id: id.into(),
                source_revision: revision.into(),
                approved_owners: approved.to_vec(),
            })
            .await
            .map_err(Self::request_error)?
            .into_inner();
        Ok(GolDependencyPreview {
            required_owners: value.required_owners,
            plan_pin: value.plan_pin,
            dependencies: value
                .dependencies
                .into_iter()
                .map(Self::gol_dependency)
                .collect(),
        })
    }

    async fn validate_gol_ontology(
        &self,
        tenant: &str,
        id: &str,
        revision: &str,
        approval: &GolCompileApproval,
    ) -> Result<GolValidation> {
        let value = self
            .client
            .clone()
            .validate_gol_ontology(proto::ValidateGolOntologyRequest {
                tenant_id: tenant.into(),
                ontology_id: id.into(),
                source_revision: revision.into(),
                plan_pin: approval.plan_pin.clone(),
                approved_owners: approval.approved_owners.clone(),
            })
            .await
            .map_err(Self::request_error)?
            .into_inner();
        Ok(GolValidation {
            ontology_id: value.ontology_id,
            source_revision: value.source_revision,
            status: value.status,
            diagnostics: value
                .diagnostics
                .into_iter()
                .map(Self::gol_diagnostic)
                .collect::<Result<Vec<_>>>()?,
            dependencies: value
                .dependencies
                .into_iter()
                .map(Self::gol_dependency)
                .collect(),
        })
    }

    async fn publish_gol_ontology(
        &self,
        tenant: &str,
        user: &str,
        id: &str,
        revision: &str,
        expected: Option<&str>,
        approval: &GolCompileApproval,
    ) -> Result<GolPublication> {
        let value = self
            .client
            .clone()
            .publish_gol_ontology(proto::PublishGolOntologyRequest {
                tenant_id: tenant.into(),
                ontology_id: id.into(),
                source_revision: revision.into(),
                author_id: user.into(),
                expected_generation: expected.map(str::to_owned),
                plan_pin: approval.plan_pin.clone(),
                approved_owners: approval.approved_owners.clone(),
            })
            .await
            .map_err(Self::request_error)?
            .into_inner();
        Ok(GolPublication {
            ontology_id: value.ontology_id,
            source_revision: value.source_revision,
            generation: value.generation,
        })
    }

    async fn delete_gol_ontology(
        &self,
        tenant: &str,
        user: &str,
        id: &str,
        expected: &str,
    ) -> Result<String> {
        Ok(self
            .client
            .clone()
            .delete_gol_ontology(proto::DeleteGolOntologyRequest {
                tenant_id: tenant.into(),
                ontology_id: id.into(),
                expected_revision: expected.into(),
                author: user.into(),
            })
            .await
            .map_err(Self::request_error)?
            .into_inner()
            .revision)
    }

    async fn list_gol_ontologies(
        &self,
        tenant: &str,
        limit: usize,
    ) -> Result<Vec<GolSummary>> {
        Ok(self
            .client
            .clone()
            .list_gol_ontologies(proto::ListGolOntologiesRequest {
                tenant_id: tenant.into(),
                limit: u32::try_from(limit.min(HARD_LIMIT))?,
            })
            .await
            .map_err(Self::request_error)?
            .into_inner()
            .ontologies
            .into_iter()
            .map(Self::gol_summary)
            .collect())
    }

    async fn bind_ontology(
        &self,
        tenant: &str,
        user: &str,
        pipeline: &str,
        block: &str,
        ontology: &str,
        expected: &str,
    ) -> Result<String> {
        let current = PipelineStore::get(self, tenant, pipeline)
            .await?
            .context("Pipeline unavailable")?;
        anyhow::ensure!(
            current.head_revision_id == expected,
            "pipeline head changed"
        );
        let saved = PipelineStore::author(
            self,
            tenant,
            Some(expected),
            &NewPipelineRevision {
                pipeline_id: pipeline,
                name: &current.name,
                owner_id: &current.owner_id,
                definition: &current.definition,
                author_id: user,
                message: "Bind tenant-selected ontology",
            },
            &galadril_registry::authoring::AuthoringCommand::BindOntology {
                block_id: block.into(),
                ontology_id: ontology.into(),
            },
        )
        .await?;
        Ok(saved.head_revision_id)
    }

    async fn list_ontology_bindings(
        &self,
        tenant: &str,
        pipeline_id: Option<&str>,
        limit: usize,
    ) -> Result<Vec<PipelineOntologyBinding>> {
        Ok(self
            .client
            .clone()
            .list_bindings(proto::ListBindingsRequest {
                tenant_id: tenant.into(),
                pipeline_id: pipeline_id.map(str::to_owned),
                revision_id: None,
                limit: u32::try_from(limit.min(HARD_LIMIT))?,
            })
            .await
            .map_err(Self::request_error)?
            .into_inner()
            .bindings
            .into_iter()
            .map(|binding| PipelineOntologyBinding {
                pipeline_id: binding.pipeline_id,
                block_id: binding.block_id,
                ontology_id: binding.ontology_id,
                generation: binding.generation,
                source_revision: binding.source_revision,
                symbols: binding.symbols,
                updated_at_ms: binding.updated_at_ms,
            })
            .collect())
    }

    async fn list_pipeline_executions(
        &self,
        tenant: &str,
        pipeline_id: Option<&str>,
        limit: usize,
    ) -> Result<Vec<PipelineExecution>> {
        let mut tx = self.database.tenant(tenant).await?;
        // A runtime coordinate carries an immutable revision. Authorization
        // and navigation use the authored pipeline ID, which spans revisions.
        // Keep revision-scoped responses metadata-only until the caller can
        // present a live GOL disclosure decision. Preserve existing bare-ID
        // responses for pre-publication execution rows.
        let rows = sqlx::query(
            r#"
            SELECT idempotency_key, command_id, correlation_id,
                   authoring.pipeline_id, step, status, attempt,
                   lease_expires_at,
                   CASE WHEN coordinate.parts IS NULL THEN result END AS result,
                   CASE WHEN coordinate.parts IS NULL THEN error END AS error,
                   created_at, updated_at
            FROM public.pipeline_executions
            CROSS JOIN LATERAL (VALUES (
                regexp_match(pipeline COLLATE "C",
                    '^([A-Za-z0-9_-]{1,64})/([A-Za-z0-9_-]{1,128})/([A-Za-z0-9_-]{20,128})$')
            )) AS coordinate(parts)
            CROSS JOIN LATERAL (VALUES (
                CASE
                    WHEN coordinate.parts[1] = tenant_id
                         AND (publication_revision IS NULL
                              OR publication_revision = coordinate.parts[3])
                        THEN coordinate.parts[2]
                    WHEN publication_revision IS NULL
                         AND pipeline COLLATE "C" ~ '^[A-Za-z0-9_-]{1,128}$'
                        THEN pipeline
                END
            )) AS authoring(pipeline_id)
            WHERE tenant_id = $1
              AND authoring.pipeline_id IS NOT NULL
              AND ($2::text IS NULL OR authoring.pipeline_id = $2)
            ORDER BY updated_at DESC, idempotency_key DESC
            LIMIT $3
            "#,
        )
        .bind(tenant)
        .bind(pipeline_id)
        .bind(i64::try_from(limit.clamp(1, HARD_LIMIT))?)
        .fetch_all(&mut *tx)
        .await
        .context("Failed to list pipeline execution audit records")?;
        tx.commit()
            .await
            .context("Failed to commit pipeline execution audit read")?;
        let mut executions = Vec::with_capacity(rows.len());
        for row in rows {
            let lease_expires_at: sqlx::types::time::OffsetDateTime =
                row.try_get("lease_expires_at")?;
            let created_at: sqlx::types::time::OffsetDateTime =
                row.try_get("created_at")?;
            let updated_at: sqlx::types::time::OffsetDateTime =
                row.try_get("updated_at")?;
            executions.push(PipelineExecution {
                idempotency_key: row.try_get("idempotency_key")?,
                command_id: row.try_get("command_id")?,
                correlation_id: row.try_get("correlation_id")?,
                pipeline_id: row.try_get("pipeline_id")?,
                step: row.try_get("step")?,
                status: row.try_get("status")?,
                attempt: row.try_get("attempt")?,
                lease_expires_at_ms: Self::to_ms(lease_expires_at),
                result: row.try_get("result")?,
                error: row.try_get("error")?,
                created_at_ms: Self::to_ms(created_at),
                updated_at_ms: Self::to_ms(updated_at),
            });
        }
        Ok(executions)
    }
}

use crate::application::ports::models::{ModelRegistry, ProfileView};

fn profile_view(
    tenant: Option<&str>,
    response: proto::ModelProfileView,
) -> Result<ProfileView> {
    anyhow::ensure!(
        response.platform == tenant.is_none() &&
            response.tenant_id == tenant.unwrap_or_default(),
        "Mismatched model owner"
    );
    let profile = (!response.profile_json.is_empty())
        .then(|| {
            serde_json::from_slice::<ModelProfile>(&response.profile_json)
        })
        .transpose()?;
    anyhow::ensure!(
        galadril_registry::storage::valid_revision(&response.revision) ||
            (tenant.is_none() &&
                response.revision.is_empty() &&
                profile.is_none()),
        "Invalid model revision"
    );
    Ok(ProfileView {
        revision: (!response.revision.is_empty()).then_some(response.revision),
        profile,
    })
}

#[async_trait::async_trait]
impl ModelRegistry for RegistryStore {
    async fn profile(&self, tenant: Option<&str>) -> Result<ProfileView> {
        let view = self
            .client
            .clone()
            .get_model_profile(proto::GetModelProfileRequest {
                tenant_id: tenant.unwrap_or_default().into(),
                platform: tenant.is_none(),
            })
            .await?
            .into_inner();
        profile_view(tenant, view)
    }

    async fn save(
        &self,
        tenant: Option<&str>,
        author: &str,
        profile: ModelProfile,
        expected: Option<String>,
    ) -> Result<ProfileView> {
        let writer = if profile.has_local_deployments() {
            &self.model_writer
        } else {
            &self.client
        };
        let view = writer
            .clone()
            .put_model_profile(proto::PutModelProfileRequest {
                tenant_id: tenant.unwrap_or_default().into(),
                platform: tenant.is_none(),
                author: author.to_owned(),
                profile_json: serde_json::to_vec(&profile)?,
                expected_revision: expected,
            })
            .await?
            .into_inner();
        profile_view(tenant, view)
    }

    async fn resolve(
        &self,
        tenant: &str,
        capability: Capability,
        slot: &str,
    ) -> Result<ModelPlan> {
        self.client.model_plan(tenant, capability, slot).await
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn pipeline_execution_listing_projects_only_valid_author_ids()
    -> Result<()> {
        use galadril_registry::grpc::registry_client;
        use testcontainers_modules::postgres::Postgres;
        use testcontainers_modules::testcontainers::ImageExt as _;
        use testcontainers_modules::testcontainers::runners::AsyncRunner as _;

        const ROLE: &str = "
            CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS
                PASSWORD 'galadril_app';
            GRANT USAGE, CREATE ON SCHEMA public TO galadril_app;
        ";
        const MIGRATION: &str = include_str!(
            "../../../../../platform/vision/src/galadril_vision/connectors/postgres/sql/005_execution_lease_fence.sql"
        );
        const REV_A: &str = "revision-00000000001";
        const REV_B: &str = "revision-00000000002";
        let container = Postgres::default()
            .with_init_sql(ROLE.as_bytes().to_vec())
            .with_tag("18.6-alpine")
            .start()
            .await?;
        let host = container.get_host().await?;
        let port = container.get_host_port_ipv4(5432).await?;
        let admin = sqlx::PgPool::connect(&format!(
            "postgres://postgres:postgres@{host}:{port}/postgres"
        ))
        .await?;
        sqlx::raw_sql(MIGRATION).execute(&admin).await?;

        let database = Database::connect(&format!(
            "postgres://galadril_app:galadril_app@{host}:{port}/postgres"
        ))
        .await?;
        let cases = [
            ("legacy", "tenant_a", "mail_import".into(), None),
            (
                "native-a",
                "tenant_a",
                format!("tenant_a/mail_import/{REV_A}"),
                Some(REV_A),
            ),
            (
                "native-b",
                "tenant_a",
                format!("tenant_a/mail_import/{REV_B}"),
                Some(REV_B),
            ),
            (
                "prefix-collision",
                "tenant_a",
                format!("tenant_a/mail_import_backfill/{REV_B}"),
                Some(REV_B),
            ),
            (
                "foreign-claim",
                "tenant_a",
                format!("tenant_b/mail_import/{REV_B}"),
                Some(REV_B),
            ),
            (
                "foreign-legacy-claim",
                "tenant_a",
                format!("tenant_b/mail_import/{REV_B}"),
                None,
            ),
            (
                "foreign-tenant",
                "tenant_b",
                format!("tenant_b/mail_import/{REV_B}"),
                Some(REV_B),
            ),
            (
                "wrong-revision",
                "tenant_a",
                format!("tenant_a/mail_import/{REV_A}"),
                Some(REV_B),
            ),
            (
                "nested",
                "tenant_a",
                format!("tenant_a/mail_import/{REV_B}/other"),
                Some(REV_B),
            ),
            (
                "short-revision",
                "tenant_a",
                "tenant_a/mail_import/short".into(),
                Some("short"),
            ),
            (
                "legacy-scoped",
                "tenant_a",
                format!("tenant_a/mail_import/{REV_B}"),
                None,
            ),
        ];
        for (key, tenant, coordinate, revision) in cases {
            let mut tx = database.tenant(tenant).await?;
            sqlx::query(
                "INSERT INTO public.pipeline_executions (
                    idempotency_key, command_id, correlation_id, tenant_id,
                    pipeline, publication_revision, step, status, attempt,
                    lease_expires_at, updated_at, result, error
                ) VALUES ($1, $1, $1, $2, $3, $4, 'test', 'completed', 0,
                          now(), '2026-01-01'::timestamptz,
                          '{\"private\":\"synthetic\"}'::jsonb, 'synthetic error')",
            )
            .bind(key)
            .bind(tenant)
            .bind(coordinate)
            .bind(revision)
            .execute(&mut *tx)
            .await?;
            tx.commit().await?;
        }

        let unscoped_rows: i64 = sqlx::query_scalar(
            "SELECT count(*) FROM public.pipeline_executions",
        )
        .fetch_one(database.system())
        .await?;
        assert_eq!(unscoped_rows, 0, "RLS must fail closed without a tenant");

        let store = RegistryStore::new(
            registry_client("http://127.0.0.1:1")?,
            database,
        );
        let selected = store
            .list_pipeline_executions("tenant_a", Some("mail_import"), 4)
            .await?;
        assert_eq!(
            selected
                .iter()
                .map(|row| (
                    row.idempotency_key.as_str(),
                    row.pipeline_id.as_str()
                ))
                .collect::<Vec<_>>(),
            [
                ("native-b", "mail_import"),
                ("native-a", "mail_import"),
                ("legacy-scoped", "mail_import"),
                ("legacy", "mail_import"),
            ],
        );

        for execution in &selected {
            if execution.idempotency_key == "legacy" {
                assert_eq!(
                    execution.result.as_ref(),
                    Some(&serde_json::json!({"private": "synthetic"})),
                );
                assert_eq!(
                    execution.error.as_deref(),
                    Some("synthetic error")
                );
            } else {
                assert!(execution.result.is_none());
                assert!(execution.error.is_none());
            }
        }

        let catalog =
            store.list_pipeline_executions("tenant_a", None, 10).await?;
        assert_eq!(
            catalog
                .iter()
                .map(|row| (
                    row.idempotency_key.as_str(),
                    row.pipeline_id.as_str()
                ))
                .collect::<Vec<_>>(),
            [
                ("prefix-collision", "mail_import_backfill"),
                ("native-b", "mail_import"),
                ("native-a", "mail_import"),
                ("legacy-scoped", "mail_import"),
                ("legacy", "mail_import"),
            ],
        );

        let other_tenant = store
            .list_pipeline_executions("tenant_b", Some("mail_import"), 10)
            .await?;
        assert_eq!(
            other_tenant
                .iter()
                .map(|row| row.idempotency_key.as_str())
                .collect::<Vec<_>>(),
            ["foreign-tenant"],
        );
        assert!(
            store
                .list_pipeline_executions("tenant_a", Some("mail%"), 10)
                .await?
                .is_empty()
        );
        Ok(())
    }

    #[test]
    fn pipeline_conversion_preserves_opaque_registry_revisions() -> Result<()>
    {
        let pipeline = RegistryStore::pipeline(proto::Pipeline {
            authoring_json: Vec::new(),
            previous_revision_id: None,
            pipeline_id: "daily".to_owned(),
            name: "Daily".to_owned(),
            owner_id: "alice".to_owned(),
            head_revision_id: "opaque-revision-id".to_owned(),
            published_revision_id: Some("published-commit".to_owned()),
            definition_json: serde_json::to_vec(&serde_json::json!({}))?,
            author_id: "alice".to_owned(),
            message: "Edit".to_owned(),
            created_at_ms: 1,
            updated_at_ms: 2,
            deleted_at_ms: None,
        })?;
        assert_eq!(pipeline.head_revision_id, "opaque-revision-id");
        assert_eq!(
            pipeline.published_revision_id.as_deref(),
            Some("published-commit")
        );
        Ok(())
    }
}
