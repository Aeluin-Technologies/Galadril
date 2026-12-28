//! Re-admit stored values into an active calculation with revocable lineage.

mod analytics;
use std::collections::{BTreeMap, BTreeSet};

pub(super) use analytics::ModelInput;
use anyhow::{Context, Result, ensure};
use galadril_ontology::Reference;
use galadril_ontology::authorization::Operation;
use galadril_ontology::instance::Instance;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

use super::{
    Actor, Dependency, GolService, LabelReceipt, LineageOrigin, Permission,
    QueryContext, RequestedEffect, Worker, reference_key,
};
use crate::application::ports::search_store::{
    ObservationKind, StoredObservation,
};
use crate::application::usecases::instances::Installation;
use crate::application::usecases::pengolo::Principal;

/// A manifest selects existing storage, never credentials, SQL or a tenant.
#[derive(Clone, Deserialize, Serialize)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
pub(super) enum StoredSource {
    Events {
        ids: Vec<String>,
        start_ms: i64,
        end_ms: i64,
        fields: Vec<String>,
    },
    History {
        ids: Vec<String>,
        start_ms: i64,
        end_ms: i64,
        fields: Vec<String>,
    },
    Pipeline {
        pipeline: String,
        step: String,
        run: String,
        fields: Vec<String>,
    },
    Instances {
        installation: Installation,
        ids: Vec<String>,
        fields: Vec<String>,
    },
}

fn validate_selection(ids: &[String], fields: &[String]) -> Result<()> {
    for (items, limit) in [(ids, 64), (fields, 32)] {
        ensure!(
            (1..=limit).contains(&items.len()) &&
                items.iter().all(|key| (1..=512).contains(&key.len()) &&
                    !key.chars().any(char::is_control)) &&
                items.iter().collect::<BTreeSet<_>>().len() == items.len(),
            "Invalid stored selection"
        );
    }
    Ok(())
}

fn column(expression: &str) -> (&str, &str) {
    expression
        .split_once('=')
        .unwrap_or((expression, expression))
}

fn read_fields(fields: &[String]) -> Vec<String> {
    fields
        .iter()
        .map(|field| {
            match column(field).1 {
                "@event_ms" => "event_time",
                name => name,
            }
            .to_owned()
        })
        .collect()
}

fn project(row: &Value, fields: &[String]) -> Result<Value> {
    let mut output = serde_json::Map::new();
    for field in fields {
        let (target, source) = column(field);
        ensure!(
            !target.is_empty() &&
                target.len() <= 128 &&
                !output.contains_key(target),
            "Duplicate or invalid target"
        );
        let value = if source == "@event_ms" {
            let time = chrono::DateTime::parse_from_rfc3339(text(
                row,
                "event_time",
            )?)?;
            Value::String(time.timestamp_millis().to_string())
        } else {
            row.get(source).context("Missing selected field")?.clone()
        };
        output.insert(target.to_owned(), value);
    }
    Ok(Value::Object(output))
}

/// A stored coordinate is pinned by admission, never taken from an event
/// property.
fn approved_row(value: &Value, fields: &[String], id: &str) -> Result<Value> {
    let selected = fields
        .iter()
        .filter(|f| column(f).1 != "@id")
        .cloned()
        .collect::<Vec<_>>();
    let mut row = project(value, &selected)?;
    for field in fields {
        let (alias, selector) = column(field);
        if selector == "@id" {
            let output = row.as_object_mut().context("Missing row")?;
            ensure!(
                !alias.is_empty() &&
                    alias.len() <= 128 &&
                    !output.contains_key(alias),
                "Duplicate or invalid target"
            );
            output.insert(alias.into(), Value::String(id.into()));
        }
    }
    Ok(row)
}

fn text<'a>(row: &'a Value, field: &str) -> Result<&'a str> {
    row.get(field)
        .and_then(Value::as_str)
        .context("Missing signed evidence")
}

fn pin(target: &str, id: &str, revision: String) -> Dependency {
    Dependency {
        ontology: String::new(),
        target: format!("stored:{target}"),
        instance_id: id.to_owned(),
        revision,
        operation: Operation::Read,
    }
}

/// A status-only cache hit does not consume the private investigation.
/// A projected or full read of it must identify exactly one successful row.
fn study_input(effect: &RequestedEffect) -> Result<Option<Dependency>> {
    if effect.destination != "causal_state" ||
        Operation::from(effect.operation) != Operation::Read
    {
        return Ok(None);
    }
    let fields = effect.read_fields()?.collect::<BTreeSet<_>>();
    if !fields.contains("investigation") {
        return Ok(None);
    }
    ensure!(
        ["cache_key", "target", "status"]
            .iter()
            .all(|field| fields.contains(field)),
        "Incomplete study input"
    );
    let value = effect.proposal.as_ref().context("Missing study input")?;
    let entity = text(value, "target")?
        .strip_prefix("entity:")
        .filter(|s| !s.trim().is_empty())
        .context("Missing study subject")?;
    let key = text(value, "cache_key")?;
    let token = effect
        .receipt
        .as_deref()
        .filter(|s| !s.is_empty())
        .context("Unsigned study input")?;
    ensure!(
        text(value, "status")? == "success" &&
            !text(value, "investigation")?.is_empty() &&
            key.len() == 64 &&
            key.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')),
        "Invalid study input"
    );
    Ok(Some(pin(
        "study_input",
        entity,
        format!("{key}:{:x}", Sha256::digest(token.as_bytes())),
    )))
}

fn instance_digest(context: &Value) -> Result<String> {
    Ok(format!(
        "{:x}",
        Sha256::digest(serde_json::to_vec(context)?)
    ))
}

struct Evidence<'a> {
    instance: &'a str,
    key: &'a str,
    encoded: &'a str,
    value: &'a Value,
}

impl<'a> Evidence<'a> {
    fn event(id: &'a str, props: &'a Value) -> Result<Self> {
        Ok(Self {
            instance: id,
            key: text(props, "gol_symbol_key")?,
            encoded: text(props, "gol_receipt")?,
            value: props.get("gol_value").context("Missing event")?,
        })
    }

    fn state(
        row: &'a StoredObservation,
        tenant: &str,
        entity: &str,
    ) -> Result<Self> {
        let props = &row.properties;
        let value = props.get("gol_state_value").context("Missing history")?;
        ensure!(
            text(value, "tenant_id")? == tenant &&
                text(value, "entity_id")? == entity &&
                text(value, "event_id")? == row.event &&
                Some(text(value, "state_type")?) ==
                    row.state_type.as_deref() &&
                chrono::DateTime::parse_from_rfc3339(text(
                    value,
                    "event_time"
                )?)?
                .timestamp_micros() ==
                    row.time_us,
            "Unbound historical state"
        );
        Ok(Self {
            instance: text(props, "gol_state_id")?,
            key: text(props, "gol_state_symbol_key")?,
            encoded: text(props, "gol_state_receipt")?,
            value,
        })
    }
}

impl GolService {
    async fn stored_instance(
        &self,
        actor: &Actor,
        facts: &QueryContext,
        installation: &Installation,
        id: &str,
    ) -> Result<Value> {
        self.scope_instances()?
            .model_context(
                &Principal {
                    tenant: &actor.tenant,
                    user: &actor.subject_id,
                    context: facts,
                },
                installation,
                id,
            )
            .await
    }

    /// Re-evaluate the exact authority retained by an earlier calculation.
    pub(super) async fn recheck_stored(
        &self,
        actor: &Actor,
        facts: &QueryContext,
        dependency: &Dependency,
    ) -> Result<()> {
        ensure!(
            dependency.operation == Operation::Read,
            "Invalid stored operation"
        );
        let id = &dependency.instance_id;
        let kind = match dependency.target.as_str() {
            "stored:event" => "event",
            "stored:entity_state" => "entity_state",
            "stored:pipeline" => "pipeline",
            "stored:study_input" => {
                let service = self
                    .analytics_causal
                    .get()
                    .and_then(std::sync::Weak::upgrade)
                    .context("Study unavailable")?;
                ensure!(
                    service
                        .check_study_input(
                            &actor.tenant,
                            &actor.subject_id,
                            facts,
                            id,
                            &dependency.revision
                        )
                        .await?,
                    "Study input revoked"
                );
                return Ok(());
            },
            "stored:study" => {
                let (run, digest) = dependency
                    .revision
                    .split_once(':')
                    .context("Missing study pin")?;
                let service = self
                    .analytics_causal
                    .get()
                    .and_then(std::sync::Weak::upgrade)
                    .context("Study unavailable")?;
                ensure!(
                    service
                        .study_visible(
                            &actor.tenant,
                            &actor.subject_id,
                            facts,
                            id,
                            run,
                            digest
                        )
                        .await?,
                    "Study access revoked"
                );
                return Ok(());
            },
            "stored:instance" => {
                let (selection, digest): (Installation, String) =
                    serde_json::from_str(&dependency.revision)?;
                let value =
                    self.stored_instance(actor, facts, &selection, id).await?;
                ensure!(instance_digest(&value)? == digest, "Stale instance");
                return Ok(());
            },
            _ => anyhow::bail!("Unknown stored dependency"),
        };
        ensure!(
            self.auth
                .is_authorized(
                    &actor.subject_id,
                    &actor.tenant,
                    Permission::View,
                    kind,
                    id,
                    Some(facts)
                )
                .await?,
            "Stored resource unavailable"
        );
        if kind == "pipeline" {
            let deployed = self
                .registry
                .clone()
                .get_runtime_pipeline(
                    galadril_registry::proto::GetRuntimePipelineRequest {
                        tenant_id: actor.tenant.to_string(),
                        pipeline_id: id.clone(),
                        revision_id: dependency.revision.clone(),
                    },
                )
                .await?
                .into_inner();
            ensure!(
                deployed.pipeline_id == *id &&
                    deployed.head_revision_id == dependency.revision,
                "Stale pipeline"
            );
        }
        Ok(())
    }

    /// Flatten a direct parent into the current read set before any write.
    /// Original revisions remain material even when the worker has advanced.
    pub(super) fn include_study_input(
        &self,
        effect: &RequestedEffect,
        receipt: &mut LabelReceipt,
    ) -> Result<()> {
        if let Some(dependency) = study_input(effect)? {
            receipt.dependencies.insert(dependency);
            self.retain_record_fields(
                receipt,
                &effect.target,
                effect.read_fields()?,
            )?;
        }
        Ok(())
    }

    fn retain_record_fields<'a>(
        &self,
        receipt: &mut LabelReceipt,
        key: &str,
        fields: impl Iterator<Item = &'a str>,
    ) -> Result<()> {
        let (module, _) = key.split_once("::").context("Unknown target")?;
        let ontology = self
            .backend()?
            .authority
            .module_owners
            .get(&module.parse()?)
            .map_or_else(|| module.to_owned(), ToString::to_string);
        Self::record_reads(ontology, receipt, key, fields)
    }

    fn record_reads<'a>(
        ontology: String,
        receipt: &mut LabelReceipt,
        key: &str,
        fields: impl Iterator<Item = &'a str>,
    ) -> Result<()> {
        let Reference::Symbol(symbol) = &receipt.target else {
            anyhow::bail!("Expected signed record")
        };
        ensure!(reference_key(&receipt.target) == key, "Wrong signed target");
        let mut read = Dependency {
            ontology,
            target: key.to_owned(),
            instance_id: receipt.instance_id.clone(),
            revision: receipt.source_revision.clone(),
            operation: Operation::Read,
        };
        receipt.dependencies.insert(read.clone());
        for field in fields {
            read.target = reference_key(
                &galadril_ontology::FieldRef::new(
                    symbol.clone(),
                    field.parse()?,
                )
                .into(),
            );
            receipt.dependencies.insert(read.clone());
        }
        Ok(())
    }

    fn include_observation(
        &self,
        worker: &Worker,
        evidence: &Evidence<'_>,
        fields: &[String],
        mut additions: BTreeSet<Dependency>,
    ) -> Result<()> {
        let backend = self.backend()?;
        let mut receipt =
            backend.signer.as_ref().context("Missing signer")?.verify(
                evidence.encoded,
                &worker.admission.actor.tenant,
                evidence.instance,
                evidence.value,
            )?;
        ensure!(
            fields
                .iter()
                .all(|field| evidence.value.get(field).is_some()),
            "Missing selected field"
        );
        self.retain_record_fields(
            &mut receipt,
            evidence.key,
            fields.iter().map(String::as_str),
        )?;
        worker.admission.context.include_input(&receipt.flow)?;
        // Only pin a leaf investigation. Its immutable receipt is checked
        // before expanding dependencies on release, so a substitution or
        // recursive chain of linked decisions cannot cause recursion.
        if additions.iter().any(|d| d.target == "stored:study") {
            ensure!(
                !receipt
                    .dependencies
                    .iter()
                    .any(|d| d.target == "stored:study"),
                "Nested study pin"
            );
        }
        additions.extend(receipt.dependencies);
        worker.retain_dependencies(additions).map(drop)
    }

    /// Resolve a preregistered graph under the worker's actual subject.
    /// Only the commitment travels to Vision. The receipt and all underlying
    /// access obligations stay within the existing GOL admission.
    pub(super) async fn bind_decision_study(
        &self,
        worker: &Worker,
        link: &mut Value,
    ) -> Result<()> {
        let entity = text(link, "entity")?;
        let run = text(link, "run")?;
        let graph = text(link, "graph")?;
        let actor = &worker.admission.actor;
        let service = self
            .analytics_causal
            .get()
            .and_then(std::sync::Weak::upgrade)
            .context("Study unavailable")?;
        let (_, envelope) = service
            .signed_study(
                &actor.tenant,
                &actor.subject_id,
                &worker.current_facts(),
                entity,
                Some(run),
            )
            .await?
            .context("Study unavailable")?;
        analytics::study::hypothesis(&envelope.gol_value, graph)?;
        let digest =
            format!("{:x}", Sha256::digest(envelope.gol_receipt.as_bytes()));
        self.include_observation(
            worker,
            &Evidence {
                instance: &envelope.gol_id,
                key: &envelope.gol_symbol_key,
                encoded: &envelope.gol_receipt,
                value: &envelope.gol_value,
            },
            &[
                "cache_key".into(),
                "status".into(),
                "target".into(),
                "investigation".into(),
            ],
            BTreeSet::from([pin("study", entity, format!("{run}:{digest}"))]),
        )?;
        let object =
            link.as_object_mut().context("Missing study coordinate")?;
        ensure!(
            object
                .insert("digest".to_owned(), Value::String(digest))
                .is_none(),
            "Unexpected receipt"
        );
        Ok(())
    }

    /// Return the exact event and verified lineage for replay or composition.
    pub(super) async fn admitted_report(
        &self,
        worker: &Worker,
        pipeline: &str,
        step: &str,
        run: &str,
    ) -> Result<(String, Value, LineageOrigin)> {
        let actor = &worker.admission.actor;
        ensure!(
            (1..=128).contains(&pipeline.len()) &&
                self.auth
                    .is_authorized(
                        &actor.subject_id,
                        &actor.tenant,
                        Permission::View,
                        "pipeline",
                        pipeline,
                        Some(&worker.current_facts())
                    )
                    .await?,
            "Pipeline unavailable"
        );
        let (event, props) = self
            .scope_search()?
            .partition_run(&actor.tenant, pipeline, step, run)
            .await?;
        let evidence = Evidence::event(&event, &props)?;
        // A composed report can reach both authorization passes through
        // several nested selectors. Keep each pass off the caller's stack.
        let origin = Box::pin(self.verify_partition_origin(
            (&actor.tenant, &actor.subject_id),
            &worker.current_facts(),
            (&event, evidence.key, evidence.encoded),
            evidence.value,
            (pipeline, step),
        ))
        .await?;
        let additions = BTreeSet::from([
            pin("event", &event, String::new()),
            pin("pipeline", pipeline, origin.pipeline_revision_id.clone()),
        ]);
        self.include_observation(
            worker,
            &evidence,
            &[
                "pipeline_id".into(),
                "step_id".into(),
                "partition_report".into(),
            ],
            additions,
        )?;
        Box::pin(self.recheck_dependencies(
            worker,
            &mut BTreeMap::new(),
            None,
        ))
        .await?;
        let mut report: Value =
            serde_json::from_str(text(evidence.value, "partition_report")?)?;
        let object = report.as_object_mut().context("Invalid report")?;
        object.insert("event_id".into(), json!(&event));
        Ok((event, report, origin))
    }

    async fn selected_observations(
        &self,
        worker: &Worker,
        kind: ObservationKind,
        ids: &[String],
        interval: (i64, i64),
        fields: &[String],
    ) -> Result<Vec<Value>> {
        validate_selection(ids, fields)?;
        let (start, end) = interval;
        ensure!(
            start < end &&
                start >= -62_135_596_800_000 &&
                end <= 253_402_300_800_000,
            "Invalid observation interval"
        );
        let tenant = &worker.admission.actor.tenant;
        let candidates = self
            .scope_search()?
            .store
            .observations(tenant, kind, ids, start, end)
            .await?;
        ensure!(
            (1..=64).contains(&candidates.len()),
            "Observation budget unavailable"
        );
        let mut rows = Vec::new();
        let mut found = BTreeSet::new();
        for row in &candidates {
            let mut pins =
                BTreeSet::from([pin("event", &row.event, String::new())]);
            let (evidence, id) = match (kind, &row.entity) {
                (ObservationKind::Events, None) => {
                    let evidence =
                        Evidence::event(&row.event, &row.properties)?;
                    ensure!(
                        evidence.value.get("partition_report").is_none(),
                        "Expected pipeline selector"
                    );
                    (evidence, &row.event)
                },
                (ObservationKind::History, Some(entity)) => {
                    pins.insert(pin("entity_state", entity, String::new()));
                    (Evidence::state(row, tenant, entity)?, entity)
                },
                _ => anyhow::bail!("Mismatched observation kind"),
            };
            ensure!(
                ids.contains(id) &&
                    (start..end).contains(&row.time_us.div_euclid(1000)),
                "Wrong selection"
            );
            found.insert(id);
            let mut reads = read_fields(fields);
            reads.retain(|field| field != "@id");
            if row.entity.is_some() {
                reads.extend(
                    [
                        "tenant_id",
                        "entity_id",
                        "event_id",
                        "state_type",
                        "event_time",
                    ]
                    .map(str::to_owned),
                );
            }
            self.include_observation(worker, &evidence, &reads, pins)?;
            rows.push(approved_row(evidence.value, fields, id)?);
        }
        ensure!(found.len() == ids.len(), "Incomplete observation selection");
        self.recheck_dependencies(worker, &mut BTreeMap::new(), None)
            .await?;
        Ok(rows)
    }

    /// Resolve a manifest selector after admission. Only selected fields leave
    /// the host.
    pub(super) async fn stored_rows(
        &self,
        worker: &Worker,
        source: &StoredSource,
        isolated: bool,
    ) -> Result<Vec<Value>> {
        match source {
            StoredSource::Events {
                ids,
                start_ms,
                end_ms,
                fields,
            } => {
                self.selected_observations(
                    worker,
                    ObservationKind::Events,
                    ids,
                    (*start_ms, *end_ms),
                    fields,
                )
                .await
            },
            StoredSource::History {
                ids,
                start_ms,
                end_ms,
                fields,
            } => {
                self.selected_observations(
                    worker,
                    ObservationKind::History,
                    ids,
                    (*start_ms, *end_ms),
                    fields,
                )
                .await
            },
            StoredSource::Pipeline {
                pipeline,
                step,
                run,
                fields,
            } => {
                validate_selection(std::slice::from_ref(run), fields)?;
                let (_, report, _) = Box::pin(
                    self.admitted_report(worker, pipeline, step, run),
                )
                .await?;
                ensure!(
                    isolated || report.get("scenario").is_none(),
                    "Simulation input requires an isolated scenario"
                );
                let mut rows =
                    super::result_rows::result_rows(&report, fields)?;
                // GOL integer properties cross the model boundary as exact
                // decimal strings.
                for field in fields {
                    let (alias, selector) = column(field);
                    if selector.starts_with("@table.") {
                        for row in &mut rows {
                            let value = row
                                .get_mut(alias)
                                .context("Missing table column")?;
                            if let Some(number) = value.as_i64() {
                                *value = Value::String(number.to_string());
                            }
                        }
                    }
                }
                Ok(rows)
            },
            StoredSource::Instances {
                installation,
                ids,
                fields,
            } => {
                validate_selection(ids, fields)?;
                let actor = &worker.admission.actor;
                let reads = read_fields(fields);
                let mut rows = Vec::new();
                for id in ids {
                    let context = self
                        .stored_instance(
                            actor,
                            &worker.current_facts(),
                            installation,
                            id,
                        )
                        .await?;
                    let record: Instance = serde_json::from_value(
                        context
                            .pointer("/instances/0")
                            .context("Missing root")?
                            .clone(),
                    )?;
                    ensure!(
                        record.instance_id == *id &&
                            record.tenant_id == actor.tenant.as_ref(),
                        "Unbound instance"
                    );
                    self.include_instance(
                        (&actor.tenant, &actor.subject_id),
                        &worker.current_facts(),
                        &record,
                        &worker.admission.context,
                    )
                    .await?;
                    let revision = serde_json::to_string(&(
                        installation,
                        instance_digest(&context)?,
                    ))?;
                    drop(worker.retain_dependencies(BTreeSet::from([
                        pin("instance", id, revision),
                    ]))?);
                    let selection = self
                        .scope_instances()?
                        .observation_fields(
                            &Principal {
                                tenant: &actor.tenant,
                                user: &actor.subject_id,
                                context: &worker.current_facts(),
                            },
                            installation,
                            &record,
                            &reads,
                        )
                        .await?;
                    rows.push(project(
                        selection
                            .get("fields")
                            .context("Missing approved fields")?,
                        fields,
                    )?);
                }
                self.recheck_dependencies(worker, &mut BTreeMap::new(), None)
                    .await?;
                Ok(rows)
            },
        }
    }
}

#[cfg(test)]
mod tests {
    use anyhow::{Context, Result};
    use serde_json::json;

    use super::{
        Evidence, StoredObservation, StoredSource, instance_digest, project,
        validate_selection,
    };

    #[test]
    fn study_input_retains_the_original_revision_across_descendants()
    -> Result<()> {
        use std::collections::BTreeSet;

        use galadril_ontology::{
            Classification, ModuleVersion, Reference, Version,
        };

        use super::super::{
            Flow, Operation, ReceiptScope, ReceiptSigner, RequestedEffect,
        };

        let signer = ReceiptSigner::new(&[21; 32])?;
        let target: Reference = ModuleVersion::new(
            "fixture.study".parse()?,
            Version::new(1, 0, 0),
        )
        .reference("CausalRun".parse()?)
        .into();
        let key = super::reference_key(&target);
        let mut lineage = BTreeSet::new();
        for generation in 1..=3 {
            let instance = format!("run_{generation}");
            let revision = format!("revision_{generation}");
            let value = json!({"cache_key":format!("{generation:064x}"),"status":"success","target":"entity:e","investigation":"signed"});
            let token = signer
                .batch()
                .prepare(
                    &ReceiptScope {
                        tenant: "tenant_a",
                        target: &target,
                        instance_id: &instance,
                        generation: "abcdef0123456789abcdef0123456789",
                        source_revision: &revision,
                        dependencies: &lineage,
                        lineage: None,
                    },
                    &Flow::new(Classification::Restricted),
                    &value,
                )?
                .publish()?;
            let mut receipt =
                signer.verify(&token, "tenant_a", &instance, &value)?;
            assert!(receipt.dependencies == lineage);
            let mut changed = value.clone();
            *changed
                .get_mut("investigation")
                .context("Missing document")? = json!("replacement");
            assert!(
                signer
                    .verify(&token, "tenant_a", &instance, &changed)
                    .is_err()
            );
            assert!(
                signer
                    .verify(&token, "tenant_b", &instance, &value)
                    .is_err()
            );
            let read: RequestedEffect = serde_json::from_value(json!({
                "operation":"read", "target":key, "purpose":"causal_analysis", "destination":"causal_state",
                "instanceId": instance, "receipt":token, "proposal":value
            }))?;
            receipt.dependencies.insert(
                super::study_input(&read)?
                    .ok_or_else(|| anyhow::anyhow!("Missing input pin"))?,
            );
            super::GolService::record_reads(
                "fixture.study".into(),
                &mut receipt,
                &key,
                read.read_fields()?,
            )?;
            lineage = receipt.dependencies;
            assert_eq!(lineage.len(), 6 * generation);
            assert_eq!(
                lineage
                    .iter()
                    .filter(|d| d.revision == "revision_1" &&
                        d.instance_id == "run_1" &&
                        d.operation == Operation::Read)
                    .count(),
                5
            );
            assert_eq!(
                lineage
                    .iter()
                    .filter(|d| d.target == "stored:study_input")
                    .count(),
                generation
            );
        }
        Ok(())
    }

    #[test]
    fn study_input_requires_the_complete_signed_scope() -> Result<()> {
        let key = "a".repeat(64);
        let mut input = json!({
            "operation":"read", "destination":"causal_state", "purpose":"causal_analysis",
            "target":"sample::CausalRun", "instanceId":"run", "receipt":"signed", "readFields":null,
            "proposal":{"cache_key":key,"target":"entity:e","status":"success","investigation":"private"}
        });
        let pinned = |data: &serde_json::Value| {
            super::study_input(&serde_json::from_value(data.clone())?)
        };
        let parent = pinned(&input)?
            .ok_or_else(|| anyhow::anyhow!("Missing input pin"))?;
        assert_eq!(parent.target, "stored:study_input");
        assert_eq!(parent.instance_id, "e");
        assert!(parent.revision.starts_with(&format!("{key}:")));
        *input.get_mut("operation").context("Missing operation")? =
            json!("write");
        assert!(pinned(&input)?.is_none());
        *input.get_mut("operation").context("Missing operation")? =
            json!("read");
        *input.get_mut("readFields").context("Missing fields")? =
            json!(["status", "target", "cache_key"]);
        assert!(pinned(&input)?.is_none());
        *input.get_mut("readFields").context("Missing fields")? =
            json!(["investigation"]);
        assert!(pinned(&input).is_err());
        *input.get_mut("readFields").context("Missing fields")? =
            json!(["status", "investigation", "cache_key", "target"]);
        assert!(pinned(&input)?.is_some_and(|pin| pin == parent));
        for (field, invalid) in [
            ("status", "skipped"),
            ("target", "entity:"),
            ("target", "pipeline:e"),
            ("cache_key", "bad"),
            ("investigation", ""),
        ] {
            let mut changed = input.clone();
            *changed
                .pointer_mut(&format!("/proposal/{field}"))
                .context("Missing field")? = json!(invalid);
            assert!(pinned(&changed).is_err());
        }
        *input.get_mut("receipt").context("Missing receipt")? =
            serde_json::Value::Null;
        assert!(pinned(&input).is_err());
        Ok(())
    }

    #[test]
    fn observation_ids_use_only_the_admitted_resource_coordinate() -> Result<()>
    {
        let signed = json!({"id":"spoof","kind":"review","event_time":"1970-01-01T00:00:01Z"});
        let fields = ["event=@id", "activity=kind", "tick=@event_ms"]
            .map(str::to_owned);
        assert_eq!(
            super::approved_row(&signed, &fields, "admitted")?,
            json!({"event":"admitted","activity":"review","tick":"1000"})
        );
        for fields in [
            ["id=kind", "id=@id"],
            ["id=@id", "id=@id"],
            ["=kind", "key=@id"],
        ] {
            assert!(
                super::approved_row(
                    &signed,
                    &fields.map(str::to_owned),
                    "admitted"
                )
                .is_err()
            );
        }
        Ok(())
    }

    #[test]
    fn history_rejects_relabelled_events_and_untrusted_state_columns()
    -> Result<()> {
        let mut row = StoredObservation {
            entity: Some("e".to_owned()),
            event: "event".to_owned(),
            state_type: Some("temperature".to_owned()),
            time_us: 1_000_000,
            properties: json!({
                "gol_state_id":"proof-id","gol_state_receipt":"token","gol_state_symbol_key":"sample::State",
                "x":17,"gol_state_value":{"tenant_id":"t","entity_id":"e","event_id":"event","state_type":"temperature","event_time":"1970-01-01T00:00:01+00:00","x":9}
            }),
        };
        let signed = Evidence::state(&row, "t", "e")?;
        assert_eq!(signed.value.get("x"), Some(&json!(9)));
        assert!(Evidence::state(&row, "other", "e").is_err());
        assert!(Evidence::state(&row, "t", "other").is_err());
        row.time_us = 1_000_001;
        assert!(Evidence::state(&row, "t", "e").is_err());
        row.time_us = 1_000_000;
        row.event = "changed".to_owned();
        assert!(Evidence::state(&row, "t", "e").is_err());
        Ok(())
    }

    #[test]
    fn changing_a_related_revision_invalidates_the_entire_projection()
    -> Result<()> {
        let first = json!({"instances":[{"revision":1},{"revision":2}]});
        let second = json!({"instances":[{"revision":1},{"revision":3}]});
        assert_ne!(instance_digest(&first)?, instance_digest(&second)?);
        Ok(())
    }

    #[test]
    fn projections_reject_missing_duplicate_or_unselected_values() -> Result<()>
    {
        let fields = vec!["x".to_owned()];
        assert_eq!(
            project(&json!({"x":3,"private":7}), &fields)?,
            json!({"x":3})
        );
        assert!(project(&json!({"y":1}), &fields).is_err());
        assert!(validate_selection(&["id".into()], &[]).is_err());
        assert!(
            validate_selection(&["id".into(), "id".into()], &fields).is_err()
        );
        assert!(
            validate_selection(&["id".into()], &["x".into(), "x".into()])
                .is_err()
        );
        Ok(())
    }

    #[test]
    fn aliases_require_the_actual_signed_fields_and_unique_destinations()
    -> Result<()> {
        let fields = ["tick=@event_ms".to_owned(), "reading=x".to_owned()];
        let row = json!({"event_time":"1970-01-01T00:00:02.113+01:00","x":42,"reading":7});
        assert_eq!(super::read_fields(&fields), ["event_time", "x"]);
        assert_eq!(
            project(&row, &fields)?,
            json!({"tick":"-3597887","reading":42})
        );
        assert!(project(&json!({"tick":1,"x":2}), &fields).is_err());
        assert!(project(&row, &["x".into(), "x=reading".into()]).is_err());
        Ok(())
    }

    #[test]
    fn stored_selectors_cannot_supply_an_identity_or_query() {
        for kind in ["events", "history"] {
            let mut input = json!({"kind":kind,"ids":["event"],"start_ms":1,"end_ms":2,"fields":["x"]});
            assert!(
                serde_json::from_value::<StoredSource>(input.clone()).is_ok()
            );
            if let Some(fields) = input.as_object_mut() {
                fields.insert("tenant".to_owned(), json!("untrusted"));
            }
            assert!(serde_json::from_value::<StoredSource>(input).is_err());
        }
    }
}
