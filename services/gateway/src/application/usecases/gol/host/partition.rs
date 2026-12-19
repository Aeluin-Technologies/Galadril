//! Attribute a signed event to a direct, currently deployed inference path.

use anyhow::{Context, Result, ensure};
use galadril_registry::proto::GetRuntimePipelineRequest;
use serde::Deserialize;
use serde_json::Value;
use sha2::{Digest, Sha256};

use super::{GolService, LineageOrigin, QueryContext};

#[derive(Deserialize)]
struct Report {
    pipeline: String,
    revision: String,
    step: String,
    model: String,
    version: String,
    symbol: String,
    scenario: Option<Value>,
}

struct SignedProducer {
    pipeline: String,
    revision: String,
    block: String,
}

impl SignedProducer {
    fn matches(&self, report: &Report, pipeline: &str, step: &str) -> bool {
        self.pipeline == pipeline &&
            self.pipeline == report.pipeline &&
            self.revision == report.revision &&
            report.step == step
    }
}

#[derive(Deserialize)]
struct Publication {
    pipeline: Vec<Block>,
}

#[derive(Deserialize)]
struct Block {
    step: String,
    #[serde(rename = "type")]
    kind: String,
    model: Option<String>,
    capability_id: Option<String>,
    #[serde(default)]
    ontology_required: bool,
    #[serde(default)]
    input_from: Vec<String>,
    #[serde(default)]
    params: Value,
}

impl Publication {
    fn block(&self, id: &str) -> Result<&Block> {
        let mut matches = self.pipeline.iter().filter(|item| item.step == id);
        let block = matches.next().context("Missing published block")?;
        ensure!(matches.next().is_none(), "Ambiguous published block");
        Ok(block)
    }

    fn check(&self, producer: &str, key: &str, report: &Report) -> Result<()> {
        let sink = self.block(producer)?;
        let inference = self.block(&report.step)?;
        ensure!(
            sink.kind == "sink" &&
                sink.ontology_required &&
                sink.capability_id.is_none() &&
                matches!(sink.input_from.as_slice(), [source] if source == &inference.step) &&
                sink.params
                    .get("gol_event_symbol_key")
                    .and_then(Value::as_str) ==
                    Some(key),
            "Unbound report sink"
        );
        ensure!(
            inference.kind == "inference" &&
                inference.ontology_required &&
                inference.capability_id.is_none() &&
                inference.model.as_ref() == Some(&report.model) &&
                inference
                    .params
                    .get("gol_transfer_symbol_key")
                    .and_then(Value::as_str) ==
                    Some(key) &&
                inference
                    .params
                    .get("gol_symbol_key")
                    .and_then(Value::as_str) ==
                    Some(report.symbol.as_str()) &&
                inference
                    .params
                    .pointer("/partition/version")
                    .and_then(Value::as_str) ==
                    Some(report.version.as_str()),
            "Unbound report inference"
        );
        match (inference.params.get("scenario"), report.scenario.as_ref()) {
            (Some(plan), Some(record)) => {
                super::result_rows::check_scenario(record)?;
                galadril_registry::semantics::validate_scenario_record(
                    plan, record,
                )?;
            },
            (None, None) => {},
            _ => anyhow::bail!("Unbound scenario report"),
        }
        Ok(())
    }
}

impl GolService {
    /// Return a private grouping key only after verifying the signed event
    /// producer and its exact deployed input edge. Never serialize the key.
    ///
    /// # Errors
    /// Fails closed for missing provenance, denied reads or a replaced graph.
    pub(in crate::application::usecases) async fn verify_partition_release(
        &self,
        principal: (&str, &str),
        facts: &QueryContext,
        record: (&str, &str, &str),
        value: &Value,
        (pipeline, step): (&str, &str),
    ) -> Result<[u8; 32]> {
        let origin = self
            .verify_partition_origin(
                principal,
                facts,
                record,
                value,
                (pipeline, step),
            )
            .await?;
        Ok(Sha256::digest(serde_json::to_vec(&(
            principal.0,
            origin.issuer,
            origin.subject_id,
        ))?)
        .into())
    }

    pub(super) async fn verify_partition_origin(
        &self,
        principal: (&str, &str),
        facts: &QueryContext,
        record: (&str, &str, &str),
        value: &Value,
        (pipeline, step): (&str, &str),
    ) -> Result<LineageOrigin> {
        let origin = self
            .release_record(
                principal,
                facts,
                record,
                value,
                &["pipeline_id", "step_id", "partition_report"],
            )
            .await?
            .context("Missing report lineage")?;
        let producer = SignedProducer {
            pipeline: origin.pipeline_id.clone(),
            revision: origin.pipeline_revision_id.clone(),
            block: origin
                .producer_block
                .clone()
                .context("Missing report producer")?,
        };
        let encoded: Value = serde_json::from_str(
            value
                .get("partition_report")
                .and_then(Value::as_str)
                .context("Missing report")?,
        )?;
        if encoded.get("decision").is_some() {
            super::decision::record(&encoded)?;
        }
        let report: Report = serde_json::from_value(encoded)?;
        ensure!(
            producer.matches(&report, pipeline, step),
            "Invalid report lineage"
        );
        let published = self
            .registry
            .clone()
            .get_runtime_pipeline(GetRuntimePipelineRequest {
                tenant_id: principal.0.to_owned(),
                pipeline_id: producer.pipeline.clone(),
                revision_id: producer.revision.clone(),
            })
            .await?
            .into_inner();
        ensure!(
            published.pipeline_id == producer.pipeline &&
                published.head_revision_id == producer.revision,
            "Stale report"
        );
        let definition: Publication =
            serde_json::from_slice(&published.definition_json)?;
        definition.check(&producer.block, record.1, &report)?;
        if report.scenario.is_some() {
            galadril_registry::semantics::validate_pipeline_structure(
                &serde_json::from_slice(&published.definition_json)?,
            )?;
        }
        Ok(origin)
    }
}

#[cfg(test)]
mod tests {
    use anyhow::Result;
    use serde_json::json;

    use super::{Publication, Report, SignedProducer};

    #[test]
    fn report_requires_exact_signed_pipeline_revision_and_requested_step()
    -> Result<()> {
        let report: Report = serde_json::from_value(json!({
            "pipeline":"p","revision":"r","step":"infer",
            "model":"installed","version":"v","symbol":"test::Row"
        }))?;
        for (pipeline, revision, step, expected) in [
            ("p", "r", "infer", true),
            ("other", "r", "infer", false),
            ("p", "old", "infer", false),
            ("p", "r", "different", false),
        ] {
            let origin = SignedProducer {
                pipeline: pipeline.to_owned(),
                revision: revision.to_owned(),
                block: "sink".to_owned(),
            };
            assert_eq!(origin.matches(&report, "p", step), expected);
            assert!(!origin.matches(&report, "other", step));
        }
        Ok(())
    }

    #[test]
    fn report_requires_direct_published_inference_and_sink() -> Result<()> {
        let mut report: Report = serde_json::from_value(json!({
            "pipeline":"p","revision":"r","step":"infer",
            "model":"installed","version":"v","symbol":"test::Row"
        }))?;
        let published: Publication = serde_json::from_value(json!({
            "pipeline":[
                {"type":"inference","step":"infer","model":"installed","ontology_required":true,
                 "params":{"partition":{"version":"v"},"gol_symbol_key":"test::Row","gol_transfer_symbol_key":"test::Report"}},
                {"type":"sink","step":"sink","ontology_required":true,"input_from":["infer"],
                 "params":{"gol_event_symbol_key":"test::Report"}},
                {"type":"sink","step":"multi","ontology_required":true,"input_from":["infer","other"],
                 "params":{"gol_event_symbol_key":"test::Report"}},
                {"type":"sink","step":"other","ontology_required":true,"input_from":["intermediary"],
                 "params":{"gol_event_symbol_key":"test::Report"}}
            ]
        }))?;
        published.check("sink", "test::Report", &report)?;
        for block in ["infer", "multi", "other", "absent"] {
            assert!(published.check(block, "test::Report", &report).is_err());
        }
        assert!(published.check("sink", "test::Wrong", &report).is_err());
        report.scenario =
            Some(json!({"version":1,"reference":"c".repeat(64)}));
        assert!(published.check("sink", "test::Report", &report).is_err());
        report.scenario = None;
        report.version = "stale".to_owned();
        assert!(published.check("sink", "test::Report", &report).is_err());
        Ok(())
    }
}
