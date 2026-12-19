//! Resolve a bounded manifest inside the original admission and IFC boundary.
//! No worker-selected paths, principals or queries are accepted on this RPC.

mod inputs;

use std::collections::{BTreeMap, BTreeSet};
use std::sync::atomic::Ordering;

use anyhow::{Context, Result, ensure};
use galadril_registry::proto::GetRuntimePipelineRequest;
use serde::Deserialize;
use serde_json::{Value, json};
use uuid::Uuid;

use self::inputs::{Branch, Inputs, Source};
use super::super::runtime::{PartitionRead, PartitionRequest};
use super::sources::StoredSource;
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
}

fn hexadecimal(value: &str, size: usize) -> bool {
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
        Ok(spec)
    }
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
    ontology_required: bool,
    #[serde(default)]
    params: Value,
}

#[derive(Deserialize)]
struct Selection {
    pipeline: String,
    revision: String,
    step: String,
    run_id: String,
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
        let step = self.partition_step(&request.tenant_id, &lease).await?;
        let result = match request.partition_read {
            PartitionRead::Scope => {
                ensure!(
                    step.kind == "inference" &&
                        step.params
                            .get("partition")
                            .is_some_and(Value::is_object),
                    "Not partition inference"
                );
                self.resolve_manifest(&worker, &lease).await?
            },
            PartitionRead::Result => {
                let selected: Selection = serde_json::from_value(
                    step.params
                        .get("partition_input")
                        .context("Missing input")?
                        .clone(),
                )?;
                ensure!(
                    hexadecimal(&selected.run_id, 64),
                    "Invalid selection"
                );
                let (_, report, origin) = self
                    .admitted_report(
                        &worker,
                        &selected.pipeline,
                        &selected.step,
                        &selected.run_id,
                    )
                    .await?;
                ensure!(
                    origin.pipeline_revision_id == selected.revision,
                    "Stale result"
                );
                report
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

    async fn partition_step(
        &self,
        tenant: &str,
        lease: &Lease,
    ) -> Result<Step> {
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
        let step = graph
            .pipeline
            .into_iter()
            .find(|step| step.step == lease.block)
            .context("Missing step")?;
        ensure!(
            step.capability_id.is_none() && step.ontology_required,
            "Invalid consumer"
        );
        Ok(step)
    }

    async fn read_raw_rows(
        &self,
        worker: &Worker,
        key: &str,
        pin: Option<&str>,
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
                            MAX_OBJECT - rows.bytes,
                        )
                        .await?;
                    match raw {
                        Value::Array(items) => items,
                        value => vec![value],
                    }
                },
                Source::Stored(source) => {
                    self.stored_rows(worker, &source).await?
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
                MAX_MANIFEST,
            )
            .await?;
        let manifest = Manifest::parse(
            &control,
            &lease.pipeline,
            &lease.revision,
            &lease.block,
        )?;
        let (rows, mut priors) = match manifest.inputs {
            Inputs::Sources(sources) => {
                (self.load_inputs(worker, sources).await?, Vec::new())
            },
            Inputs::Replay(branches) => {
                self.restore_branches(worker, lease, branches).await?
            },
        };
        let prior = if priors.is_empty() {
            None
        } else {
            Some(priors.remove(0))
        };
        Ok(json!({
            "rows":rows.values, "prior":prior, "branches":priors,
            "request_id":manifest.request_id, "overrides":manifest.overrides
        }))
    }

    async fn restore_branches(
        &self,
        worker: &Worker,
        lease: &Lease,
        branches: Vec<Branch>,
    ) -> Result<(Rows, Vec<Value>)> {
        let mut priors = Vec::with_capacity(branches.len());
        let mut initial = None;
        for branch in branches {
            let (report, origin) = self
                .replay_report(
                    worker,
                    lease,
                    &branch.run_id,
                    &branch.data_digest,
                )
                .await?;
            if report.get("base_run").is_none() {
                initial = Some(origin);
            }
            priors.push(report);
        }
        let (base, digest) = common_base(&priors)?;
        let origin = if let Some(origin) = initial {
            origin
        } else {
            self.replay_report(worker, lease, base, digest).await?.1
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
                &lease.block,
            )?;
            let Inputs::Sources(sources) = base.inputs else {
                anyhow::bail!("Nested replay");
            };
            self.load_inputs(worker, sources).await?
        };
        Ok((rows, priors))
    }

    async fn replay_report(
        &self,
        worker: &Worker,
        lease: &Lease,
        run_id: &str,
        data_digest: &str,
    ) -> Result<(Value, super::LineageOrigin)> {
        ensure!(
            hexadecimal(run_id, 64) && hexadecimal(data_digest, 64),
            "Invalid replay"
        );
        let (_, report, origin) = self
            .admitted_report(worker, &lease.pipeline, &lease.block, run_id)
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
    use serde_json::json;

    use super::{Manifest, Rows, raw_group};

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
