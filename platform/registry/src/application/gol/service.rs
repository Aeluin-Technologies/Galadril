//! Registry-owned GOL sources and atomic activation of checked artifacts.

use std::collections::{BTreeMap, BTreeSet};

use anyhow::{Context, Result, ensure};
use chrono::Utc;
use galadril_ontology::archive::{
    ArchiveError, CompiledArchive, compile_archive,
};
use galadril_ontology::semantic::Environment;
use galadril_ontology::syntax::{Declaration, ImportKind, parse_source};
use galadril_ontology::{
    ExternalTypeRegistry, ModuleVersion, OntologyId, SymbolRef,
};
use sha2::{Digest, Sha256};

use super::contracts::{
    GolCompileApproval, GolDependency, GolDependencyPreview, GolPublication,
    GolPublicationConfig, GolSummary, GolValidation, GolWorkspace,
    SaveGolOntology,
};
use crate::application::ports::publication::{
    Generation, PublicationProvenance,
};
use crate::application::ports::revision::RevisionStore;
use crate::application::registry::Registry;
use crate::domain::gol::{
    GolDiagnostic, GolFile, GolSourceSave, analyze_files, plan_source_save,
    validate_files, validate_gol_identity,
};
use crate::domain::identity::{valid_revision, valid_tenant};
use crate::domain::ingestion::{DOCUMENT_ONTOLOGY, approved_document_digest};
use crate::domain::ontology_binding::OntologyBinding;
use crate::domain::state::{GolSourceRecord, TenantState};

const MAX_GOL_DEPENDENCIES: usize = 31;

struct CompilationSources {
    files: Vec<GolFile>,
    modules: BTreeSet<String>,
    dependencies: Vec<GolDependency>,
    required_owners: BTreeSet<String>,
    cyclic_publication: bool,
}

struct Prepared {
    cyclic_publication: bool,
    archive: CompiledArchive,
    dependencies: Vec<GolDependency>,
    candidates: Vec<SymbolRef>,
    modules: BTreeSet<ModuleVersion>,
}

impl<S: RevisionStore> Registry<S> {
    /// Enables publication with explicitly approved host configuration.
    #[must_use]
    pub fn with_gol(mut self, config: GolPublicationConfig) -> Self {
        self.gol = Some(config);
        self
    }

    /// Commits raw source files, retaining invalid drafts for correction.
    ///
    /// # Errors
    ///
    /// Returns an error for invalid identities, author, display name, source
    /// package, or plugin provenance. The save also fails on a missing or
    /// stale required revision, pending deletion, an incompatible plugin
    /// replacement, or a source storage or publication-manifest failure.
    #[tracing::instrument(skip_all, fields(operation = "gol.save"))]
    pub async fn save_gol_ontology(
        &self,
        input: SaveGolOntology<'_>,
    ) -> Result<GolWorkspace> {
        validate_gol_identity(input.tenant_id, input.ontology_id)?;
        let _mutation = self.gol_mutation(input.tenant_id).await?;
        ensure!(
            !input.display_name.trim().is_empty() &&
                input.display_name.len() <= 256,
            "invalid ontology display name"
        );
        ensure!(
            !input.author.is_empty() && input.author.len() <= 256,
            "invalid ontology author"
        );
        let source_digest = crate::domain::gol::source_digest(&input.files)?;
        if input.ontology_id == DOCUMENT_ONTOLOGY {
            ensure!(
                input.origin.is_none() &&
                    source_digest == approved_document_digest()?,
                "Unapproved ingestion package"
            );
        }
        if let Some(origin) = &input.origin {
            origin.validate()?;
        }
        self.store.ensure_tenant(input.tenant_id).await?;
        let snapshot = self.store.load(input.tenant_id, None).await?;
        let mut state = snapshot.state;
        let existing = state.ontologies.get(input.ontology_id);
        let GolSourceSave::Commit {
            display_name,
            package_source_digest,
        } = plan_source_save(
            existing,
            input.origin.as_ref(),
            &source_digest,
            input.display_name,
            input.expected_revision,
            &snapshot.revision_id,
        )?
        else {
            tracing::debug!(event.name = "registry.gol.install_reused");
            return self
                .gol_workspace(
                    input.tenant_id,
                    input.ontology_id,
                    Some(&snapshot.revision_id),
                )
                .await;
        };
        // A draft keeps the publication baseline the editor needs for its
        // next compare-and-swap. Read it before committing the draft.
        let (active_generation, active_source_revision) = match existing {
            Some(record) => {
                let summary = self
                    .gol_summary(
                        input.tenant_id,
                        &snapshot.revision_id,
                        record,
                    )
                    .await?;
                (summary.active_generation, summary.active_source_revision)
            },
            None => (None, None),
        };
        let now = Utc::now().timestamp_millis();
        let created_at_ms =
            existing.map_or(now, |record| record.created_at_ms);
        let origin = input
            .origin
            .or_else(|| existing.and_then(|record| record.origin.clone()));
        let mut files = input.files;
        files.sort_unstable_by(|left, right| left.path.cmp(&right.path));
        let (declared_modules, imports) = match source_imports(&files) {
            Ok((modules, imports)) => (modules, Some(imports)),
            Err(_diagnostics) => {
                (BTreeSet::from([input.ontology_id.to_owned()]), None)
            },
        };
        state.ontologies.insert(
            input.ontology_id.into(),
            GolSourceRecord {
                ontology_id: input.ontology_id.into(),
                display_name,
                paths: files.iter().map(|file| file.path.clone()).collect(),
                source_digest,
                declared_modules,
                imports,
                files,
                author: input.author.into(),
                created_at_ms,
                updated_at_ms: now,
                deletion_base: None,
                origin,
                package_source_digest,
            },
        );
        let revision = self
            .store
            .commit(
                input.tenant_id,
                &snapshot.revision_id,
                &state,
                input.author,
                "Save GOL sources",
            )
            .await?;
        let record = state
            .ontologies
            .remove(input.ontology_id)
            .context("saved GOL source is missing")?;
        tracing::info!(event.name="registry.gol.source_saved",ontology_id=input.ontology_id,source_revision=%revision);
        Ok(GolWorkspace {
            summary: GolSummary {
                ontology_id: record.ontology_id,
                display_name: record.display_name,
                source_revision: revision,
                active_generation,
                active_source_revision,
                status: "draft".into(),
                origin: record.origin,
            },
            files: record.files,
            diagnostics: Vec::new(),
            dependencies: Vec::new(),
        })
    }

    /// Reads sources at one immutable tenant revision without compilation.
    ///
    /// # Errors
    ///
    /// Returns an error for invalid identities, an absent or deleting
    /// ontology, or failure to load its revision, source files, or active
    /// publication metadata and provenance.
    pub async fn gol_workspace(
        &self,
        tenant: &str,
        ontology: &str,
        revision: Option<&str>,
    ) -> Result<GolWorkspace> {
        validate_gol_identity(tenant, ontology)?;
        let mut snapshot = self.store.load(tenant, revision).await?;
        let record = snapshot
            .state
            .ontologies
            .remove(ontology)
            .filter(|record| record.deletion_base.is_none())
            .context("ontology unavailable")?;
        let summary = self
            .gol_summary(tenant, &snapshot.revision_id, &record)
            .await?;
        Ok(GolWorkspace {
            summary,
            files: self
                .store
                .load_gol_sources(tenant, &snapshot.revision_id, ontology)
                .await?,
            diagnostics: Vec::new(),
            dependencies: Vec::new(),
        })
    }

    /// Lists catalog records; no source, property, or symbol names are sent.
    /// An uninitialized tenant has an empty catalog.
    ///
    /// # Errors
    ///
    /// Returns an error for an invalid tenant ID or failure to read its
    /// tenant marker, source catalog, or active publication metadata.
    pub async fn list_gol_ontologies(
        &self,
        tenant: &str,
        limit: usize,
    ) -> Result<Vec<GolSummary>> {
        ensure!(valid_tenant(tenant), "invalid tenant ID");
        // First-time browsing must not create a lakeFS repository.
        if !self.store.tenant_exists(tenant).await? {
            return Ok(Vec::new());
        }
        let snapshot = self.store.load(tenant, None).await?;
        let mut result = Vec::with_capacity(
            snapshot.state.ontologies.len().min(limit).min(100),
        );
        for record in snapshot
            .state
            .ontologies
            .values()
            .filter(|record| record.deletion_base.is_none())
            .take(limit.min(100))
        {
            result.push(
                self.gol_summary(tenant, &snapshot.revision_id, record)
                    .await?,
            );
        }
        Ok(result)
    }

    pub(crate) async fn gol_summary(
        &self,
        tenant: &str,
        revision: &str,
        record: &GolSourceRecord,
    ) -> Result<GolSummary> {
        let mut summary = GolSummary {
            ontology_id: record.ontology_id.clone(),
            display_name: record.display_name.clone(),
            source_revision: revision.into(),
            active_generation: None,
            active_source_revision: None,
            status: "draft".into(),
            origin: record.origin.clone(),
        };
        if let Some(config) = &self.gol {
            let store = config
                .artifacts
                .package(tenant, &record.ontology_id)
                .await?;
            if store.active().await?.is_some() {
                let archive = store.open().await?;
                summary.active_generation =
                    Some(archive.generation().to_string());
                summary.active_source_revision = Some(
                    archive
                        .provenance()
                        .context("published GOL provenance unavailable")?
                        .source_revision
                        .to_string(),
                );
                if !config.approves(archive.as_ref()) {
                    summary.status = "unapproved".into();
                    return Ok(summary);
                }
                summary.status = "published".into();
                if record.ontology_id == DOCUMENT_ONTOLOGY {
                    let pinned = self
                        .store
                        .load(
                            tenant,
                            summary.active_source_revision.as_deref(),
                        )
                        .await?;
                    let approved = approved_document_digest()?;
                    if !pinned
                        .state
                        .ontologies
                        .get(DOCUMENT_ONTOLOGY)
                        .is_some_and(|source| {
                            source.origin.is_none() &&
                                source.source_digest == approved
                        })
                    {
                        summary.status = "unapproved".into();
                    }
                }
            }
        }
        Ok(summary)
    }

    pub(crate) async fn approved_generation(
        &self,
        tenant: &str,
        owner: &OntologyBinding,
    ) -> Result<Option<String>> {
        let Some(config) = self.gol.as_ref() else {
            return Ok(None);
        };
        let package =
            config.artifacts.package(tenant, &owner.ontology_id).await?;
        let Some(generation) = package.active().await? else {
            return Ok(None);
        };
        let archive = package.open_generation(generation).await?;
        if !config.approves(archive.as_ref()) {
            return Ok(None);
        }
        let Some(provenance) = archive.provenance() else {
            return Ok(None);
        };
        let snapshot = self
            .store
            .load(tenant, Some(provenance.source_revision.as_ref()))
            .await?;
        Ok(snapshot
            .state
            .ontologies
            .get(&owner.ontology_id)
            .filter(|record| owner.admits(record))
            .map(|_| generation.to_string()))
    }

    async fn source_record(
        &self,
        tenant: &str,
        ontology: &str,
        revision: &str,
    ) -> Result<GolSourceRecord> {
        let mut snapshot = self.store.load(tenant, Some(revision)).await?;
        let mut record = snapshot
            .state
            .ontologies
            .remove(ontology)
            .filter(|record| record.deletion_base.is_none())
            .context("ontology unavailable")?;
        record.files = self
            .store
            .load_gol_sources(tenant, revision, ontology)
            .await?;
        Ok(record)
    }

    /// Discovers imports from source packages already admitted by Gateway.
    /// Each newly approved package is opened at the source revision of its
    /// active archive in the selected tenant. Source and dependency
    /// diagnostics are deferred to validation.
    ///
    /// # Errors
    ///
    /// Returns an error for invalid identities, revision, or approved-owner
    /// input, an unavailable source record, or failure to encode the
    /// immutable dependency plan.
    pub async fn preview_gol_dependencies(
        &self,
        tenant: &str,
        ontology: &str,
        revision: &str,
        approved_owners: &[String],
    ) -> Result<GolDependencyPreview> {
        validate_gol_identity(tenant, ontology)?;
        ensure!(valid_revision(revision), "invalid source revision");
        validate_approved_owners(approved_owners)?;
        let record = self.source_record(tenant, ontology, revision).await?;
        match self
            .compilation_sources(tenant, ontology, &record, approved_owners)
            .await
        {
            Ok(sources) => Ok(GolDependencyPreview {
                plan_pin: if sources.required_owners.is_empty() {
                    Some(self.compilation_pin(
                        tenant,
                        ontology,
                        revision,
                        &sources.dependencies,
                    )?)
                } else {
                    None
                },
                required_owners: sources.required_owners.into_iter().collect(),
                dependencies: sources.dependencies,
            }),
            // Malformed admitted source still needs its precise parser
            // diagnostics.
            Err(_diagnostics) => Ok(GolDependencyPreview {
                required_owners: Vec::new(),
                plan_pin: Some(self.compilation_pin(
                    tenant,
                    ontology,
                    revision,
                    &[],
                )?),
                dependencies: Vec::new(),
            }),
        }
    }

    fn compilation_pin(
        &self,
        tenant: &str,
        ontology: &str,
        revision: &str,
        dependencies: &[GolDependency],
    ) -> Result<String> {
        let host = self.gol.as_ref().map(|config| &config.compiler.revision);
        let bytes = serde_json::to_vec(&(
            tenant,
            ontology,
            revision,
            dependencies,
            host,
        ))?;
        Ok(format!("{:x}", Sha256::digest(bytes)))
    }

    fn require_compilation_plan(
        &self,
        tenant: &str,
        ontology: &str,
        revision: &str,
        dependencies: &[GolDependency],
        approval: &GolCompileApproval,
    ) -> Result<()> {
        ensure!(
            approval.plan_pin.len() == 64 &&
                approval.plan_pin ==
                    self.compilation_pin(
                        tenant,
                        ontology,
                        revision,
                        dependencies
                    )?,
            "GOL dependency plan changed"
        );
        Ok(())
    }

    /// Validates source, imports, and security without activating artifacts.
    /// Compilation and approval failures appear as validation diagnostics.
    ///
    /// # Errors
    ///
    /// Returns an error for invalid identities or source revision, or if
    /// the pinned source record or its files cannot be loaded.
    pub async fn validate_gol_ontology(
        &self,
        tenant: &str,
        ontology: &str,
        revision: &str,
        approval: &GolCompileApproval,
    ) -> Result<GolValidation> {
        validate_gol_identity(tenant, ontology)?;
        ensure!(valid_revision(revision), "invalid source revision");
        let record = self.source_record(tenant, ontology, revision).await?;
        let (status, diagnostics, dependencies) = match self
            .prepare(tenant, ontology, revision, &record, approval)
            .await
        {
            Ok(prepared) => ("valid", Vec::new(), prepared.dependencies),
            Err(diagnostics) => {
                let pending = diagnostics
                    .iter()
                    .any(|item| item.code == "gol::authority_unavailable");
                (
                    if pending {
                        "pending_authority"
                    } else {
                        "invalid"
                    },
                    diagnostics,
                    Vec::new(),
                )
            },
        };
        Ok(GolValidation {
            ontology_id: ontology.into(),
            source_revision: revision.into(),
            status: status.into(),
            diagnostics,
            dependencies,
        })
    }

    /// Compiles the pinned revision and atomically activates its whole
    /// archive.
    ///
    /// Dependency generations are rechecked before staging and recorded in
    /// provenance. The compare-and-swap applies to this package's manifest.
    ///
    /// # Errors
    ///
    /// Returns an error for invalid input, unavailable or invalid source,
    /// missing deployment approval, a stale dependency plan or generation,
    /// or a publication cycle. Source rechecks, storage operations,
    /// metadata provisioning, and conditional activation can also fail.
    #[tracing::instrument(skip_all, fields(operation = "gol.publish"))]
    pub async fn publish_gol_ontology(
        &self,
        tenant: &str,
        ontology: &str,
        revision: &str,
        expected_generation: Option<&str>,
        author_id: &str,
        approval: &GolCompileApproval,
    ) -> Result<GolPublication> {
        validate_gol_identity(tenant, ontology)?;
        ensure!(
            !author_id.is_empty() && author_id.len() <= 256,
            "authenticated publisher is required"
        );
        let _mutation = self.gol_mutation(tenant).await?;
        ensure!(valid_revision(revision), "invalid source revision");
        let record = self.source_record(tenant, ontology, revision).await?;
        if ontology == DOCUMENT_ONTOLOGY {
            ensure!(
                record.origin.is_none() &&
                    crate::domain::gol::source_digest(&record.files)? ==
                        approved_document_digest()?,
                "Unapproved ingestion package"
            );
        }
        let prepared=self.prepare(tenant,ontology,revision,&record,approval).await.map_err(|_diagnostics| {
            anyhow::anyhow!("GOL validation failed; validate the source revision for diagnostics")
        })?;
        if prepared.cyclic_publication {
            return Err(PublicationCycle.into());
        }
        let config = self
            .gol
            .as_ref()
            .context("approved GOL publication configuration unavailable")?;
        ensure!(
            self.store
                .load(tenant, None)
                .await?
                .state
                .ontologies
                .get(ontology)
                .is_some_and(|record| record.deletion_base.is_none()),
            "ontology unavailable"
        );
        let store = config.artifacts.package(tenant, ontology).await?;
        let expected = expected_generation
            .map(str::parse::<Generation>)
            .transpose()?;
        ensure!(store.active().await? == expected, "GOL generation changed");
        let mut pins = BTreeMap::new();
        for dependency in prepared.dependencies {
            let id: OntologyId = dependency.ontology_id.parse()?;
            let generation: Generation = dependency.generation.parse()?;
            ensure!(
                config
                    .artifacts
                    .package(tenant, &dependency.ontology_id)
                    .await?
                    .active()
                    .await? ==
                    Some(generation),
                "GOL dependency generation changed"
            );
            pins.insert(id, generation);
        }
        let provenance = PublicationProvenance {
            source_revision: revision.into(),
            dependencies: pins,
            candidates: prepared.candidates,
            modules: prepared.modules,
        };
        let staged = store
            .stage_with_provenance(&prepared.archive, expected, provenance)
            .await?;
        ensure!(
            self.store
                .load(tenant, None)
                .await?
                .state
                .ontologies
                .get(ontology)
                .is_some_and(|record| record.deletion_base.is_none()),
            "ontology unavailable"
        );
        let provenance = staged
            .provenance()
            .context("staged GOL provenance unavailable")?;
        config
            .metadata
            .provision(tenant, ontology, author_id, &provenance.candidates)
            .await?;
        let generation = staged.activate().await?;
        tracing::info!(event.name="registry.gol.published",ontology_id=ontology,generation=%generation);
        Ok(GolPublication {
            ontology_id: ontology.into(),
            source_revision: revision.into(),
            generation: generation.to_string(),
        })
    }

    /// Fences source edits, retires the artifact, then finalizes removal.
    /// A retry uses the original expected revision to resume fenced deletion.
    ///
    /// # Errors
    ///
    /// Returns an error for invalid identities or a missing author, an
    /// absent ontology, a stale revision or deletion fence, unresolved or
    /// remaining source or pipeline dependencies, or storage or manifest
    /// failures. A failure after fencing can leave deletion pending.
    pub async fn delete_gol_ontology(
        &self,
        tenant: &str,
        ontology: &str,
        expected: &str,
        author: &str,
    ) -> Result<String> {
        validate_gol_identity(tenant, ontology)?;
        let _mutation = self.gol_mutation(tenant).await?;
        ensure!(!author.is_empty(), "ontology author required");
        let mut snapshot = self.store.load(tenant, None).await?;
        let record = snapshot
            .state
            .ontologies
            .get(ontology)
            .context("ontology unavailable")?;
        if let Some(base) = &record.deletion_base {
            ensure!(base == expected, "registry revision changed");
        } else {
            ensure!(
                snapshot.revision_id == expected,
                "registry revision changed"
            );
            ensure!(
                !snapshot
                    .state
                    .bindings
                    .values()
                    .any(|binding| binding.ontology_id == ontology),
                "ontology has pipeline dependents"
            );
            self.ensure_no_deployed_gol_dependents(
                tenant,
                ontology,
                &snapshot.state,
            )
            .await?;
            let mut owned_modules = record.declared_modules.clone();
            owned_modules.insert(ontology.to_owned());
            if let Some(config) = &self.gol {
                for (module, owner) in &config.authority.module_owners {
                    if owner.to_string() == ontology {
                        owned_modules.insert(module.to_string());
                    }
                }
            }
            for other in snapshot.state.ontologies.values().filter(|record| {
                record.ontology_id != ontology &&
                    record.deletion_base.is_none()
            }) {
                let imports = other
                    .imports
                    .as_ref()
                    .context("ontology dependency state is unresolved")?;
                ensure!(
                    imports.is_disjoint(&owned_modules),
                    "ontology has source dependents"
                );
            }
            snapshot
                .state
                .ontologies
                .get_mut(ontology)
                .context("ontology unavailable")?
                .deletion_base = Some(expected.into());
            self.store
                .commit(
                    tenant,
                    expected,
                    &snapshot.state,
                    author,
                    "Fence GOL source deletion",
                )
                .await?;
        }
        if let Some(config) = &self.gol {
            let store = config.artifacts.package(tenant, ontology).await?;
            store.deactivate(store.active().await?).await?;
        }
        let mut current = self.store.load(tenant, None).await?;
        let record = current
            .state
            .ontologies
            .get(ontology)
            .context("ontology unavailable")?;
        ensure!(
            record.deletion_base.as_deref() == Some(expected),
            "ontology deletion changed"
        );
        current
            .state
            .ontologies
            .remove(ontology)
            .context("ontology unavailable")?;
        self.store
            .commit(
                tenant,
                &current.revision_id,
                &current.state,
                author,
                "Complete GOL source deletion",
            )
            .await
    }

    /// Old pipeline revisions can keep a binding after a draft removes it.
    async fn ensure_no_deployed_gol_dependents(
        &self,
        tenant: &str,
        ontology: &str,
        current: &TenantState,
    ) -> Result<()> {
        let mut pending = current
            .pipelines
            .values()
            .filter(|pipeline| pipeline.deleted_at_ms.is_none())
            .filter_map(|pipeline| {
                Some((
                    pipeline.pipeline_id.clone(),
                    pipeline.published_revision_id.as_ref()?.clone(),
                ))
            })
            .collect::<Vec<_>>();
        let mut visited = BTreeSet::new();
        while let Some((pipeline, revision)) = pending.pop() {
            if !visited.insert((pipeline.clone(), revision.clone())) {
                continue;
            }
            let snapshot = self.store.load(tenant, Some(&revision)).await?;
            if snapshot.state.bindings.values().any(|binding| {
                binding.pipeline_id == pipeline &&
                    binding.ontology_id == ontology
            }) {
                tracing::warn!(
                    event.name = "registry.gol.deployed_dependency"
                );
                anyhow::bail!("ontology has pipeline dependents");
            }
            let record = snapshot
                .state
                .pipelines
                .get(&pipeline)
                .filter(|record| record.deleted_at_ms.is_none())
                .context("deployed pipeline dependency unavailable")?;
            pending.extend(
                crate::domain::composition::references(&record.definition)?
                    .into_iter()
                    .map(|reference| {
                        (reference.pipeline_id, reference.revision_id)
                    }),
            );
        }
        Ok(())
    }

    pub(crate) async fn gol_mutation(
        &self,
        tenant: &str,
    ) -> Result<tokio::sync::MutexGuard<'_, ()>> {
        let digest = Sha256::digest(tenant.as_bytes());
        let stripe = usize::from(
            digest.first().copied().context("tenant digest is empty")?,
        ) % self.gol_locks.len();
        Ok(self
            .gol_locks
            .get(stripe)
            .context("GOL mutation lock is unavailable")?
            .lock()
            .await)
    }

    async fn compilation_sources(
        &self,
        tenant: &str,
        ontology: &str,
        record: &GolSourceRecord,
        approved_owners: &[String],
    ) -> Result<CompilationSources, Vec<GolDiagnostic>> {
        let (modules, mut pending) = source_imports(&record.files)?;
        if !modules.contains(ontology) {
            return Err(vec![diagnostic(
                "gol::module_identity",
                "Source package must declare its primary ontology identity",
            )]);
        }
        let package = ontology.parse::<OntologyId>().map_err(|_| {
            vec![diagnostic(
                "gol::module_identity",
                "Invalid module identity",
            )]
        })?;
        if let Some(config) = &self.gol {
            for module in &modules {
                let id = module.parse::<OntologyId>().map_err(|_| {
                    vec![diagnostic(
                        "gol::module_identity",
                        "Invalid module identity",
                    )]
                })?;
                let owner =
                    config.authority.module_owners.get(&id).unwrap_or(&id);
                if owner != &package {
                    return Err(vec![diagnostic(
                        "gol::module_ownership",
                        "Source package does not own this companion module",
                    )]);
                }
            }
        }
        pending.retain(|import| !modules.contains(import));
        let mut loaded = modules.clone();
        let mut files = record.files.clone();
        let mut dependencies = BTreeMap::<String, GolDependency>::new();
        let mut required_owners = BTreeSet::new();
        let mut generations = BTreeMap::new();
        while let Some(import) = pending.pop_first() {
            let id = import.parse::<OntologyId>().map_err(|_| {
                vec![diagnostic(
                    "gol::module_identity",
                    "Invalid imported module identity",
                )]
            })?;
            let owner = self
                .gol
                .as_ref()
                .and_then(|config| config.authority.module_owners.get(&id))
                .unwrap_or(&id);
            if owner == &package {
                return Err(vec![diagnostic(
                    "gol::dependency_identity",
                    "Source package does not declare its imported companion module",
                )]);
            }
            let owner_name = owner.to_string();
            if required_owners.contains(&owner_name) {
                continue;
            }
            if dependencies.contains_key(&owner_name) {
                return Err(vec![diagnostic(
                    "gol::dependency_identity",
                    "Published dependency does not declare the imported module",
                )]);
            }
            if dependencies.len() + required_owners.len() >=
                MAX_GOL_DEPENDENCIES
            {
                return Err(vec![diagnostic(
                    "gol::dependency_limit",
                    "GOL dependency package budget exceeded",
                )]);
            }
            if !approved_owners.contains(&owner_name) {
                required_owners.insert(owner_name);
                continue;
            }
            let config = self.gol.as_ref().ok_or_else(|| {
                vec![diagnostic(
                    "gol::authority_unavailable",
                    "Approved GOL authority configuration is unavailable",
                )]
            })?;
            let (dependency, dependency_files) = self
                .load_published_dependency(
                    config,
                    tenant,
                    owner,
                    &mut generations,
                )
                .await
                .map_err(|_| {
                    vec![diagnostic(
                        "gol::dependency_unavailable",
                        "An imported published module is unavailable",
                    )]
                })?;
            let (local, imports) = source_imports(&dependency_files)?;
            if !local.contains(&import) {
                return Err(vec![diagnostic(
                    "gol::dependency_identity",
                    "Published dependency does not declare the imported module",
                )]);
            }
            for module in &local {
                let id = module.parse::<OntologyId>().map_err(|_| {
                    vec![diagnostic(
                        "gol::module_identity",
                        "Invalid imported module identity",
                    )]
                })?;
                if config.authority.module_owners.get(&id).unwrap_or(&id) !=
                    owner
                {
                    return Err(vec![diagnostic(
                        "gol::module_ownership",
                        "Published package does not own its declared modules",
                    )]);
                }
                pending.remove(module);
            }
            loaded.extend(local);
            pending.extend(
                imports.into_iter().filter(|name| !loaded.contains(name)),
            );
            let prefix =
                format!("dep_{:x}", Sha256::digest(owner_name.as_bytes()));
            files.extend(dependency_files.into_iter().map(|mut file| {
                file.path = format!("{prefix}/{}", file.path);
                file
            }));
            validate_files(&files).map_err(|_| {
                vec![diagnostic(
                    "gol::source_budget",
                    "Assembled GOL sources exceed the compilation budget",
                )]
            })?;
            dependencies.insert(owner_name, dependency);
        }
        Ok(CompilationSources {
            files,
            modules,
            dependencies: dependencies.into_values().collect(),
            required_owners,
            cyclic_publication: generations.contains_key(&package),
        })
    }

    /// Reads an admitted package's pinned source only after its archive and
    /// all transitive generation claims agree with the compilation plan.
    async fn load_published_dependency(
        &self,
        config: &GolPublicationConfig,
        tenant: &str,
        owner: &OntologyId,
        generations: &mut BTreeMap<OntologyId, Generation>,
    ) -> Result<(GolDependency, Vec<GolFile>)> {
        let owner_name = owner.to_string();
        let store = config.artifacts.package(tenant, &owner_name).await?;
        let archive = store.open().await?;
        ensure!(
            config.approves(archive.as_ref()),
            "GOL dependency profile changed"
        );
        let generation = archive.generation();
        let provenance = archive
            .provenance()
            .context("published GOL provenance unavailable")?;
        let claims = std::iter::once((owner, &generation))
            .chain(&provenance.dependencies);
        for (package, claimed) in claims {
            ensure!(
                generations.entry(package.clone()).or_insert(*claimed) ==
                    claimed,
                "conflicting transitive GOL dependency pins"
            );
        }

        let revision = provenance.source_revision.as_ref();
        let files = self
            .store
            .load_gol_sources(tenant, revision, &owner_name)
            .await?;
        let dependency = GolDependency {
            ontology_id: owner_name,
            generation: generation.to_string(),
            source_revision: revision.to_owned(),
        };
        Ok((dependency, files))
    }

    async fn prepare(
        &self,
        tenant: &str,
        ontology: &str,
        revision: &str,
        record: &GolSourceRecord,
        approval: &GolCompileApproval,
    ) -> Result<Prepared, Vec<GolDiagnostic>> {
        validate_approved_owners(&approval.approved_owners).map_err(|_| {
            vec![diagnostic(
                "gol::dependency_plan",
                "Invalid dependency approval",
            )]
        })?;
        let sources = self
            .compilation_sources(
                tenant,
                ontology,
                record,
                &approval.approved_owners,
            )
            .await;
        if sources
            .as_ref()
            .is_ok_and(|sources| !sources.required_owners.is_empty())
        {
            return Err(vec![diagnostic(
                "gol::dependency_plan",
                "Imported source packages have not been admitted",
            )]);
        }

        // A failed resolution has the empty plan pinned by dependency preview.
        let dependencies: &[GolDependency] = sources
            .as_ref()
            .map_or(&[], |sources| sources.dependencies.as_slice());
        self.require_compilation_plan(
            tenant,
            ontology,
            revision,
            dependencies,
            approval,
        )
        .map_err(|_| {
            vec![diagnostic(
                "gol::dependency_plan",
                "GOL dependency plan changed; authorize a new preview",
            )]
        })?;
        let CompilationSources {
            files,
            modules,
            dependencies,
            required_owners: _,
            cyclic_publication,
        } = sources?;
        let empty = ExternalTypeRegistry::default();
        let external = self
            .gol
            .as_ref()
            .map_or(&empty, |config| &config.external_types);
        let mut semantic = Environment::new(external);
        if let Some(config) = &self.gol {
            for (name, value) in &config.authority.cedar_context {
                semantic.context.insert(name.clone(), *value).map_err(
                    |_| {
                        vec![diagnostic(
                            "gol::authority_unavailable",
                            "Invalid approved context schema",
                        )]
                    },
                )?;
            }
        }
        let project = analyze_files(&files, &semantic)?;
        let config = self.gol.as_ref().ok_or_else(|| {
            vec![diagnostic(
                "gol::authority_unavailable",
                "Approved GOL authority configuration is unavailable",
            )]
        })?;
        let environment =
            config.authority.environment(&project).map_err(|_| {
                vec![diagnostic(
                    "gol::authority_unavailable",
                    "Approved GOL authority configuration is invalid",
                )]
            })?;
        let security =
            galadril_ontology::authorization::compile(&project, &environment);
        let contract = security.publishable().ok_or_else(|| {
            security
                .issues()
                .iter()
                .map(|issue| diagnostic("gol::security", &issue.to_string()))
                .collect::<Vec<_>>()
        })?;
        if !crate::domain::gol::linkage::covered(
            &project,
            &config.authority.authoring_floor,
        ) || contract
            .flows()
            .any(|(_, flow)| !config.authority.authoring_floor.dominates(flow)) ||
            contract.routes().any(|(_, descriptor)| {
                !config
                    .authority
                    .authoring_floor
                    .dominates(descriptor.control_flow())
            })
        {
            return Err(vec![diagnostic(
                "gol::authoring_floor",
                "Approved source-authoring floor does not cover all compiled information flows",
            )]);
        }
        for (id, module) in project.modules() {
            let floor = config.authority.module_floors.get(id).map_or_else(
                || config.authority.baseline.clone(),
                |floor| config.authority.baseline.join(floor),
            );
            if !config.authority.authoring_floor.dominates(&floor) {
                return Err(vec![diagnostic(
                    "gol::authoring_floor",
                    "Approved source-authoring floor does not cover module metadata",
                )]);
            }
            for (name, declaration) in module.declarations().iter() {
                if let galadril_ontology::Declaration::IfcLabel(label) =
                    declaration
                {
                    let mut flow = galadril_ontology::authorization::Flow::new(
                        label.classification,
                    );
                    flow.compartments.clone_from(&label.compartments);
                    if let Some(transfer) = project
                        .labels()
                        .get(&module.module().reference(name.clone()))
                    {
                        flow.destinations.clone_from(&transfer.destinations);
                        flow.purposes.clone_from(&transfer.purposes);
                    }
                    if !config.authority.authoring_floor.dominates(&flow) {
                        return Err(vec![diagnostic(
                            "gol::authoring_floor",
                            "Approved source-authoring floor does not cover a declared IFC label",
                        )]);
                    }
                }
            }
        }
        let archive = compile_archive(&project, &environment)
            .map_err(archive_diagnostics)?;
        let candidates = project
            .symbols()
            .keys()
            .filter(|symbol| {
                modules.contains(&symbol.key().ontology().to_string())
            })
            .cloned()
            .collect();
        Ok(Prepared {
            archive,
            cyclic_publication,
            dependencies,
            candidates,
            modules: project
                .modules()
                .values()
                .map(|module| module.module().clone())
                .collect(),
        })
    }
}

fn diagnostic(code: &str, message: &str) -> GolDiagnostic {
    GolDiagnostic {
        code: code.into(),
        message: message.into(),
        path: String::new(),
        start: 0,
        end: 0,
        severity: "error".into(),
    }
}

fn archive_diagnostics(error: ArchiveError) -> Vec<GolDiagnostic> {
    match error {
        ArchiveError::Security(issues) => issues
            .into_iter()
            .map(|issue| diagnostic("gol::security", &issue.to_string()))
            .collect(),
        _ => vec![diagnostic(
            "gol::archive",
            "Validated GOL artifact could not be compiled",
        )],
    }
}

fn source_imports(
    files: &[GolFile],
) -> Result<(BTreeSet<String>, BTreeSet<String>), Vec<GolDiagnostic>> {
    let mut modules = BTreeSet::new();
    let mut imports = BTreeSet::new();
    for file in files {
        let tree = parse_source(&file.path, &file.text).map_err(|error| {
            vec![GolDiagnostic {
                code: error.code().as_str().into(),
                message: error.to_string(),
                path: file.path.clone(),
                start: error.span().start,
                end: error.span().end,
                severity: "error".into(),
            }]
        })?;
        for module in tree.modules {
            modules.insert(
                module
                    .value
                    .name
                    .value
                    .segments
                    .iter()
                    .map(|segment| segment.value)
                    .collect::<Vec<_>>()
                    .join("."),
            );
            for declaration in module.value.declarations {
                if let Declaration::Import(import) = declaration.value &&
                    import.kind == ImportKind::Module
                {
                    imports.insert(
                        import
                            .module
                            .value
                            .segments
                            .iter()
                            .map(|segment| segment.value)
                            .collect::<Vec<_>>()
                            .join("."),
                    );
                }
            }
        }
    }
    Ok((modules, imports))
}

fn validate_approved_owners(owners: &[String]) -> Result<()> {
    ensure!(
        owners.len() <= MAX_GOL_DEPENDENCIES,
        "GOL dependency approval budget exceeded"
    );
    let mut unique = BTreeSet::new();
    for owner in owners {
        owner.parse::<OntologyId>()?;
        ensure!(unique.insert(owner), "duplicate GOL dependency approval");
    }
    Ok(())
}

/// Separate stores cannot atomically replace a cycle of package generations.
#[derive(Debug)]
pub(crate) struct PublicationCycle;

impl std::fmt::Display for PublicationCycle {
    fn fmt(
        &self,
        formatter: &mut std::fmt::Formatter<'_>,
    ) -> std::fmt::Result {
        formatter.write_str("gol::publication_cycle: cyclic publication dependencies require one source package")
    }
}

impl std::error::Error for PublicationCycle {}
