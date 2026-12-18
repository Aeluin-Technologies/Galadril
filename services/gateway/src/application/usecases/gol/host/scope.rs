//! Resolve a bounded manifest inside the original admission and IFC boundary.
//! No worker-selected paths, principals or queries are accepted on this RPC.

mod inputs;

use std::collections::{BTreeMap, BTreeSet};
use std::sync::atomic::Ordering;

use anyhow::{Context, Result, ensure};
use galadril_registry::proto::GetRuntimePipelineRequest;
use serde::Deserialize;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use uuid::Uuid;

use self::inputs::{Branch, Inputs, Source};
use super::super::runtime::{PartitionRead, PartitionRequest};
use super::sources::{ModelInput, StoredSource};
use super::{
    Dependency, GolService, Lease, MAX_DEPENDENCIES, Operation, Permission,
    RuntimeError, Worker, ingress_floor,
};

const MAX_OBJECT: usize = 1_572_864;
const MAX_MANIFEST: usize = 32_768;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Control {
    galadril_partition: Manifest,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Manifest {
    pipeline: String,
    revision: String,
    step: String,
    request_id: Uuid,
    inputs: Inputs,
    #[serde(default)]
    overrides: BTreeMap<String, String>,
    #[serde(default)]
    scenario: Value,
    #[serde(default)]
    decision: Value,
}

pub(super) fn hexadecimal(value: &str, size: usize) -> bool {
    value.len() == size &&
        value
            .bytes()
            .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
}

impl Manifest {
    fn parse(
        value: &Value,
        pipeline: &str,
        revision: &str,
        step: &str,
    ) -> Result<Self> {
        let Control {
            galadril_partition: spec,
        } = serde_json::from_value(value.clone())?;
        ensure!(
            spec.pipeline == pipeline &&
                spec.revision == revision &&
                spec.step == step &&
                !spec.request_id.is_nil() &&
                spec.overrides.len() <= 128 &&
                spec.overrides.iter().all(|(k, v)| hexadecimal(k, 32) &&
                    matches!(v.as_str(), "split" | "merge" | "keep")),
            "Invalid partition control"
        );
        let scenario = value.pointer("/galadril_partition/scenario").is_some();
        let decision = value.pointer("/galadril_partition/decision").is_some();
        if scenario || decision {
            ensure!(
                spec.overrides.is_empty() &&
                    matches!(&spec.inputs, Inputs::Replay(branches) if branches.len() == 1) &&
                    scenario != decision,
                "Expected one pinned replay and one command"
            );
        }
        if decision {
            super::decision::validate(&spec.decision)?;
        }
        if scenario {
            ensure!(
                spec.scenario.as_object().is_some_and(|obj| obj.len() == 1) &&
                    spec.scenario
                        .get("variants")
                        .and_then(Value::as_array)
                        .is_some_and(|arms| (1..=8).contains(&arms.len())),
                "Scenario changes require exactly one pinned replay"
            );
        }
        Ok(spec)
    }
}

/// Enforces the same replay envelope at staging and execution. Only the
/// latter can resolve the signed revision and reauthorize the pinned run.
pub(crate) fn validate_scenario_replay(body: &str) -> Result<()> {
    ensure!(body.len() <= MAX_MANIFEST, "Oversized replay control");
    let value: Value =
        serde_json::from_str(body).context("Invalid replay control")?;
    let fields = value
        .get("galadril_partition")
        .context("Missing partition control")?;
    let field = |key: &str| {
        fields
            .get(key)
            .and_then(Value::as_str)
            .filter(|text| !text.trim().is_empty())
            .context("Missing replay coordinate")
    };
    let spec = Manifest::parse(
        &value,
        field("pipeline")?,
        field("revision")?,
        field("step")?,
    )?;
    ensure!(
        !spec.scenario.is_null() || !spec.decision.is_null(),
        "Missing replay control"
    );
    Ok(())
}

fn raw_group<'a>(tenant: &str, key: &'a str) -> Result<&'a str> {
    ensure!(
        key.len() <= 1024 &&
            !key.chars().any(char::is_control) &&
            key.split('/').all(|part| !matches!(part, "" | "." | "..")),
        "Invalid raw key"
    );
    let (group, _) = key
        .strip_prefix(&format!("{tenant}/raw/"))
        .and_then(|path| path.split_once('/'))
        .context("Invalid source")?;
    Ok(group)
}

#[derive(Default)]
struct Rows {
    values: Vec<Value>,
    bytes: usize,
}

impl Rows {
    fn extend(&mut self, values: Vec<Value>) -> Result<()> {
        ensure!(
            !values.is_empty() &&
                self.values.len() + values.len() <= 16_384 &&
                values.iter().all(Value::is_object),
            "Invalid partition rows"
        );
        self.bytes += serde_json::to_vec(&values)?.len();
        ensure!(self.bytes <= MAX_OBJECT, "Partition budget exceeded");
        self.values.extend(values);
        Ok(())
    }
}

#[derive(Deserialize)]
struct Published {
    pipeline: Vec<Step>,
}

#[derive(Deserialize)]
struct Step {
    step: String,
    #[serde(rename = "type")]
    kind: String,
    capability_id: Option<String>,
    #[serde(default)]
    input_from: Vec<String>,
    #[serde(default)]
    ontology_required: bool,
    #[serde(default)]
    params: Value,
}

impl Published {
    /// Resolve a manifest addressed to the signed parent only for a native,
    /// same-symbol investigation on its immediate, published outgoing edge.
    fn consumer(
        &self,
        block: &str,
        producer: Option<&str>,
    ) -> Result<(&Step, &str)> {
        let step = self
            .pipeline
            .iter()
            .find(|item| item.step == block)
            .context("Missing step")?;
        ensure!(
            step.capability_id.is_none() && step.ontology_required,
            "Invalid consumer"
        );
        let parent = self.pipeline.iter().find(|candidate| {
            Some(candidate.step.as_str()) == producer &&
                matches!(step.input_from.as_slice(), [source] if source == &candidate.step) &&
                step.kind == "inference" &&
                candidate.kind == "inference" &&
                candidate.ontology_required &&
                candidate.capability_id.is_none() &&
                candidate.params.pointer("/partition/discovery").is_some_and(Value::is_object) &&
                candidate.params.get("investigate") == Some(&Value::Bool(true)) &&
                candidate.params.get("gol_symbol_key").is_some_and(|key| {
                    key.is_string() && Some(key) == step.params.get("gol_symbol_key")
                })
        });
        let owner =
            parent.map_or(step.step.as_str(), |item| item.step.as_str());
        Ok((step, owner))
    }
}

#[derive(Deserialize)]
struct Selection {
    node: String,
    pipeline: String,
    revision: String,
    step: String,
    run_id: String,
    #[serde(default)]
    previous_runs: Vec<String>,
    measurement: Option<Measurement>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Measurement {
    table: String,
    columns: Vec<String>,
}

impl Measurement {
    fn project(&self, source: &Value) -> Result<Value> {
        ensure!(
            (1..=32).contains(&self.columns.len()) &&
                !self.table.contains('.'),
            "Invalid measurement selection"
        );
        let fields = self
            .columns
            .iter()
            .map(|name| format!("{name}=@table.{}.{name}", self.table))
            .collect::<Vec<_>>();
        let rows = super::result_rows::result_rows(source, &fields)?;
        ensure!(
            matches!(rows.as_slice(), [Value::Object(row)] if row.values().all(Value::is_number)),
            "Expected a single numeric measurement"
        );
        Ok(json!({(self.table.clone()):rows}))
    }
}

impl Selection {
    /// Project only the pinned observation after verifying the complete signed
    /// report.
    fn project(&self, report: &mut Value) -> Result<()> {
        ensure!(
            report.get("scenario").is_none(),
            "Simulation cannot be used as an observation"
        );
        let nodes = report
            .get("nodes")
            .and_then(Value::as_array)
            .filter(|nodes| (1..=512).contains(&nodes.len()))
            .context("Missing nodes")?;
        let mut matches = nodes.iter().enumerate().filter(|(_, node)| {
            node.get("key").and_then(Value::as_str) == Some(self.node.as_str())
        });
        let (index, selected) =
            matches.next().context("Missing observation")?;
        ensure!(matches.next().is_none(), "Ambiguous observation");
        let tables = self
            .measurement
            .as_ref()
            .map(|measurement| {
                measurement.project(if index == 0 { report } else { selected })
            })
            .transpose()?;
        report
            .as_object_mut()
            .context("Expected report")?
            .remove("tables");
        let nodes = report
            .get_mut("nodes")
            .and_then(Value::as_array_mut)
            .context("Expected nodes")?;
        for node in nodes.iter_mut() {
            node.as_object_mut()
                .context("Expected node")?
                .remove("tables");
        }
        if let Some(tables) = tables {
            let target = if index == 0 {
                report
            } else {
                report
                    .get_mut("nodes")
                    .and_then(|values| values.get_mut(index))
                    .context("Missing observation")?
            };
            target
                .as_object_mut()
                .context("Expected observation")?
                .insert("tables".to_owned(), tables);
        }
        Ok(())
    }

    fn validate(&self) -> Result<()> {
        let mut ids = BTreeSet::new();
        ensure!(
            hexadecimal(&self.node, 32) &&
                self.previous_runs.len() <= 31 &&
                self.previous_runs
                    .iter()
                    .chain(std::iter::once(&self.run_id))
                    .all(|run| hexadecimal(run, 64) && ids.insert(run)),
            "Invalid run selection"
        );
        Ok(())
    }
}

impl GolService {
    pub(crate) async fn runtime_partition(
        &self,
        request: PartitionRequest,
    ) -> Result<Value, RuntimeError> {
        self.partition_operation(request).await.map_err(|error| {
            let failure = super::worker_runtime_failure(&error);
            tracing::warn!(event.name="gol.partition.denied",reason=?failure);
            failure
        })
    }

    async fn partition_operation(
        &self,
        request: PartitionRequest,
    ) -> Result<Value> {
        let worker = self.worker(
            &request.admission,
            &request.tenant_id,
            &request.source_object_id,
        )?;
        let _boundary = self.worker_boundary(&worker).await?;
        ensure!(
            worker.accepts_effect(false)? &&
                worker
                    .sealed
                    .lock()
                    .map_err(|_| RuntimeError::Unavailable)?
                    .is_none(),
            "Sealed worker"
        );
        let lease = worker
            .leases
            .lock()
            .map_err(|_| RuntimeError::Unavailable)?
            .get(&request.context_id)
            .cloned()
            .context("Missing lease")?;
        ensure!(
            lease.execution_metadata_opened.load(Ordering::Acquire) &&
                lease.pipeline == request.pipeline_id &&
                lease.revision == request.pipeline_revision_id &&
                lease.block == request.block_id,
            "Wrong partition scope"
        );
        self.verify_worker(&worker, &lease.pipeline).await?;
        self.recheck_effect_binding(&request.tenant_id, &lease)
            .await?;
        let producer = worker
            .resume
            .as_ref()
            .filter(|s| s.exact_handoff)
            .and_then(|s| s.producer.as_deref());
        let graph = self.partition_graph(&request.tenant_id, &lease).await?;
        let (step, owner) = graph.consumer(&lease.block, producer)?;
        let result = match request.partition_read {
            PartitionRead::Scope => {
                ensure!(
                    step.kind == "inference" &&
                        step.params
                            .get("partition")
                            .is_some_and(Value::is_object),
                    "Not partition inference"
                );
                let scan = step
                    .params
                    .pointer("/partition/discovery")
                    .is_some_and(Value::is_object);
                self.resolve_manifest(
                    &worker,
                    &lease,
                    owner,
                    scan,
                    step.params.get("scenario"),
                )
                .await?
            },
            PartitionRead::Result => {
                let selected: Selection = serde_json::from_value(
                    step.params
                        .get("partition_input")
                        .context("Missing input")?
                        .clone(),
                )?;
                self.selected_reports(&worker, &selected).await?
            },
        };
        self.recheck_dependencies(&worker, &mut BTreeMap::new(), None)
            .await?;
        self.recheck_effect_binding(&request.tenant_id, &lease)
            .await?;
        self.verify_worker(&worker, &lease.pipeline).await?;
        ensure!(
            serde_json::to_vec(&result)?.len() <= 2 * 1024 * 1024,
            "Scope too large"
        );
        Ok(result)
    }

    async fn selected_reports(
        &self,
        worker: &Worker,
        selected: &Selection,
    ) -> Result<Value> {
        selected.validate()?;
        let (_, mut report, origin) = self
            .admitted_report(
                worker,
                &selected.pipeline,
                &selected.step,
                &selected.run_id,
            )
            .await?;
        ensure!(
            origin.pipeline_revision_id == selected.revision,
            "Stale result"
        );
        selected.project(&mut report)?;
        if !selected.previous_runs.is_empty() {
            let series = report
                .pointer("/discovery/series")
                .and_then(Value::as_str)
                .context("Expected discovery")?;
            let mut history = Vec::with_capacity(selected.previous_runs.len());
            for run in &selected.previous_runs {
                let (_, mut prior, producer) = self
                    .admitted_report(
                        worker,
                        &selected.pipeline,
                        &selected.step,
                        run,
                    )
                    .await?;
                ensure!(
                    producer.pipeline_revision_id == selected.revision &&
                        producer.subject_id == origin.subject_id &&
                        producer.issuer == origin.issuer &&
                        prior
                            .pointer("/discovery/series")
                            .and_then(Value::as_str) ==
                            Some(series),
                    "Incompatible discovery history"
                );
                selected.project(&mut prior)?;
                history.push(prior);
            }
            ensure!(
                report
                    .as_object_mut()
                    .context("Invalid report")?
                    .insert("previous".to_owned(), Value::Array(history))
                    .is_none(),
                "Ambiguous history"
            );
        }
        Ok(report)
    }

    async fn partition_graph(
        &self,
        tenant: &str,
        lease: &Lease,
    ) -> Result<Published> {
        let publication = self
            .registry
            .clone()
            .get_runtime_pipeline(GetRuntimePipelineRequest {
                tenant_id: tenant.to_owned(),
                pipeline_id: lease.pipeline.clone(),
                revision_id: lease.revision.clone(),
            })
            .await?
            .into_inner();
        ensure!(
            publication.head_revision_id == lease.revision &&
                publication.pipeline_id == lease.pipeline,
            "Stale step"
        );
        let graph: Published =
            serde_json::from_slice(&publication.definition_json)?;
        if graph
            .pipeline
            .iter()
            .any(|step| step.params.get("scenario").is_some())
        {
            // Older releases may predate the isolation rule.
            galadril_registry::semantics::validate_pipeline_structure(
                &serde_json::from_slice(&publication.definition_json)?,
            )?;
        }
        Ok(graph)
    }

    async fn read_raw_rows(
        &self,
        worker: &Worker,
        key: &str,
        pin: Option<&str>,
        expected_digest: Option<&str>,
        limit: usize,
    ) -> Result<Value> {
        let actor = &worker.admission.actor;
        let backend = self.backend()?;
        let group = raw_group(&actor.tenant, key)?;
        let floor = ingress_floor(
            &backend.profile.ingress_floors,
            &actor.tenant,
            group,
        )
        .context("Unknown source classification")?;
        worker
            .admission
            .context
            .include_input(&floor.join(&backend.profile.context_floor))?;
        ensure!(
            self.auth
                .is_authorized(
                    &actor.subject_id,
                    &actor.tenant,
                    Permission::View,
                    "raw",
                    key,
                    Some(&worker.facts)
                )
                .await?,
            "Raw read denied"
        );
        let object = backend
            .client
            .get_object()
            .bucket(&backend.raw_bucket)
            .key(key)
            .range(format!("bytes=0-{limit}"))
            .set_if_match(pin.map(str::to_owned))
            .send()
            .await
            .map_err(|_| RuntimeError::Denied)?;
        let meta = object.metadata().context("Missing source provenance")?;
        let revision = object.e_tag().context("Missing revision")?.to_owned();
        ensure!(
            meta.get("tenant")
                .is_some_and(|t| t == actor.tenant.as_ref()) &&
                meta.get("authz-origin").is_some_and(|v| v == "gateway") &&
                meta.get("authz-gol-admission")
                    .is_some_and(|v| !v.is_empty()) &&
                pin.is_none_or(|p| p == revision) &&
                object
                    .content_length()
                    .and_then(|n| usize::try_from(n).ok())
                    .is_some_and(|n| (1..=limit).contains(&n)),
            "Invalid source"
        );
        let data = object.body.collect().await?.into_bytes();
        ensure!(data.len() <= limit, "Input exceeds quota");
        if let Some(expected) = expected_digest {
            ensure!(
                format!("{:x}", Sha256::digest(&data)) == expected,
                "Observation digest mismatch"
            );
        }
        let mut deps = worker
            .dependencies
            .lock()
            .map_err(|_| RuntimeError::Unavailable)?;
        deps.insert(Dependency {
            ontology: String::new(),
            target: String::new(),
            instance_id: format!("raw:{key}"),
            revision,
            operation: Operation::Read,
        });
        ensure!(deps.len() <= MAX_DEPENDENCIES, "Dependency limit");
        Ok(serde_json::from_slice(&data)?)
    }

    async fn load_inputs(
        &self,
        worker: &Worker,
        inputs: Vec<Source>,
        isolated: bool,
    ) -> Result<Rows> {
        let mut seen = BTreeSet::new();
        let mut rows = Rows::default();
        for input in inputs {
            let values = match input {
                Source::Raw(key) => {
                    ensure!(seen.insert(key.clone()), "Duplicate object");
                    let raw = self
                        .read_raw_rows(
                            worker,
                            &key,
                            None,
                            None,
                            MAX_OBJECT - rows.bytes,
                        )
                        .await?;
                    match raw {
                        Value::Array(items) => items,
                        value => vec![value],
                    }
                },
                Source::Analytical(input) => {
                    self.selected_analytical_rows(worker, &input, isolated)
                        .await?
                },
                Source::Stored(source) => {
                    self.stored_rows(worker, &source, isolated).await?
                },
            };
            rows.extend(values)?;
        }
        Ok(rows)
    }

    async fn resolve_manifest(
        &self,
        worker: &Worker,
        lease: &Lease,
        owner: &str,
        scan: bool,
        scenario: Option<&Value>,
    ) -> Result<Value> {
        let admission = &worker.admission;
        let source = admission
            .input
            .source_object_id
            .strip_prefix("raw:")
            .context("Invalid manifest")?;
        let control = self
            .read_raw_rows(
                worker,
                source,
                Some(&admission.input.revision),
                None,
                if scan || owner != lease.block {
                    MAX_OBJECT
                } else {
                    MAX_MANIFEST
                },
            )
            .await?;
        if let Value::Array(values) = control {
            ensure!(scan || owner != lease.block, "Expected manifest");
            let mut rows = Rows::default();
            rows.extend(values)?;
            return Ok(json!({
                "rows":rows.values, "prior":null, "branches":[],
                "request_id":null, "overrides":{}
            }));
        }
        ensure!(
            serde_json::to_vec(&control)?.len() <= MAX_MANIFEST,
            "Invalid manifest"
        );
        let manifest = Manifest::parse(
            &control,
            &lease.pipeline,
            &lease.revision,
            owner,
        )?;
        let isolated = scenario.is_some() && owner == lease.block;
        if !manifest.scenario.is_null() {
            ensure!(isolated, "Scenario replay outside isolated step");
            galadril_registry::semantics::validate_scenario_replay(
                scenario.context("Missing scenario")?,
                &manifest.scenario,
            )?;
        }
        let learning = !manifest.decision.is_null();
        if learning {
            ensure!(
                isolated &&
                    scenario
                        .and_then(|plan| plan.get("optimization"))
                        .is_some_and(Value::is_object),
                "Decision requires published optimization"
            );
        }
        let (rows, mut priors) = match manifest.inputs {
            Inputs::Sources(sources) => (
                self.load_inputs(worker, sources, isolated).await?,
                Vec::new(),
            ),
            Inputs::Replay(branches) => {
                self.restore_branches(
                    worker,
                    lease,
                    owner,
                    branches,
                    isolated,
                    &manifest.decision,
                )
                .await?
            },
        };
        if owner != lease.block {
            return Ok(json!({
                "rows":rows.values, "prior":null, "branches":[],
                "request_id":manifest.request_id, "overrides":{}
            }));
        }
        let prior = if priors.is_empty() {
            None
        } else {
            Some(priors.remove(0))
        };
        let mut response = json!({
            "rows":rows.values, "prior":prior, "branches":priors,
            "request_id":manifest.request_id, "overrides":manifest.overrides
        });
        if !manifest.scenario.is_null() {
            response
                .as_object_mut()
                .context("Expected scope")?
                .insert("scenario".to_owned(), manifest.scenario);
        }
        if learning {
            let mut decision = manifest.decision;
            if let Some(link) = decision.get_mut("study") {
                self.bind_decision_study(worker, link).await?;
            }
            if let Some(key) = decision.get("key").and_then(Value::as_str) {
                let digest = decision
                    .get("sha256")
                    .and_then(Value::as_str)
                    .context("Missing digest")?;
                let rows = self
                    .read_raw_rows(
                        worker,
                        key,
                        None,
                        Some(digest),
                        MAX_MANIFEST,
                    )
                    .await?;
                super::decision::check_rows(&rows)?;
                let fields = decision
                    .as_object_mut()
                    .context("Missing decision fields")?;
                fields.remove("key");
                fields.insert("rows".to_owned(), rows);
            }
            response
                .as_object_mut()
                .context("Expected scope")?
                .insert("decision".to_owned(), decision);
        }
        Ok(response)
    }

    async fn restore_branches(
        &self,
        worker: &Worker,
        lease: &Lease,
        owner: &str,
        branches: Vec<Branch>,
        isolated: bool,
        decision: &Value,
    ) -> Result<(Rows, Vec<Value>)> {
        let mut priors = Vec::with_capacity(branches.len());
        let mut initial = None;
        for branch in branches {
            let (report, origin) = self
                .replay_report(
                    worker,
                    lease,
                    owner,
                    &branch.run_id,
                    &branch.data_digest,
                )
                .await?;
            ensure!(
                report.get("scenario").is_some() == isolated,
                "Replay scope mismatch"
            );
            if isolated {
                super::result_rows::scenario_record(&report)?;
            }
            if !decision.is_null() {
                let register = decision.get("kind").and_then(Value::as_str) ==
                    Some("register");
                ensure!(
                    report
                        .pointer("/scenario/optimization")
                        .is_some_and(Value::is_object) &&
                        register != report.get("decision").is_some(),
                    "Wrong decision predecessor"
                );
            } else {
                ensure!(
                    report.get("decision").is_none(),
                    "Expected decision command"
                );
            }
            if report.get("base_run").is_none() {
                initial = Some(origin);
            }
            priors.push(report);
        }
        let (base, digest) = common_base(&priors)?;
        let origin = if let Some(origin) = initial {
            origin
        } else {
            self.replay_report(worker, lease, owner, base, digest)
                .await?
                .1
        };
        let original = self
            .read_raw_rows(
                worker,
                origin
                    .source_object_id
                    .strip_prefix("raw:")
                    .context("Missing origin")?,
                Some(&origin.source_revision),
                MAX_OBJECT,
            )
            .await?;
        let rows = if let Value::Array(values) = original {
            let mut rows = Rows::default();
            rows.extend(values)?;
            rows
        } else {
            let base = Manifest::parse(
                &original,
                &lease.pipeline,
                &lease.revision,
                owner,
            )?;
            let Inputs::Sources(sources) = base.inputs else {
                anyhow::bail!("Nested replay");
            };
            self.load_inputs(worker, sources, isolated).await?
        };
        Ok((rows, priors))
    }

    async fn replay_report(
        &self,
        worker: &Worker,
        lease: &Lease,
        owner: &str,
        run_id: &str,
        data_digest: &str,
    ) -> Result<(Value, super::LineageOrigin)> {
        ensure!(
            hexadecimal(run_id, 64) && hexadecimal(data_digest, 64),
            "Invalid replay"
        );
        let (_, report, origin) = self
            .admitted_report(worker, &lease.pipeline, owner, run_id)
            .await?;
        ensure!(
            report.get("data_digest").and_then(Value::as_str) ==
                Some(data_digest) &&
                origin.pipeline_revision_id == lease.revision &&
                origin.subject_id ==
                    worker.admission.actor.subject_id.as_ref() &&
                origin.issuer == worker.admission.actor.issuer.as_ref(),
            "Different replay scope"
        );
        Ok((report, origin))
    }
}

fn common_base(reports: &[Value]) -> Result<(&str, &str)> {
    fn coordinates(report: &Value) -> Result<(&str, &str)> {
        let base = report
            .get("base_run")
            .or_else(|| report.get("run_id"))
            .and_then(Value::as_str)
            .context("Missing base")?;
        let data = report
            .get("data_digest")
            .and_then(Value::as_str)
            .context("Missing digest")?;
        Ok((base, data))
    }
    let base = coordinates(reports.first().context("Missing replay")?)?;
    for report in reports.iter().skip(1) {
        ensure!(coordinates(report)? == base, "Unrelated branches");
    }
    Ok(base)
}

#[cfg(test)]
mod tests {
    use anyhow::Context;
    use serde_json::json;

    use super::{Manifest, Rows, raw_group};

    #[test]
    fn only_a_direct_authorized_investigation_inherits_the_source_scope()
    -> anyhow::Result<()> {
        let mut published: super::Published = serde_json::from_value(
            json!({"pipeline":[
              {"step":"scan","type":"inference","ontology_required":true,"params":{"investigate":true,"gol_symbol_key":"analysis::Input","partition":{"discovery":{}}}},
              {"step":"measure","type":"inference","input_from":["scan"],"ontology_required":true,"params":{"gol_symbol_key":"analysis::Input","partition":{}}}
            ]}),
        )?;
        assert_eq!(published.consumer("measure", Some("scan"))?.1, "scan");
        for other in [None, Some("forged")] {
            assert_eq!(published.consumer("measure", other)?.1, "measure");
        }
        published
            .pipeline
            .last_mut()
            .context("missing measure")?
            .params =
            json!({"gol_symbol_key":"analysis::Different","partition":{}});
        assert_eq!(published.consumer("measure", Some("scan"))?.1, "measure");
        Ok(())
    }

    #[test]
    fn causal_table_input_transfers_only_one_numeric_observation()
    -> anyhow::Result<()> {
        let selection: super::Selection = serde_json::from_value(
            json!({"pipeline":"p","revision":"r","step":"s","node":"b".repeat(32),"run_id":"a".repeat(64),"measurement":{"table":"summary","columns":["count"]}}),
        )?;
        let mut report = json!({"nodes":[{"key":"b".repeat(32)}],"tables":{"summary":[{"count":3,"private":"note"}],"other":[{"a":1}]},"run_id":"run"});
        selection.project(&mut report)?;
        assert_eq!(
            report,
            json!({"nodes":[{"key":"b".repeat(32)}],"tables":{"summary":[{"count":3}]},"run_id":"run"})
        );
        for rows in [
            json!([{"other":1}]),
            json!([{"count":true}]),
            json!([{"count":1},{"count":2}]),
        ] {
            let mut candidate = json!({"nodes":[{"key":"b".repeat(32)}],"tables":{"summary":rows}});
            assert!(selection.project(&mut candidate).is_err());
        }
        Ok(())
    }

    #[test]
    fn causal_table_selection_drops_unrelated_grains_at_all_depths()
    -> anyhow::Result<()> {
        let root = "b".repeat(32);
        let child = "c".repeat(32);
        let mut selected: super::Selection = serde_json::from_value(
            json!({"pipeline":"p","revision":"r","step":"s","node":child,"run_id":"a".repeat(64),"measurement":{"table":"summary","columns":["count"]}}),
        )?;
        let original = json!({"tables":{"summary":[{"count":3}]},"nodes":[{"key":root},{"key":child,"parent":root,"tables":{"summary":[{"count":1,"private":"note"}]}},{"key":"d".repeat(32),"parent":root,"tables":{"summary":[{"count":2}]}}]});
        let mut report = original.clone();
        selected.project(&mut report)?;
        assert_eq!(
            report.pointer("/nodes/1/tables"),
            Some(&json!({"summary":[{"count":1}]}))
        );
        assert!(report.get("tables").is_none());
        assert!(report.pointer("/nodes/2/tables").is_none());
        selected.measurement = None;
        let mut plain = original;
        selected.project(&mut plain)?;
        assert!(plain.get("tables").is_none());
        assert!(plain.pointer("/nodes/1/tables").is_none());
        Ok(())
    }

    #[test]
    fn signed_history_rejects_repeated_or_malformed_coordinates()
    -> anyhow::Result<()> {
        let mut selected: super::Selection = serde_json::from_value(json!({
            "pipeline":"p","revision":"r","step":"s","node":"b".repeat(32),"run_id":"a".repeat(64)
        }))?;
        selected.validate()?;
        selected.previous_runs.push("b".repeat(64));
        selected.validate()?;
        for invalid in ["bad".into(), "a".repeat(64), "b".repeat(64)] {
            selected.previous_runs = vec!["b".repeat(64), invalid];
            assert!(selected.validate().is_err());
        }
        Ok(())
    }

    #[test]
    fn replay_cannot_mix_identical_values_from_different_origins()
    -> anyhow::Result<()> {
        let base = json!({"run_id":"a","data_digest":"data"});
        let branch = json!({"run_id":"b","base_run":"a","data_digest":"data"});
        let unrelated = json!({"run_id":"c","data_digest":"data"});
        assert_eq!(
            super::common_base(&[base, branch.clone()])?,
            ("a", "data")
        );
        assert!(super::common_base(&[branch, unrelated]).is_err());
        Ok(())
    }

    #[test]
    fn analytical_inputs_bind_ordinals_to_a_read_only_stored_selector()
    -> anyhow::Result<()> {
        let control = |source: serde_json::Value,
                       indices: serde_json::Value| {
            json!({
                "galadril_partition":{
                    "pipeline":"p","revision":"r","step":"s",
                    "request_id":"4f9a2c01-c30b-4be2-a9ef-89c27eae368c",
                    "inputs":[{"kind":"analytical","snapshot":"a".repeat(64),
                        "input":source,"indices":indices,"fields":["reading=v"]}]
                }
            })
        };
        let read = |source, indices| {
            Manifest::parse(&control(source, indices), "p", "r", "s")
        };
        let events = json!({"kind":"events","ids":["event"],"start_ms":0,"end_ms":8,"fields":["v=value"],"symbol":"m::T","revision":"r"});
        read(events.clone(), json!([0]))?;
        for invalid in [json!([]), json!([1, 1]), json!([512])] {
            assert!(read(events.clone(), invalid).is_err());
        }
        let mut spoof = events;
        if let Some(fields) = spoof.as_object_mut() {
            fields.insert("tenant".into(), json!("other"));
        }
        assert!(read(spoof, json!([0])).is_err());
        assert!(read(json!({"kind":"causal","ids":["e"],"fields":["v=causal_links"]}),json!([0])).is_err());
        Ok(())
    }

    #[test]
    fn inline_scenarios_require_bounded_pinned_controls() -> anyhow::Result<()>
    {
        let control = json!({"galadril_partition":{
            "pipeline":"flow","revision":"a".repeat(64),"step":"infer",
            "request_id":"4f9a2c01-c30b-4be2-a9ef-89c27eae368c",
            "inputs":[{"kind":"replay","run_id":"b".repeat(64),"data_digest":"c".repeat(64)}],
            "scenario":{"variants":[{"name":"alternative","changes":[{"variable":"x","value":2}]}]}
        }}).to_string();
        super::validate_scenario_replay(&control)?;
        for body in [
            "{}".to_owned(),
            control.replace("replay", "raw"),
            control.replace("scenario", "overrides"),
            control.replace("alternative", &"d".repeat(super::MAX_MANIFEST)),
            control.replace("infer", " "),
        ] {
            assert!(super::validate_scenario_replay(&body).is_err());
        }
        Ok(())
    }

    #[test]
    fn decision_staging_requires_one_immutable_parent() -> anyhow::Result<()> {
        let replay = json!({"kind":"replay","run_id":"a".repeat(64),"data_digest":"b".repeat(64)});
        let approve = json!({"version":1,"kind":"approve","candidate":"c2","reason":"lower cost"});
        let raw = json!({"version":1,"kind":"observe","key":"org/raw/group/events.json","sha256":"c".repeat(64)});
        let check = |decision: &serde_json::Value,
                     extra: serde_json::Value| {
            let mut manifest = json!({
                "pipeline":"p","revision":"r","step":"s",
                "request_id":"4f9a2c01-c30b-4be2-a9ef-89c27eae368c",
                "inputs":[replay],"decision":decision
            });
            if let (Some(fields), Some(more)) =
                (manifest.as_object_mut(), extra.as_object())
            {
                fields.extend(more.clone());
            }
            super::validate_scenario_replay(
                &json!({"galadril_partition":manifest}).to_string(),
            )
        };
        check(&approve, json!({}))?;
        check(&raw, json!({}))?;
        for extra in [
            json!({"scenario":{"variants":[{}]}}),
            json!({"inputs":[replay,replay]}),
            json!({"overrides":{("a".repeat(32)):"split"}}),
            json!({"inputs":[{"kind":"raw","key":"org/raw/g/events"}]}),
        ] {
            assert!(check(&approve, extra).is_err());
        }
        for invalid in [
            json!(null),
            json!({"version":1,"kind":"freeze","policy":"fake"}),
            json!({"version":1,"kind":"approve","candidate":"c2","reason":" "}),
            json!({"version":1,"kind":"execute","fraction":1.1,"receipt":"id"}),
            json!({"version":1,"kind":"observe","key":"org/raw/g/events"}),
            json!({"version":1,"kind":"observe","rows":[{"scenario":"reference"}]}),
            json!({"version":1,"kind":"observe","key":"org/raw/g/events","sha256":"a".repeat(64),"rows":[{}]}),
        ] {
            assert!(check(&invalid, json!({})).is_err());
        }
        Ok(())
    }

    #[test]
    fn scenario_overrides_require_single_replay_and_only_variants()
    -> anyhow::Result<()> {
        let replay = json!({"kind":"replay","run_id":"a".repeat(64),"data_digest":"b".repeat(64)});
        let variants = json!({"variants":[{"name":"high","changes":[{"variable":"x","value":3}]}]});
        let read = |inputs, scenario| {
            Manifest::parse(
                &json!({"galadril_partition":{
                    "pipeline":"p","revision":"r","step":"s",
                    "request_id":"4f9a2c01-c30b-4be2-a9ef-89c27eae368c",
                    "inputs": inputs,"scenario":scenario
                }}),
                "p",
                "r",
                "s",
            )
        };
        read(json!([replay]), variants.clone())?;
        assert!(read(json!([replay, replay]), variants.clone()).is_err());
        assert!(read(json!([{"kind":"raw","key":"key"}]), variants).is_err());
        assert!(
            read(json!([replay]), json!({"variants":[],"method":"other"}))
                .is_err()
        );
        Ok(())
    }
    #[test]
    fn manifest_is_bounded_and_revision_owned() -> anyhow::Result<()> {
        let control = |inputs: serde_json::Value| {
            json!({"galadril_partition":{
                "pipeline":"p","revision":"r","step":"s",
                "request_id":"4f9a2c01-c30b-4be2-a9ef-89c27eae368c",
                "inputs": inputs
            }})
        };
        let value = control(json!([{"kind":"raw","key":"t/raw/g/data.json"}]));
        let read = |v: &serde_json::Value| Manifest::parse(v, "p", "r", "s");
        read(&value)?;
        assert!(Manifest::parse(&value, "p", "other", "s").is_err());
        let spoof = control(
            json!([{"kind":"raw","key":"t/raw/g/data.json","tenant":"t"}]),
        );
        assert!(read(&spoof).is_err());
        assert!(read(&control(json!([]))).is_err());
        let replay = |id: &str| json!({"kind":"replay","run_id":id.repeat(64),"data_digest":"a".repeat(64)});
        let raw = json!({"kind":"raw","key":"t/raw/g/data.json"});
        read(&control(json!([replay("a"), replay("b")])))?;
        for invalid in [
            json!([raw, replay("a")]),
            json!([replay("a"), raw]),
            json!([replay("a"), replay("a")]),
            json!([replay("A")]),
            json!([
                replay("a"),
                replay("b"),
                replay("c"),
                replay("d"),
                replay("e")
            ]),
        ] {
            assert!(read(&control(invalid)).is_err());
        }

        Ok(())
    }

    #[test]
    fn sources_do_not_escape_or_truncate() -> anyhow::Result<()> {
        assert_eq!(raw_group("t", "t/raw/group/a")?, "group");
        for key in [
            "t/raw/group/../b",
            "u/raw/group/file",
            "t/raw//file",
            "t/catalog/group/x",
        ] {
            assert!(raw_group("t", key).is_err());
        }
        let mut rows = Rows::default();
        rows.extend(vec![json!({"n":1})])?;
        assert!(rows.extend(vec![json!({"n":2}); 16_384]).is_err());
        assert!(rows.extend(vec![json!(0)]).is_err());
        Ok(())
    }
}
