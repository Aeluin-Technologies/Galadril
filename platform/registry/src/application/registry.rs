//! Registry use cases over immutable tenant revisions.

use anyhow::{Context, Result, ensure};
use chrono::Utc;
use serde_json::Value;

use crate::application::ports::revision::{
    RevisionStore, Snapshot, TenantPage, validate_discovery_page,
};
use crate::domain::activation::{
    CapabilityActivations, PipelineReleaseRetired,
};
use crate::domain::capabilities::{ExecutableCapabilityCatalog, SourcePins};
use crate::domain::embedding::{EmbeddingCatalog, EmbeddingProfile};
use crate::domain::identity::{
    valid_revision, valid_tenant, validate_identity,
};
use crate::domain::ingestion::PublishedIngestion;
use crate::domain::resource_capability::RESOURCE_RESOLVER_FIELD;
use crate::domain::semantics::{
    PipelineBinding, validate_pipeline, validate_pipeline_structure,
};
use crate::domain::state::{PipelineRecord, TenantState};

const MAX_TENANT_VALIDATIONS: usize = 100;
const MAX_PROJECTED_SOURCE_SCHEMA_BYTES: usize = 1024 * 1024;

pub(crate) struct EmbeddingSelection {
    pub(crate) profiles: Vec<EmbeddingProfile>,
    pub(crate) operator_catalog: bool,
}

#[derive(Clone, Copy, PartialEq, Eq)]
pub(crate) enum PipelineValidation {
    Draft,
    Release,
    Runtime,
}

/// The compiled root and the remaining state of the exact tenant revision
/// from which it was compiled. Only live deployment admission constructs it.
pub(crate) struct AdmittedPipeline<'a> {
    pub(crate) record: PipelineRecord,
    tenant: &'a str,
    pipeline: &'a str,
    pinned: Snapshot,
}

impl<'a> AdmittedPipeline<'a> {
    pub(crate) fn into_parts(
        self,
    ) -> (&'a str, &'a str, PipelineRecord, Snapshot) {
        (self.tenant, self.pipeline, self.record, self.pinned)
    }
}

pub(crate) struct CompilationInput<'a> {
    pub(crate) definition: &'a Value,
    pub(crate) source_pins: &'a SourcePins,
    pub(crate) activation_epochs: &'a CapabilityActivations,
}

impl<'a> CompilationInput<'a> {
    pub(crate) fn from_record(
        record: &'a PipelineRecord,
        state: &'a TenantState,
    ) -> Self {
        Self {
            definition: &record.definition,
            source_pins: &record.source_pins,
            activation_epochs: &state.capability_activations,
        }
    }
}

#[derive(Debug)]
/// Tenant projection whose revision is resolved entirely by Registry.
pub struct TenantView {
    /// Validated tenant identity.
    pub tenant_id: String,
    /// Immutable current lakeFS head.
    pub head_revision_id: String,
}

#[derive(Debug)]
/// Pipeline record paired with the lakeFS revision that produced the view.
pub struct PipelineView {
    /// Immutable revision or current branch head used for the view.
    pub head_revision_id: String,
    /// Validated pipeline projection.
    pub record: PipelineRecord,
}

/// Input for optimistic pipeline creation or replacement.
pub struct PutPipeline<'a> {
    /// Gateway-authorized tenant identity.
    pub tenant_id: &'a str,
    /// Stable tenant-local pipeline identity.
    pub pipeline_id: &'a str,
    /// Human-readable pipeline name.
    pub name: &'a str,
    /// Gateway-authorized owner identity.
    pub owner_id: &'a str,
    /// Candidate pipeline configuration document.
    pub definition: Value,
    /// Gateway-authenticated author identity.
    pub author: &'a str,
    /// Author-supplied revision message.
    pub message: &'a str,
    /// Required branch head for updates.
    pub expected_revision_id: Option<&'a str>,
    /// Whether an existing pipeline must make the operation fail.
    pub create_only: bool,
}

/// Registry use cases over a versioned tenant storage boundary.
pub struct Registry<S> {
    pub(crate) store: S,
    pub(crate) executable_capabilities: ExecutableCapabilityCatalog,
    embedding_catalog: EmbeddingCatalog,
    pub(crate) model_artifacts:
        Option<std::sync::Arc<dyn super::ports::models::ModelArtifacts>>,
    pub(crate) tenant_artifact_write: tokio::sync::Mutex<()>,
    pub(crate) gol: Option<crate::application::gol::GolPublicationConfig>,
    pub(crate) gol_locks: [tokio::sync::Mutex<()>; 64],
    pub(crate) archive_import_slots: std::sync::Arc<tokio::sync::Semaphore>,
}

impl<S> Registry<S>
where
    S: RevisionStore,
{
    /// Creates a Registry using the supplied versioned storage boundary.
    pub fn new(store: S) -> Self {
        Self {
            store,
            executable_capabilities: ExecutableCapabilityCatalog::default(),
            embedding_catalog: EmbeddingCatalog::default(),
            model_artifacts: None,
            tenant_artifact_write: tokio::sync::Mutex::new(()),
            gol: None,
            gol_locks: std::array::from_fn(|_| tokio::sync::Mutex::new(())),
            archive_import_slots: std::sync::Arc::new(
                tokio::sync::Semaphore::new(4),
            ),
        }
    }

    /// Installs the immutable deployment selection, separate from plugin
    /// metadata.
    #[must_use]
    pub fn with_embedding_catalog(
        mut self,
        catalog: EmbeddingCatalog,
    ) -> Self {
        self.embedding_catalog = catalog;
        self
    }

    /// Operator approvals are eligible only before any model configuration.
    pub(crate) async fn embedding_profiles(
        &self,
        tenant: &str,
    ) -> Result<EmbeddingSelection> {
        ensure!(valid_tenant(tenant), "Invalid embedding tenant");
        if !self.store.tenant_exists(tenant).await? {
            return Ok(EmbeddingSelection {
                profiles: Vec::new(),
                operator_catalog: false,
            });
        }
        let (_, local) = self.model_profile(Some(tenant)).await?;
        let mut selection = Vec::new();
        if let Some(profile) = &local {
            selection = profile.spaces(true)?;
        }
        let platform = if local.as_ref().is_some_and(
            crate::domain::models::ModelProfile::has_embedding_default,
        ) {
            None
        } else {
            self.model_profile(None).await?.1
        };
        if let Some(platform) = &platform {
            ensure!(
                platform.valid_platform_bindings(),
                "Invalid platform model profile"
            );
            for space in platform.spaces(true)? {
                if !selection.contains(&space) {
                    selection.push(space);
                }
            }
        }
        let legacy = local.is_none() && platform.is_none();
        if legacy {
            selection
                .extend_from_slice(self.embedding_catalog.for_tenant(tenant));
        }
        EmbeddingCatalog::validate_selection(&selection)?;
        Ok(EmbeddingSelection {
            operator_catalog: legacy && !selection.is_empty(),
            profiles: selection,
        })
    }

    /// Installs executable approvals supplied by the deployment host.
    #[must_use]
    pub fn with_executable_capability_catalog(
        mut self,
        catalog: ExecutableCapabilityCatalog,
    ) -> Self {
        self.executable_capabilities = catalog;
        self
    }

    /// Enumerates initialized tenants for authenticated runtime discovery.
    ///
    /// # Errors
    ///
    /// Returns an error if `limit` is outside `1..=100`, the optional cursor
    /// is malformed, or storage cannot enumerate tenant markers.
    pub async fn list_tenants(
        &self,
        limit: u32,
        page_token: Option<&str>,
    ) -> Result<TenantPage> {
        validate_discovery_page(limit, page_token)?;
        self.store.list_tenants(limit, page_token).await
    }

    /// Validates a bounded tenant set by checking physical S3 markers.
    ///
    /// # Errors
    ///
    /// Returns an error for an empty list, more than 100 entries, an invalid
    /// tenant ID, or a marker lookup failure. An absent marker yields `false`
    /// at the corresponding input position.
    pub async fn validate_tenants(
        &self,
        tenant_ids: &[String],
    ) -> Result<Vec<bool>> {
        ensure!(
            !tenant_ids.is_empty() &&
                tenant_ids.len() <= MAX_TENANT_VALIDATIONS,
            "tenant validation list must contain 1 to 100 entries"
        );
        let mut results = Vec::with_capacity(tenant_ids.len());
        for tenant_id in tenant_ids {
            ensure!(valid_tenant(tenant_id), "invalid tenant ID");
            results.push(self.store.tenant_exists(tenant_id).await?);
        }
        Ok(results)
    }

    /// Reads one existing tenant without creating storage as a side effect.
    ///
    /// # Errors
    ///
    /// Returns an error if the tenant ID is invalid, the tenant is absent, or
    /// storage cannot load its current branch snapshot.
    pub async fn tenant(&self, tenant_id: &str) -> Result<TenantView> {
        ensure!(valid_tenant(tenant_id), "invalid tenant ID");
        let snapshot = self.store.load(tenant_id, None).await?;
        Ok(TenantView {
            tenant_id: tenant_id.to_owned(),
            head_revision_id: snapshot.revision_id,
        })
    }

    /// Idempotently initializes one tenant in S3 and lakeFS.
    ///
    /// # Errors
    ///
    /// Returns an error if the tenant ID is invalid or storage cannot
    /// initialize or read the tenant's marker, repository, or branch head.
    pub async fn put_tenant(&self, tenant_id: &str) -> Result<TenantView> {
        ensure!(valid_tenant(tenant_id), "invalid tenant ID");
        let snapshot = self.store.ensure_tenant(tenant_id).await?;
        Ok(TenantView {
            tenant_id: tenant_id.to_owned(),
            head_revision_id: snapshot.revision_id,
        })
    }

    /// Permanently purges all Registry persistence for one tenant.
    ///
    /// # Errors
    ///
    /// Returns an error if the tenant ID is invalid, the confirmation differs,
    /// or storage cannot complete the purge. A storage error can occur after
    /// some tenant data has already been removed.
    pub async fn delete_tenant(
        &self,
        tenant_id: &str,
        confirmation_tenant_id: &str,
    ) -> Result<()> {
        ensure!(valid_tenant(tenant_id), "invalid tenant ID");
        ensure!(
            tenant_id == confirmation_tenant_id,
            "tenant purge confirmation mismatch"
        );
        let _admission = self
            .model_artifacts
            .as_ref()
            .map(|_| self.tenant_artifact_write.try_lock())
            .transpose()
            .context("Tenant model import active")?;
        if let Some(artifacts) = &self.model_artifacts {
            ensure!(
                self.store.tenant_exists(tenant_id).await?,
                "Tenant unavailable"
            );
            artifacts.purge(tenant_id).await.map_err(|_| {
                anyhow::anyhow!("Model artifact erasure failed")
            })?;
        }
        self.store.delete_tenant(tenant_id).await
    }

    /// Validates and commits a pipeline under optimistic concurrency.
    /// Existing managed pipelines must use the authoring commands.
    ///
    /// # Errors
    ///
    /// Returns an error for invalid identities or metadata, a create/update
    /// mismatch, a missing or stale required revision, an invalid graph or
    /// composition, or a storage initialization, read, or commit failure.
    pub async fn put_pipeline(
        &self,
        mut input: PutPipeline<'_>,
    ) -> Result<PipelineView> {
        validate_identity(input.tenant_id, input.pipeline_id)?;
        ensure!(!input.name.is_empty(), "pipeline name is required");
        ensure!(!input.owner_id.is_empty(), "pipeline owner is required");
        ensure!(!input.author.is_empty(), "pipeline author is required");
        ensure!(!input.message.is_empty(), "pipeline message is required");
        self.store.ensure_tenant(input.tenant_id).await?;
        let snapshot = self.store.load(input.tenant_id, None).await?;
        let mut state = snapshot.state;
        let existing = state.pipelines.remove(input.pipeline_id);
        ensure!(
            !input.create_only || existing.is_none(),
            "pipeline already exists"
        );
        ensure!(
            input.create_only || existing.is_some(),
            "pipeline unavailable"
        );
        if let Some(expected) = input.expected_revision_id {
            ensure!(valid_revision(expected), "invalid expected revision ID");
            ensure!(snapshot.revision_id == expected, "pipeline head changed");
        } else {
            ensure!(input.create_only, "expected revision ID is required");
        }
        ensure!(
            !existing
                .as_ref()
                .is_some_and(|record| record.authoring.enabled),
            "managed pipeline requires explicit authoring commands"
        );
        validate_pipeline_structure(&input.definition)?;
        self.executable_capabilities
            .for_tenant(input.tenant_id)
            .materialize(&mut input.definition)?;
        let source_pins = self
            .executable_capabilities
            .for_tenant(input.tenant_id)
            .source_pins(&input.definition)?;
        self.compile_composition(
            input.tenant_id,
            input.pipeline_id,
            &snapshot.revision_id,
            CompilationInput {
                definition: &input.definition,
                source_pins: &source_pins,
                activation_epochs: &state.capability_activations,
            },
            PipelineValidation::Draft,
        )
        .await?;

        let now = Utc::now().timestamp_millis();
        let created_at_ms =
            existing.as_ref().map_or(now, |record| record.created_at_ms);
        let previous_revision_id =
            existing.as_ref().map(|_| snapshot.revision_id.clone());
        let published_revision_id =
            existing.and_then(|record| record.published_revision_id);
        let record = PipelineRecord {
            authoring: Default::default(),
            previous_revision_id,
            pipeline_id: input.pipeline_id.to_owned(),
            name: input.name.to_owned(),
            owner_id: input.owner_id.to_owned(),
            published_revision_id,
            definition: input.definition,
            source_pins,
            author_id: input.author.to_owned(),
            message: input.message.to_owned(),
            created_at_ms,
            updated_at_ms: now,
            deleted_at_ms: None,
        };
        state.pipelines.insert(input.pipeline_id.to_owned(), record);
        let revision = self
            .store
            .commit(
                input.tenant_id,
                &snapshot.revision_id,
                &state,
                input.author,
                input.message,
            )
            .await?;
        let record = state
            .pipelines
            .remove(input.pipeline_id)
            .context("committed pipeline missing from state")?;
        Ok(PipelineView {
            head_revision_id: revision,
            record,
        })
    }

    /// Loads one current non-deleted pipeline.
    ///
    /// # Errors
    ///
    /// Returns an error for invalid identities, an absent or deleted
    /// pipeline, or a failure to load the tenant's current snapshot.
    pub async fn current_pipeline(
        &self,
        tenant_id: &str,
        pipeline_id: &str,
    ) -> Result<PipelineView> {
        validate_identity(tenant_id, pipeline_id)?;
        let snapshot = self.store.load(tenant_id, None).await?;
        pipeline_from_snapshot(snapshot, pipeline_id)
    }

    /// Reads authored references without exposing compiled dependency
    /// contents.
    ///
    /// # Errors
    ///
    /// Returns an error for invalid identities or revision, an unreadable
    /// snapshot, or a pipeline absent or deleted at the requested revision.
    pub async fn pipeline_revision(
        &self,
        tenant_id: &str,
        pipeline_id: &str,
        revision_id: &str,
    ) -> Result<PipelineView> {
        validate_identity(tenant_id, pipeline_id)?;
        ensure!(valid_revision(revision_id), "invalid revision ID");
        let snapshot = self.store.load(tenant_id, Some(revision_id)).await?;
        pipeline_from_snapshot(snapshot, pipeline_id)
    }

    /// Lists current non-deleted pipelines at one tenant branch head.
    /// The result count is capped at 100.
    ///
    /// # Errors
    ///
    /// Returns an error if the tenant ID is invalid or its current snapshot
    /// cannot be loaded.
    pub async fn list_pipelines(
        &self,
        tenant_id: &str,
        limit: usize,
    ) -> Result<Vec<PipelineView>> {
        ensure!(valid_tenant(tenant_id), "invalid tenant ID");
        let snapshot = self.store.load(tenant_id, None).await?;
        Ok(snapshot
            .state
            .pipelines
            .into_values()
            .filter(|pipeline| pipeline.deleted_at_ms.is_none())
            .take(limit.min(100))
            .map(|record| PipelineView {
                head_revision_id: snapshot.revision_id.clone(),
                record,
            })
            .collect())
    }

    /// Publishes a validated immutable pipeline revision for execution.
    /// Managed pipelines must use explicit approval and deployment.
    ///
    /// # Errors
    ///
    /// Returns an error for invalid identities or revision, an unavailable or
    /// managed pipeline, invalid bindings or composition, a changed tenant
    /// head, or a storage read or commit failure.
    pub async fn publish_pipeline(
        &self,
        tenant_id: &str,
        pipeline_id: &str,
        revision_id: &str,
    ) -> Result<PipelineView> {
        validate_identity(tenant_id, pipeline_id)?;
        ensure!(valid_revision(revision_id), "invalid revision ID");
        let pinned = self.store.load(tenant_id, Some(revision_id)).await?;
        let candidate = pinned
            .state
            .pipelines
            .get(pipeline_id)
            .filter(|pipeline| pipeline.deleted_at_ms.is_none())
            .context("pipeline unavailable at revision")?;
        ensure!(
            !candidate.authoring.enabled,
            "managed pipeline requires explicit approval and deployment"
        );
        self.validate_pipeline_bindings(
            tenant_id,
            &pinned.state,
            pipeline_id,
            &candidate.definition,
            PipelineValidation::Release,
        )
        .await?;
        self.compile_composition(
            tenant_id,
            pipeline_id,
            revision_id,
            CompilationInput::from_record(candidate, &pinned.state),
            PipelineValidation::Release,
        )
        .await?;

        let current = self.store.load(tenant_id, None).await?;
        ensure!(current.revision_id == revision_id, "pipeline head changed");
        let mut state = current.state;
        {
            let pipeline = state
                .pipelines
                .get_mut(pipeline_id)
                .context("pipeline unavailable")?;
            pipeline.published_revision_id = Some(revision_id.to_owned());
            pipeline.previous_revision_id = Some(current.revision_id.clone());
            pipeline.updated_at_ms = Utc::now().timestamp_millis();
        }
        let author = state
            .pipelines
            .get(pipeline_id)
            .context("pipeline unavailable")?
            .author_id
            .as_str();
        let head = self
            .store
            .commit(tenant_id, revision_id, &state, author, "Publish pipeline")
            .await?;
        let record = state
            .pipelines
            .remove(pipeline_id)
            .context("committed pipeline missing from state")?;
        Ok(PipelineView {
            head_revision_id: head,
            record,
        })
    }

    /// Soft-deletes a pipeline and clears its production pointer.
    /// Its current ontology bindings are removed in the same commit.
    ///
    /// # Errors
    ///
    /// Returns an error for invalid identities, an absent pipeline, a stale
    /// expected tenant head, or a storage read or commit failure.
    pub async fn delete_pipeline(
        &self,
        tenant_id: &str,
        pipeline_id: &str,
        expected_revision_id: &str,
    ) -> Result<String> {
        validate_identity(tenant_id, pipeline_id)?;
        let snapshot = self.store.load(tenant_id, None).await?;
        ensure!(
            snapshot.revision_id == expected_revision_id,
            "pipeline head changed"
        );
        let mut state = snapshot.state;
        let pipeline = state
            .pipelines
            .get_mut(pipeline_id)
            .context("pipeline unavailable")?;
        pipeline.deleted_at_ms = Some(Utc::now().timestamp_millis());
        pipeline.published_revision_id = None;
        state
            .bindings
            .retain(|_, binding| binding.pipeline_id != pipeline_id);
        self.store
            .commit(
                tenant_id,
                expected_revision_id,
                &state,
                "registry",
                "Delete pipeline",
            )
            .await
    }

    /// Admits a root pipeline only at its current deployed revision.
    ///
    /// # Errors
    ///
    /// Returns an error for invalid identities or revision, an absent or
    /// deleted deployment, a revision that is no longer deployed, or a
    /// storage or compilation failure for the pinned graph.
    pub async fn runtime_pipeline(
        &self,
        tenant_id: &str,
        pipeline_id: &str,
        revision_id: &str,
    ) -> Result<PipelineRecord> {
        Ok(self
            .admit_pipeline(tenant_id, pipeline_id, revision_id)
            .await?
            .record)
    }

    pub(crate) async fn admit_pipeline<'a>(
        &self,
        tenant_id: &'a str,
        pipeline_id: &'a str,
        revision_id: &str,
    ) -> Result<AdmittedPipeline<'a>> {
        validate_identity(tenant_id, pipeline_id)?;
        ensure!(valid_revision(revision_id), "invalid revision ID");
        let current = self.store.load(tenant_id, None).await?;
        let deployed =
            current
                .state
                .pipelines
                .get(pipeline_id)
                .is_some_and(|record| {
                    record.deleted_at_ms.is_none() &&
                        record.published_revision_id.as_deref() ==
                            Some(revision_id)
                });
        if !deployed {
            tracing::debug!(
                event.name = "registry.pipeline.deployment_unavailable"
            );
            anyhow::bail!("pipeline deployment unavailable");
        }
        drop(current);
        let (record, pinned) = self
            .compile_pinned(
                tenant_id,
                pipeline_id,
                revision_id,
                PipelineValidation::Runtime,
            )
            .await?;
        Ok(AdmittedPipeline {
            record,
            tenant: tenant_id,
            pipeline: pipeline_id,
            pinned,
        })
    }

    /// Compiles a revision selected by a deployment snapshot or a release
    /// check.
    pub(crate) async fn compile_pipeline_revision(
        &self,
        tenant_id: &str,
        pipeline_id: &str,
        revision_id: &str,
        validation: PipelineValidation,
    ) -> Result<PipelineRecord> {
        let (record, _) = self
            .compile_pinned(tenant_id, pipeline_id, revision_id, validation)
            .await?;
        Ok(record)
    }

    async fn compile_pinned(
        &self,
        tenant_id: &str,
        pipeline_id: &str,
        revision_id: &str,
        validation: PipelineValidation,
    ) -> Result<(PipelineRecord, Snapshot)> {
        let mut snapshot =
            self.store.load(tenant_id, Some(revision_id)).await?;
        ensure!(
            snapshot.revision_id == revision_id,
            "unexpected pipeline revision"
        );
        let mut record = snapshot
            .state
            .pipelines
            .remove(pipeline_id)
            .filter(|pipeline| pipeline.deleted_at_ms.is_none())
            .context("pipeline unavailable at revision")?;
        self.validate_pipeline_bindings(
            tenant_id,
            &snapshot.state,
            pipeline_id,
            &record.definition,
            validation,
        )
        .await?;
        record.definition = self
            .compile_composition(
                tenant_id,
                pipeline_id,
                revision_id,
                CompilationInput::from_record(&record, &snapshot.state),
                validation,
            )
            .await?;
        Ok((record, snapshot))
    }

    /// Loads each pinned dependency once; expansion still charges repeated
    /// uses.
    pub(crate) async fn compile_composition(
        &self,
        tenant_id: &str,
        pipeline_id: &str,
        revision_id: &str,
        input: CompilationInput<'_>,
        validation: PipelineValidation,
    ) -> Result<Value> {
        let CompilationInput {
            definition,
            source_pins,
            activation_epochs,
        } = input;
        let mut linked_activations = std::collections::BTreeMap::new();
        let mut pending = crate::domain::composition::references(definition)?;
        let mut definitions = std::collections::BTreeMap::new();
        let mut child_sources: std::collections::BTreeMap<
            _,
            std::collections::BTreeSet<String>,
        > = std::collections::BTreeMap::new();
        if validation != PipelineValidation::Draft {
            ensure!(
                self.executable_capabilities
                    .for_tenant(tenant_id)
                    .source_pins(definition)? ==
                    *source_pins,
                "Executable source release differs from the immutable revision"
            );
        }
        while let Some(reference) = pending.pop() {
            let key = (reference.pipeline_id, reference.revision_id);
            let receiving = reference.input_source;
            if let Some(selected) = child_sources.get(&key) {
                ensure!(
                    !selected.contains(&receiving),
                    "A pipeline transfer cannot replace executable source admission"
                );
            }
            if definitions.contains_key(&key) {
                continue;
            }
            ensure!(
                definitions.len() < crate::domain::composition::MAX_TRANSFERS,
                "Composition exceeds three pipeline transfers"
            );
            let (child_id, child_revision) = &key;
            let mut snapshot =
                self.store.load(tenant_id, Some(child_revision)).await?;
            let child = snapshot
                .state
                .pipelines
                .remove(child_id)
                .filter(|record| record.deleted_at_ms.is_none())
                .context("Referenced pipeline unavailable")?;
            let current_pins = self
                .executable_capabilities
                .for_tenant(tenant_id)
                .source_pins(&child.definition)?;
            ensure!(
                !current_pins.contains_key(&receiving),
                "A pipeline transfer cannot replace executable source admission"
            );
            if validation != PipelineValidation::Draft {
                ensure!(
                    current_pins == child.source_pins,
                    "Executable source release differs from the immutable revision"
                );
                self.validate_pipeline_bindings(
                    tenant_id,
                    &snapshot.state,
                    child_id,
                    &child.definition,
                    validation,
                )
                .await?;
                linked_activations
                    .entry(child_revision.clone())
                    .or_insert(snapshot.state.capability_activations);
            }
            pending.extend(crate::domain::composition::references(
                &child.definition,
            )?);
            child_sources.insert(
                key.clone(),
                current_pins
                    .into_keys()
                    .collect::<std::collections::BTreeSet<_>>(),
            );
            definitions.insert(key, child.definition);
        }
        let mut compiled = crate::domain::composition::compile(
            pipeline_id,
            revision_id,
            definition,
            &definitions,
        )?;
        let has_executable_binding = compiled
            .get("pipeline")
            .and_then(Value::as_array)
            .is_some_and(|steps| {
                steps.iter().any(|step| {
                    step.get("capability_binding")
                        .is_some_and(|binding| !binding.is_null()) ||
                        step.get(RESOURCE_RESOLVER_FIELD).is_some()
                })
            });
        if validation != PipelineValidation::Draft &&
            (has_executable_binding || !source_pins.is_empty())
        {
            let current = self.store.load(tenant_id, None).await?;
            self.executable_capabilities
                .for_tenant(tenant_id)
                .verify_activation(
                    &compiled,
                    activation_epochs,
                    &linked_activations,
                    &current.state.capability_activations,
                )?;
            let catalog = self.executable_capabilities.for_tenant(tenant_id);
            if compiled
                .get("pipeline")
                .and_then(Value::as_array)
                .is_some_and(|steps| {
                    steps
                        .iter()
                        .any(|step| catalog.composed_node(step).is_some())
                })
            {
                self.installed_composition(tenant_id, &current.state)
                    .await?
                    .seal_graph(&mut compiled, catalog)?;
            }
            let mut projected_bytes = 0usize;
            for source in compiled
                .get_mut("sources")
                .and_then(Value::as_array_mut)
                .into_iter()
                .flatten()
            {
                if let Some(approved) = self
                    .executable_capabilities
                    .for_tenant(tenant_id)
                    .source_selection(source)?
                {
                    let release = approved.source()?;
                    projected_bytes = projected_bytes
                        .saturating_add(release.avro_json().len());
                    ensure!(
                        projected_bytes <= MAX_PROJECTED_SOURCE_SCHEMA_BYTES,
                        "Compiled executable source schemas exceed byte limit"
                    );
                    release.compile_source(source)?;
                }
            }
        }
        Ok(compiled)
    }

    /// Resolves production pipelines to their immutable published revisions.
    ///
    /// Releases pinned to retired activation epochs are omitted from runtime
    /// discovery.
    ///
    /// # Errors
    ///
    /// Returns an error if the tenant ID is invalid, its head cannot be read,
    /// or any selected revision fails validation for another reason.
    pub async fn list_published_pipelines(
        &self,
        tenant_id: &str,
        limit: usize,
    ) -> Result<Vec<PipelineView>> {
        ensure!(valid_tenant(tenant_id), "invalid tenant ID");
        let current = self.store.load(tenant_id, None).await?;
        let limit = limit.min(100);
        let mut result =
            Vec::with_capacity(limit.min(current.state.pipelines.len()));
        let published =
            current
                .state
                .pipelines
                .into_values()
                .filter_map(|pipeline| {
                    pipeline
                        .published_revision_id
                        .map(|revision| (pipeline.pipeline_id, revision))
                });
        for (pipeline_id, revision) in published {
            if result.len() == limit {
                break;
            }
            let record = self
                .compile_pipeline_revision(
                    tenant_id,
                    &pipeline_id,
                    &revision,
                    PipelineValidation::Runtime,
                )
                .await;
            match record {
                Ok(record) => result.push(PipelineView {
                    head_revision_id: revision,
                    record,
                }),
                Err(error) if error.is::<PipelineReleaseRetired>() => {},
                Err(error) => return Err(error),
            }
        }
        Ok(result)
    }

    pub(crate) async fn validate_pipeline_bindings(
        &self,
        tenant: &str,
        state: &TenantState,
        pipeline_id: &str,
        definition: &Value,
        validation: PipelineValidation,
    ) -> Result<()> {
        validate_pipeline(definition, &bindings_for(state, pipeline_id))?;
        for route in PublishedIngestion::release_bindings(definition)? {
            let key = TenantState::binding_key(pipeline_id, &route.block_id);
            ensure!(
                state.bindings.get(&key).is_some_and(|pin| {
                    pin.pipeline_id == pipeline_id &&
                        pin.block_id == route.block_id &&
                        pin.ontology_id == route.contract.ontology_id &&
                        pin.symbols.contains(&route.contract.symbol_key)
                }),
                "Missing ingestion GOL binding"
            );
        }
        self.executable_capabilities
            .for_tenant(tenant)
            .validate(definition)?;
        let pins = state
            .bindings
            .values()
            .filter(|binding| binding.pipeline_id == pipeline_id);
        for step in definition
            .get("pipeline")
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
        {
            if step.get("model_requirement").is_some_and(|v| !v.is_null()) {
                let block = step
                    .get("step")
                    .and_then(Value::as_str)
                    .context("Missing model step")?;
                let selector = step
                    .pointer("/params/gol_transfer_symbol_key")
                    .and_then(Value::as_str)
                    .context("Missing model selector")?;
                let key = TenantState::binding_key(pipeline_id, block);
                ensure!(
                    state.bindings.get(&key).is_some_and(|binding| {
                        binding.pipeline_id == pipeline_id &&
                            binding.block_id == block &&
                            binding
                                .symbols
                                .iter()
                                .any(|symbol| symbol == selector)
                    }),
                    "unbound model selector"
                );
            }
            if step.pointer("/params/partition").is_some() {
                let block_id = step
                    .get("step")
                    .and_then(Value::as_str)
                    .context("missing partition step")?;
                let binding = state
                    .bindings
                    .get(&TenantState::binding_key(pipeline_id, block_id))
                    .filter(|pin| {
                        pin.pipeline_id == pipeline_id &&
                            pin.block_id == block_id
                    })
                    .context("missing partition binding")?;
                if step.pointer("/params/scenario").is_some() {
                    let sink = definition
                        .get("pipeline")
                        .and_then(Value::as_array)
                        .and_then(|steps| {
                            steps.iter().find(|node| {
                                node.get("type").and_then(Value::as_str) ==
                                    Some("sink")
                            })
                        })
                        .context("missing scenario sink")?;
                    let target = sink
                        .get("step")
                        .and_then(Value::as_str)
                        .context("missing scenario sink id")?;
                    let event = sink
                        .pointer("/params/gol_event_symbol_key")
                        .and_then(Value::as_str)
                        .context("missing scenario event")?;
                    let report = state
                        .bindings
                        .get(&TenantState::binding_key(pipeline_id, target))
                        .context("missing scenario binding")?;
                    ensure!(
                        report.pipeline_id == pipeline_id &&
                            report.block_id == target &&
                            report.ontology_id == binding.ontology_id &&
                            report.source_revision ==
                                binding.source_revision &&
                            report.generation == binding.generation &&
                            report.symbols.iter().any(|key| key == event),
                        "unbound scenario result"
                    );
                }
                for path in [
                    "/params/gol_symbol_key",
                    "/params/gol_transfer_symbol_key",
                ] {
                    ensure!(
                        step.pointer(path)
                            .and_then(Value::as_str)
                            .is_some_and(|key| binding
                                .symbols
                                .iter()
                                .any(|candidate| candidate == key)),
                        "unbound partition selector"
                    );
                }
            }
        }
        for binding in pins.clone() {
            ensure!(
                !binding.generation.is_empty() &&
                    !binding.source_revision.is_empty() &&
                    !binding.symbols.is_empty(),
                "unpublished GOL ontology dependency"
            );
        }
        if validation != PipelineValidation::Draft {
            self.check_composed_bindings(
                tenant,
                state,
                pipeline_id,
                definition,
            )
            .await?;
        }
        if validation == PipelineValidation::Release {
            self.check_active_gol_bindings(tenant, pins).await?;
            self.check_published_resource_resolvers(
                tenant,
                state,
                pipeline_id,
                definition,
            )
            .await?;
        }
        Ok(())
    }
}

fn pipeline_from_snapshot(
    snapshot: Snapshot,
    pipeline_id: &str,
) -> Result<PipelineView> {
    let mut state = snapshot.state;
    let record = state
        .pipelines
        .remove(pipeline_id)
        .filter(|pipeline| pipeline.deleted_at_ms.is_none())
        .context("pipeline unavailable")?;
    Ok(PipelineView {
        head_revision_id: snapshot.revision_id,
        record,
    })
}

fn bindings_for<'a>(
    state: &'a TenantState,
    pipeline_id: &str,
) -> Vec<PipelineBinding<'a>> {
    state
        .bindings
        .values()
        .filter(|binding| binding.pipeline_id == pipeline_id)
        .map(|binding| PipelineBinding {
            block_id: &binding.block_id,
            ontology_id: &binding.ontology_id,
        })
        .collect()
}
