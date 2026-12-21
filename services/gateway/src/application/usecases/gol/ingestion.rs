//! Resolve active Registry destinations through the real GOL authority.
//! Storage paths and credentials never participate in destination discovery.

#[cfg(test)]
mod tests;

use std::collections::BTreeMap;
use std::sync::Arc;

use anyhow::{Context, Result, ensure};
use galadril_ontology::authorization::{
    Access, Decision, Denial, ExecutionContext, Instance, Operation, Route,
};
use galadril_registry::domain::acquisition::SourceSpec;
use galadril_registry::domain::ingestion::{
    DOCUMENT_ONTOLOGY, IngestionContract, PublishedIngestion,
};
use galadril_registry::proto::{
    GetGolBindingRequest, ListGolOntologiesRequest,
    ListPublishedPipelinesRequest, Pipeline,
};
use sha2::{Digest, Sha256};

use super::admission::Actor;
use super::snapshot::{DataSnapshotEvidence, Snapshot, SnapshotRequest};
use super::{GolService, Permission, QueryContext, owner, resolve};
use crate::application::ports::upload_policy::{
    DestinationUnavailable, DocumentClaim, UploadPolicy,
};
use crate::domain::key::sanitize_upload_group;
use crate::domain::upload::{Declaration, Route as UploadRoute};

/// An authorized logical destination. No URL, storage path or parser
/// configuration.
pub(crate) struct Destination {
    pub contract: IngestionContract,
    pub group: Option<String>,
    pub route: Option<UploadRoute>,
    pub capability_id: Option<String>,
    pub capability_version: Option<String>,
}

struct Caller<'a> {
    tenant: &'a str,
    user: &'a str,
    facts: &'a QueryContext,
    actor: Actor,
}

struct Selection<'a> {
    declared: &'a Declaration,
    key: &'a str,
}

// Registry returns a single page in pipeline ID order without a continuation
// marker. Keep admission inside Vision's subscription window. A full page
// proves membership for a pin, but never uniqueness for implicit selection.
const PUBLICATION_LIMIT: u32 = 100;
const DISCOVERY_LIMIT: usize = 256;

enum Lookup<'a> {
    Discovery,
    Inferred,
    Pinned(&'a str, &'a str),
}

impl<'a> Lookup<'a> {
    fn for_request(request: Option<&'a Declaration>) -> Result<Self> {
        let Some(file) = request else {
            return Ok(Self::Discovery);
        };
        match (&file.pipeline_id, &file.revision_id, &file.source_id) {
            (None, None, None) => Ok(Self::Inferred),
            (Some(pipeline), Some(revision), Some(_)) => {
                Ok(Self::Pinned(pipeline, revision))
            },
            _ => Err(DestinationUnavailable.into()),
        }
    }

    fn checked(&self, mut page: Vec<Pipeline>) -> Result<Vec<Pipeline>> {
        ensure!(
            page.len() <= PUBLICATION_LIMIT as usize,
            "Registry publication limit exceeded"
        );
        match self {
            Self::Discovery => {},
            Self::Inferred => ensure!(
                page.len() < PUBLICATION_LIMIT as usize,
                DestinationUnavailable
            ),
            Self::Pinned(pipeline, revision) => {
                page.retain(|entry| entry.pipeline_id == *pipeline);
                ensure!(
                    matches!(page.as_slice(), [entry]
                    if entry.head_revision_id == *revision && entry.deleted_at_ms.is_none()),
                    DestinationUnavailable
                );
            },
        }
        Ok(page)
    }
}

fn selects(
    declaration: &Declaration,
    pipeline: &str,
    revision: &str,
    source: &str,
) -> bool {
    match (
        &declaration.pipeline_id,
        &declaration.revision_id,
        &declaration.source_id,
    ) {
        (None, None, None) => true,
        (Some(p), Some(r), Some(s)) => {
            p == pipeline && r == revision && s == source
        },
        _ => false,
    }
}

/// Native fields come from the verified upload, never from arbitrary metadata.
pub(crate) fn supplied_field(name: &str) -> bool {
    !matches!(name, "filename" | "sha256" | "size" | "media_type")
}

fn matches_fields(
    fields: &[String],
    input: &BTreeMap<String, String>,
) -> bool {
    let mut keys = fields.iter().filter(|name| supplied_field(name));
    keys.clone().count() == input.len() &&
        keys.all(|name| input.contains_key(name))
}

fn supported(mime: &str) -> bool {
    matches!(
        mime,
        "text/plain" |
            "text/csv" |
            "text/tab-separated-values" |
            "text/markdown" |
            "application/json" |
            "application/x-ndjson" |
            "application/pdf" |
            "application/zip" |
            "image/png" |
            "image/jpeg" |
            "image/webp"
    )
}

fn allowed(decision: Decision) -> Result<bool> {
    match decision {
        Decision::Allow => Ok(true),
        Decision::Deny(
            Denial::Relationship |
            Denial::Conditional |
            Denial::Cedar |
            Denial::Flow,
        ) => Ok(false),
        _ => anyhow::bail!("Ingestion authority unavailable"),
    }
}

fn acquisition_roots(
    mut page: Vec<Pipeline>,
    pipeline: &str,
    revision: &str,
) -> Result<Vec<Pipeline>> {
    let full = page.len() == PUBLICATION_LIMIT as usize;
    page.retain(|entry| entry.pipeline_id == pipeline);
    ensure!(
        page.len() <= 1 && (!full || !page.is_empty()),
        "Indeterminate acquisition publication"
    );
    page.retain(|entry| {
        entry.head_revision_id == revision && entry.deleted_at_ms.is_none()
    });
    Ok(page)
}

fn permits_source(
    floors: &BTreeMap<String, galadril_ontology::authorization::Flow>,
    tenant: &str,
    group: &str,
    classification: &str,
) -> bool {
    use galadril_ontology::Classification;
    use galadril_ontology::authorization::Flow;

    let required = match classification {
        "public" => Classification::Public,
        "internal" => Classification::Internal,
        "restricted" => Classification::Restricted,
        _ => return false,
    };
    floors
        .get(&format!("{tenant}/{group}"))
        .is_some_and(|floor| floor.dominates(&Flow::new(required)))
}

impl GolService {
    /// The deployed ingress floor must preserve the entire source label.
    ///
    /// # Errors
    /// Fails if the GOL runtime is unavailable.
    pub(crate) fn permits_source_classification(
        &self,
        tenant: &str,
        group: &str,
        classification: &str,
    ) -> Result<bool> {
        Ok(permits_source(
            &self.backend()?.profile.ingress_floors,
            tenant,
            group,
            classification,
        ))
    }

    async fn caller<'a>(
        &self,
        tenant: &'a str,
        user: &'a str,
        facts: &'a QueryContext,
    ) -> Result<Caller<'a>> {
        Ok(Caller {
            tenant,
            user,
            facts,
            actor: self.actor(tenant, user).await?,
        })
    }

    async fn check_destination(
        &self,
        caller: &Caller<'_>,
        contract: &IngestionContract,
        generation: &str,
        revision: &str,
        operation: Option<Operation>,
    ) -> Result<bool> {
        let backend = self.backend()?;
        let archive = backend
            .open(caller.tenant, &contract.ontology_id, None)
            .await?;
        let provenance =
            archive.provenance().context("Missing published contract")?;
        if archive.generation().to_string() != generation ||
            provenance.source_revision.as_ref() != revision
        {
            return Ok(false);
        }
        let target = resolve(&archive, &contract.symbol_key)?;
        let state = Arc::new(ExecutionContext::from_inputs(
            &caller.actor.principal(),
            caller.actor.clearance.clone(),
            backend.profile.context_floor.clone(),
        )?);
        let schema = backend.metadata_access(caller.tenant, target.clone())?;
        let request = SnapshotRequest {
            archive: &archive,
            access: &schema,
            actor: &caller.actor,
            state: Arc::clone(&state),
            facts: caller.facts,
            authority: &backend.authority,
            context_flow: &backend.profile.context_floor,
        };
        let snapshot = Snapshot::prepare(request).await?;
        if !allowed(
            archive
                .authorize_checked(&schema, &snapshot, &backend.provider)
                .await?,
        )? {
            return Ok(false);
        }
        let Some(operation) = operation else {
            return Ok(true);
        };
        let (destination, purpose) = match operation {
            Operation::Write => ("registry", "persistence"),
            Operation::Read => ("browser", "ontology_exploration"),
            _ => anyhow::bail!("Unsupported ingestion operation"),
        };
        let access = Access {
            instance: Instance {
                tenant: caller.tenant.into(),
                owner: owner(&target)?.clone(),
                id: format!("ingestion:{}", contract.destination).into(),
            },
            route: Route::new(target, operation),
            destination: destination.parse()?,
            purpose: purpose.parse()?,
        };
        let request = SnapshotRequest {
            archive: &archive,
            access: &access,
            actor: &caller.actor,
            state,
            facts: caller.facts,
            authority: &backend.authority,
            context_flow: &backend.profile.context_floor,
        };
        let evidence = DataSnapshotEvidence::new(revision, None)?;
        let snapshot = Snapshot::prepare_data(request, evidence).await?;
        allowed(
            archive
                .authorize_checked(&access, &snapshot, &backend.provider)
                .await?,
        )
    }

    async fn document_contracts(
        &self,
        caller: &Caller<'_>,
        scope: Option<&str>,
        operation: Operation,
    ) -> Result<Vec<(IngestionContract, String)>> {
        let mut registry = self.registry.clone();
        let publications = registry
            .list_gol_ontologies(ListGolOntologiesRequest {
                tenant_id: caller.tenant.into(),
                limit: 100,
            })
            .await?
            .into_inner();
        let Some(publication) =
            publications.ontologies.into_iter().find(|item| {
                item.ontology_id == DOCUMENT_ONTOLOGY &&
                    item.status == "published"
            })
        else {
            return Ok(Vec::new());
        };
        let generation = publication
            .active_generation
            .context("No document generation")?;
        let revision = publication
            .active_source_revision
            .context("No document revision")?;
        let mut results = Vec::new();
        for contract in IngestionContract::documents()? {
            if scope.is_some_and(|id| id != contract.destination) {
                continue;
            }
            if self
                .check_destination(
                    caller,
                    &contract,
                    &generation,
                    &revision,
                    Some(operation),
                )
                .await?
            {
                let pin = Sha256::digest(serde_json::to_vec(&(
                    caller.tenant,
                    &generation,
                    &revision,
                    &contract,
                ))?);
                results.push((contract, format!("{pin:x}")));
            }
        }
        Ok(results)
    }

    async fn permitted_group(
        &self,
        caller: &Caller<'_>,
        group: &str,
    ) -> Result<bool> {
        let channel = format!("{}/{group}", caller.tenant);
        if !self
            .backend()?
            .profile
            .ingress_floors
            .contains_key(&channel)
        {
            return Ok(false);
        }
        if self
            .auth
            .is_authorized(
                caller.user,
                caller.tenant,
                Permission::Ingest,
                "tenant",
                caller.tenant,
                Some(caller.facts),
            )
            .await?
        {
            return Ok(true);
        }
        self.auth
            .is_authorized(
                caller.user,
                caller.tenant,
                Permission::Ingest,
                "group",
                &channel,
                Some(caller.facts),
            )
            .await
    }

    async fn bind_source(
        &self,
        caller: &Caller<'_>,
        mut source: PublishedIngestion,
        group: &str,
        filter: Option<&Selection<'_>>,
    ) -> Result<Option<Destination>> {
        let binding = self
            .registry
            .clone()
            .get_gol_binding(GetGolBindingRequest {
                tenant_id: caller.tenant.into(),
                pipeline_id: source.pipeline_id.clone(),
                pipeline_revision_id: source.revision_id.clone(),
                block_id: source.block_id.clone(),
            })
            .await?
            .into_inner();
        ensure!(
            binding.head_revision_id == source.revision_id,
            "Stale ingestion binding"
        );
        if binding.pipeline_id != source.pipeline_id &&
            !self
                .auth
                .is_authorized(
                    caller.user,
                    caller.tenant,
                    Permission::Execute,
                    "pipeline",
                    &binding.pipeline_id,
                    Some(caller.facts),
                )
                .await?
        {
            return Ok(None);
        }
        let contract = &mut source.contract;
        if contract.symbol_key.is_empty() &&
            let [symbol] = binding.symbols.as_slice()
        {
            contract.ontology_id = binding.ontology_id.clone();
            contract.symbol_key = symbol.clone();
        }
        if contract.ontology_id != binding.ontology_id ||
            !binding.symbols.contains(&contract.symbol_key)
        {
            return Ok(None);
        }
        contract.validate()?;
        if let Some(chosen) = filter {
            let file = chosen.declared;
            if !source.accepts(
                chosen.key,
                &file.mime,
                u64::try_from(file.size)?,
            ) || !matches_fields(&source.contract.metadata, &file.metadata)
            {
                return Ok(None);
            }
        }
        if !self
            .check_destination(
                caller,
                &source.contract,
                &binding.generation,
                &binding.source_revision,
                None,
            )
            .await?
        {
            return Ok(None);
        }
        let digest = Sha256::digest(serde_json::to_vec(&(
            caller.tenant,
            group,
            &source,
            &binding.generation,
            &binding.source_revision,
            &binding.pipeline_id,
            &binding.block_id,
            &binding.symbols,
        ))?);
        let route = UploadRoute {
            attach_only: source.is_secondary(),
            ontology_id: source.contract.ontology_id.clone(),
            symbol_key: source.contract.symbol_key.clone(),
            generation: binding.generation,
            source_revision: binding.source_revision,
            capability_id: source.source_capability_id,
            capability_version: source.source_capability_version,
            pipeline_id: source.pipeline_id,
            revision_id: source.revision_id,
            source_id: source.source_id,
            block_id: source.block_id,
            fingerprint: format!("{digest:x}"),
        };
        Ok(Some(Destination {
            capability_id: source.capability_id,
            capability_version: source.capability_version,
            contract: source.contract,
            group: Some(group.to_owned()),
            route: Some(route),
        }))
    }

    async fn pipelines_for_upload(
        &self,
        caller: &Caller<'_>,
        requested_group: Option<&str>,
        filter: Option<Selection<'_>>,
        pin: Option<&SourceSpec>,
    ) -> Result<Vec<Destination>> {
        let lookup = Lookup::for_request(filter.as_ref().map(|f| f.declared))?;
        let publications = self
            .registry
            .clone()
            .list_published_pipelines(ListPublishedPipelinesRequest {
                tenant_id: caller.tenant.into(),
                limit: PUBLICATION_LIMIT,
            })
            .await?
            .into_inner()
            .pipelines;
        let mut results = Vec::new();
        let mut roots = lookup.checked(publications)?;
        if let Some(spec) = pin {
            roots = acquisition_roots(
                roots,
                &spec.pipeline_id,
                &spec.revision_id,
            )?;
        }
        for root in roots {
            if !self
                .auth
                .is_authorized(
                    caller.user,
                    caller.tenant,
                    Permission::Execute,
                    "pipeline",
                    &root.pipeline_id,
                    Some(caller.facts),
                )
                .await?
            {
                continue;
            }
            let definition = serde_json::from_slice(&root.definition_json)?;
            let sources = PublishedIngestion::from_pipeline(
                &root.pipeline_id,
                &root.head_revision_id,
                &definition,
            )?;
            for source in sources {
                if pin.is_some_and(|spec| source.source_id != spec.source_id) {
                    continue;
                }
                if filter.is_none() && source.is_secondary() {
                    continue;
                }
                if let Some(chosen) = &filter &&
                    !selects(
                        chosen.declared,
                        &source.pipeline_id,
                        &source.revision_id,
                        &source.source_id,
                    )
                {
                    continue;
                }
                let group = if source.group_id.is_empty() {
                    requested_group.unwrap_or("default")
                } else {
                    &source.group_id
                };
                if requested_group.is_some_and(|id| id != group) ||
                    !self.permitted_group(caller, group).await?
                {
                    continue;
                }
                let group = group.to_owned();
                if let Some(mut item) = self
                    .bind_source(caller, source, &group, filter.as_ref())
                    .await?
                {
                    item.contract.formats.retain(|f| supported(&f.media_type));
                    if !item.contract.formats.is_empty() {
                        results.push(item);
                        if filter.is_none() && results.len() == DISCOVERY_LIMIT
                        {
                            return Ok(results);
                        }
                        ensure!(
                            results.len() <= DISCOVERY_LIMIT,
                            "Ingestion catalog limit exceeded"
                        );
                    }
                }
            }
        }
        Ok(results)
    }

    /// Match the exact publication before applying the discovery limit.
    ///
    /// # Errors
    /// Missing entries on a full publication page are indeterminate.
    pub(crate) async fn acquisition_destinations(
        &self,
        tenant: &str,
        user: &str,
        facts: &QueryContext,
        spec: &SourceSpec,
    ) -> Result<Vec<Destination>> {
        let caller = self.caller(tenant, user, facts).await?;
        sanitize_upload_group(Some(&spec.group))?;
        self.pipelines_for_upload(&caller, Some(&spec.group), None, Some(spec))
            .await
    }

    /// Return only destinations available to this principal, with no protected
    /// source fields.
    ///
    /// # Errors
    /// Fails closed for an invalid identity, missing authority or incomplete
    /// catalog.
    pub(crate) async fn upload_destinations(
        &self,
        tenant: &str,
        user: &str,
        facts: &QueryContext,
        group: Option<&str>,
    ) -> Result<Vec<Destination>> {
        let caller = self.caller(tenant, user, facts).await?;
        if let Some(id) = group {
            sanitize_upload_group(Some(id))?;
        }
        let mut items = self
            .pipelines_for_upload(&caller, group, None, None)
            .await?;
        if group.is_none() {
            for (contract, _) in self
                .document_contracts(&caller, None, Operation::Write)
                .await?
            {
                items.push(Destination {
                    contract,
                    group: None,
                    capability_id: None,
                    capability_version: None,
                    route: None,
                });
            }
        }
        Ok(items)
    }
}

#[async_trait::async_trait]
impl UploadPolicy for GolService {
    async fn resolve(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        group: &str,
        declaration: &Declaration,
        raw_key: &str,
    ) -> Result<UploadRoute> {
        declaration.validate()?;
        ensure!(supported(&declaration.mime), "No inspection profile");
        let caller = self.caller(tenant, user, context).await?;
        let selection = Selection {
            declared: declaration,
            key: raw_key,
        };
        let mut candidates = self
            .pipelines_for_upload(&caller, Some(group), Some(selection), None)
            .await?;
        ensure!(candidates.len() == 1, DestinationUnavailable);
        candidates
            .pop()
            .and_then(|d| d.route)
            .context("No upload destination")
    }

    async fn document(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        claim: DocumentClaim<'_>,
    ) -> Result<String> {
        self.authorize_document(tenant, user, context, claim, Operation::Write)
            .await
    }

    async fn read_pin(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        scope: &str,
    ) -> Result<String> {
        let caller = self.caller(tenant, user, context).await?;
        let mut destinations = self
            .document_contracts(&caller, Some(scope), Operation::Read)
            .await?;
        ensure!(destinations.len() == 1, "Document scope unavailable");
        destinations
            .pop()
            .map(|(_, pin)| pin)
            .context("Document scope unavailable")
    }

    async fn read(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        claim: DocumentClaim<'_>,
    ) -> Result<String> {
        self.authorize_document(tenant, user, context, claim, Operation::Read)
            .await
    }
}
impl GolService {
    async fn authorize_document(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        claim: DocumentClaim<'_>,
        operation: Operation,
    ) -> Result<String> {
        let caller = self.caller(tenant, user, context).await?;
        let mut destinations = self
            .document_contracts(&caller, Some(claim.scope), operation)
            .await?;
        let (contract, pin) =
            destinations.pop().context("Document scope unavailable")?;
        ensure!(
            supported(claim.mime) &&
                contract.accepts(
                    claim.name,
                    claim.mime,
                    u64::try_from(claim.size)?
                ),
            "Document not accepted"
        );
        Ok(pin)
    }
}

#[test]
fn acquisition_requires_a_dominating_tenant_group_floor() {
    use galadril_ontology::Classification;
    use galadril_ontology::authorization::Flow;

    let floors = BTreeMap::from([
        ("north/open".into(), Flow::new(Classification::Public)),
        ("north/team".into(), Flow::new(Classification::Internal)),
        ("south/team".into(), Flow::new(Classification::Restricted)),
    ]);
    for (tenant, group, class, expected) in [
        ("north", "open", "public", true),
        ("north", "open", "internal", false),
        ("north", "open", "restricted", false),
        ("north", "team", "internal", true),
        ("north", "team", "restricted", false),
        ("south", "team", "restricted", true),
        ("south", "team", "internal", true),
        ("south", "team", "unknown", false),
        ("south", "open", "public", false),
    ] {
        assert_eq!(
            permits_source(&floors, tenant, group, class),
            expected,
            "{tenant}/{group}/{class}"
        );
    }
}

#[test]
fn acquisition_missing_from_full_publication_page_remains_indeterminate() {
    let mut page = vec![Pipeline::default(); PUBLICATION_LIMIT as usize];
    assert!(acquisition_roots(page.clone(), "docs", "live").is_err());
    let Some(entry) = page.last_mut() else {
        return;
    };
    entry.pipeline_id = "docs".into();
    entry.head_revision_id = "live".into();
    assert!(
        acquisition_roots(page.clone(), "docs", "live")
            .is_ok_and(|rows| rows.len() == 1)
    );
    assert!(
        acquisition_roots(page, "docs", "old")
            .is_ok_and(|rows| rows.is_empty())
    );
    assert!(
        acquisition_roots(Vec::new(), "docs", "live")
            .is_ok_and(|rows| rows.is_empty())
    );
}
