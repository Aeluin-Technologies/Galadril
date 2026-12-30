//! Reconstruct operator-admitted compositions from active, pinned
//! publications. No source, policy, selected port or intermediate plan leaves
//! Registry. Publication changes invalidate dispatch independently of
//! installation CAS.

use std::collections::BTreeMap;
use std::sync::{Arc, Mutex};

use anyhow::{Context, Result, ensure};
use galadril_ontology::SymbolRef;
use galadril_ontology::archive::compile_archive;
use galadril_ontology::authorization::{Flow, Operation, Route};
use galadril_ontology::composition::Plan;
use galadril_ontology::semantic::Environment;
use galadril_ontology::shapes::Schema;
use serde_json::Value;

use super::GolPublicationConfig;
use crate::application::ports::publication::Generation;
use crate::application::ports::revision::RevisionStore;
use crate::application::registry::Registry;
use crate::domain::capabilities::ReleaseSet;
use crate::domain::gol::linkage::{
    CompositionBinding, PublishedPlan, Selection, verify_graph,
};
use crate::domain::gol::{GolFile, analyze_files, source_digest, symbol_key};
use crate::domain::identity::valid_revision;
use crate::domain::state::TenantState;

#[derive(Clone, PartialEq, Eq, PartialOrd, Ord)]
struct CompilationKey {
    tenant: String,
    pin: CompositionBinding,
    generation: Generation,
    revision: String,
    digest: [u8; 32],
}

struct Package {
    plan: Plan,
    schema: Option<Schema>,
    anchor: SymbolRef,
    flow: Flow,
    guard: String,
}

/// A cache entry contains only immutable compiler outputs. No authorization,
/// active pointer or installation decision survives a request.
pub(super) struct Plans {
    compiled: Mutex<BTreeMap<CompilationKey, Arc<Package>>>,
    slots: Arc<tokio::sync::Semaphore>,
}

impl Plans {
    pub(super) fn new() -> Self {
        Self {
            compiled: Mutex::default(),
            slots: Arc::new(tokio::sync::Semaphore::new(4)),
        }
    }

    fn lookup(&self, key: &CompilationKey) -> Result<Option<Arc<Package>>> {
        let entries = self
            .compiled
            .lock()
            .map_err(|_| anyhow::anyhow!("Plan cache unavailable"))?;
        Ok(entries.get(key).map(Arc::clone))
    }

    fn remember(
        &self,
        key: CompilationKey,
        package: Arc<Package>,
    ) -> Result<()> {
        let mut entries = self
            .compiled
            .lock()
            .map_err(|_| anyhow::anyhow!("Plan cache unavailable"))?;
        entries.retain(|prior, _| {
            prior.tenant != key.tenant ||
                prior.pin.ontology_id != key.pin.ontology_id
        });
        if entries.len() >= 16 {
            entries.pop_first();
        }
        entries.insert(key, package);
        Ok(())
    }
}

fn reconstruct(
    config: &GolPublicationConfig,
    key: &CompilationKey,
    files: &[GolFile],
) -> Result<Package> {
    ensure!(
        source_digest(files)? == key.pin.source_sha256,
        "Unexpected composition source"
    );
    let mut semantic = Environment::new(&config.external_types);
    for (name, ty) in &config.authority.cedar_context {
        semantic.context.insert(name.clone(), *ty)?;
    }
    let project = analyze_files(files, &semantic)
        .map_err(|_| anyhow::anyhow!("Composition unavailable"))?;
    let environment = config.authority.environment(&project)?;
    let archive = compile_archive(&project, &environment)?;
    ensure!(
        archive.pin().0 == key.digest,
        "Composition publication differs from its source"
    );
    let anchor = project
        .composition_anchor()
        .context("Missing composition anchor")?;
    ensure!(
        anchor.key().ontology().to_string() == key.pin.ontology_id,
        "Foreign composition anchor"
    );
    let guard = &config
        .authority
        .operations
        .get(&Operation::Transfer)
        .context("Missing transfer operation")?
        .permission;
    let security =
        galadril_ontology::authorization::compile(&project, &environment);
    let descriptor = security
        .publishable()
        .and_then(|contract| {
            contract
                .descriptor(&Route::new(anchor.clone(), Operation::Transfer))
        })
        .context("Missing composition transfer route")?;
    ensure!(
        descriptor.local_permissions().any(|name| name == guard),
        "Unbound transfer guard"
    );
    Ok(Package {
        plan: project
            .composition()
            .context("Missing GOL composition")?
            .clone(),
        schema: project.shapes().cloned(),
        anchor: anchor.clone(),
        flow: descriptor.flow().join(descriptor.control_flow()),
        guard: guard.to_string(),
    })
}

pub(crate) struct Linked {
    plan: Plan,
    publications: BTreeMap<CompositionBinding, PublishedPlan>,
}

impl Linked {
    fn assemble(
        catalog: &ReleaseSet,
        selection: &Selection<'_>,
        packages: &[(CompilationKey, Arc<Package>)],
    ) -> Result<Self> {
        let mut publications = BTreeMap::new();
        let plans = packages
            .iter()
            .map(|(_, package)| &package.plan)
            .collect::<Vec<_>>();
        let schema = packages
            .first()
            .and_then(|(_, package)| package.schema.as_ref());
        let plan = Plan::link(&plans, schema)?;
        for (key, package) in packages {
            catalog.verify_plan(
                &key.pin,
                &package.plan,
                &plan,
                &package.flow,
                &symbol_key(&package.anchor),
                &package.guard,
            )?;
            publications.insert(
                key.pin.clone(),
                PublishedPlan {
                    anchor: symbol_key(&package.anchor),
                    generation: key.generation.to_string(),
                    revision: key.revision.clone(),
                },
            );
        }
        selection.verify_installed(&plan)?;
        Ok(Self { plan, publications })
    }

    pub(crate) fn seal_graph(
        &self,
        definition: &mut Value,
        catalog: &ReleaseSet,
    ) -> Result<()> {
        verify_graph(&self.plan, definition, catalog)?;
        crate::domain::gol::projection::seal(&self.plan, definition)
    }
}

impl<S: RevisionStore> Registry<S> {
    async fn composition_package(
        &self,
        tenant: &str,
        pin: &CompositionBinding,
    ) -> Result<(CompilationKey, Arc<Package>)> {
        let config = self
            .gol
            .as_ref()
            .context("Composition authority unavailable")?;
        let ontology = &pin.ontology_id;
        let package = config.artifacts.package(tenant, ontology).await?;
        let archive = package.open().await?;
        ensure!(
            config.approves(archive.as_ref()),
            "Unapproved composition profile"
        );
        let provenance = archive
            .provenance()
            .context("Missing composition provenance")?;
        let revision = provenance.source_revision.as_ref();
        ensure!(
            valid_revision(revision) && provenance.dependencies.is_empty(),
            "Composition requires a self-contained source package"
        );
        let key = CompilationKey {
            tenant: tenant.to_owned(),
            pin: pin.clone(),
            generation: archive.generation(),
            revision: revision.to_owned(),
            digest: archive.archive_sha256(),
        };
        if let Some(compiled) = config.plans.lookup(&key)? {
            ensure!(
                provenance.candidates.contains(&compiled.anchor),
                "Missing composition candidate"
            );
            return Ok((key, compiled));
        }

        // Do not open private source files until the active archive and its
        // exact source-record digest match the operator's release approval.
        let snapshot = self.store.load(tenant, Some(revision)).await?;
        ensure!(
            snapshot
                .state
                .ontologies
                .get(ontology)
                .is_some_and(|record| record.ontology_id == *ontology &&
                    record.source_digest == pin.source_sha256 &&
                    record.deletion_base.is_none()),
            "Unapproved composition source"
        );
        let slot = Arc::clone(&config.plans.slots).try_acquire_owned()?;
        let files = self
            .store
            .load_gol_sources(tenant, revision, ontology)
            .await?;
        let profile = config.clone();
        let selected = key.clone();
        let compiled = tokio::task::spawn_blocking(move || {
            let _slot = slot;
            reconstruct(&profile, &selected, &files)
        })
        .await??;
        ensure!(
            provenance.candidates.contains(&compiled.anchor),
            "Missing composition candidate"
        );
        let compiled = Arc::new(compiled);
        config.plans.remember(key.clone(), Arc::clone(&compiled))?;
        Ok((key, compiled))
    }

    pub(crate) async fn installed_composition(
        &self,
        tenant: &str,
        state: &TenantState,
    ) -> Result<Linked> {
        let catalog = self.executable_capabilities.for_tenant(tenant);
        let mut packages = Vec::new();
        let selection = catalog.installed_plans(state)?;
        for owner in selection.owners.values() {
            self.approved_generation(tenant, owner)
                .await?
                .context("Missing approved ontology publication")?;
        }
        for pin in &selection.packages {
            packages.push(self.composition_package(tenant, pin).await?);
        }
        let linked = Linked::assemble(catalog, &selection, &packages)?;
        let config = self
            .gol
            .as_ref()
            .context("Composition authority unavailable")?;
        for (key, _) in &packages {
            let store = config
                .artifacts
                .package(tenant, &key.pin.ontology_id)
                .await?;
            ensure!(
                store.active().await? == Some(key.generation),
                "Composition generation changed"
            );
        }
        Ok(linked)
    }

    pub(crate) async fn check_composed_bindings(
        &self,
        tenant: &str,
        state: &TenantState,
        pipeline: &str,
        definition: &Value,
    ) -> Result<()> {
        let catalog = self.executable_capabilities.for_tenant(tenant);
        let steps = definition
            .get("pipeline")
            .and_then(Value::as_array)
            .context("Missing pipeline")?;
        if !steps
            .iter()
            .any(|step| catalog.composed_node(step).is_some())
        {
            return Ok(());
        }
        let current = self.store.load(tenant, None).await?;
        // A retired epoch can remove its entire plan from the active set.
        // Classify that case before resolving the plan. This is the stored
        // definition of one pipeline, before child expansion. Compilation
        // separately checks all origins on the expanded graph.
        catalog.verify_activation(
            definition,
            &state.capability_activations,
            &BTreeMap::new(),
            &current.state.capability_activations,
        )?;
        let linked =
            self.installed_composition(tenant, &current.state).await?;
        for step in steps {
            if let Some(pin) = catalog.composed_node(step) {
                let block = step
                    .get("step")
                    .and_then(Value::as_str)
                    .context("Missing action block")?;
                let binding = state
                    .bindings
                    .get(&TenantState::binding_key(pipeline, block))
                    .filter(|binding| {
                        binding.block_id == block &&
                            binding.pipeline_id == pipeline
                    })
                    .context("Missing linked action binding")?;
                linked
                    .publications
                    .get(pin)
                    .context("Missing composition generation")?
                    .verify_block(pin, step, binding)?;
            }
        }
        Ok(())
    }
}
