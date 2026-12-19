//! Resolve source and replay manifests through the current admission.
//! Only the trusted host can supply evidence or select the owning block.

#[cfg(test)]
mod tests;

use std::collections::BTreeSet;

use anyhow::{Context, Result, ensure};
use serde_json::{Value, json};

use super::super::{decision, result_rows};
use super::{
    Branch, Inputs, MAX_MANIFEST, MAX_OBJECT, Manifest, ModelInput, Rows,
    Source, StoredSource, common_base,
};

pub(super) struct RawOrigin {
    pub(super) object: String,
    pub(super) revision: String,
}

/// Reads share one worker, lease and owner, including recursive base reads.
pub(super) trait Evidence {
    async fn raw(
        &self,
        key: &str,
        pin: Option<&str>,
        digest: Option<&str>,
        limit: usize,
    ) -> Result<Value>;
    async fn analytical(
        &self,
        input: &ModelInput,
        isolated: bool,
    ) -> Result<Vec<Value>>;
    async fn stored(
        &self,
        source: &StoredSource,
        isolated: bool,
    ) -> Result<Vec<Value>>;
    async fn report(
        &self,
        run: &str,
        digest: &str,
    ) -> Result<(Value, RawOrigin)>;
    async fn study(&self, link: &mut Value) -> Result<()>;
}

pub(super) struct Resolution<'a, E> {
    pub(super) evidence: &'a E,
    pub(super) pipeline: &'a str,
    pub(super) revision: &'a str,
    pub(super) owner: &'a str,
    pub(super) own: bool,
}

impl<E: Evidence> Resolution<'_, E> {
    async fn load_inputs(
        &self,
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
                        .evidence
                        .raw(&key, None, None, MAX_OBJECT - rows.bytes)
                        .await?;
                    match raw {
                        Value::Array(items) => items,
                        value => vec![value],
                    }
                },
                Source::Analytical(input) => {
                    self.evidence.analytical(&input, isolated).await?
                },
                Source::Stored(source) => {
                    self.evidence.stored(&source, isolated).await?
                },
            };
            rows.extend(values)?;
        }
        Ok(rows)
    }

    pub(super) async fn resolve_manifest(
        &self,
        source: &str,
        revision: &str,
        scan: bool,
        scenario: Option<&Value>,
    ) -> Result<Value> {
        let control = self
            .evidence
            .raw(
                source,
                Some(revision),
                None,
                if scan || !self.own {
                    MAX_OBJECT
                } else {
                    MAX_MANIFEST
                },
            )
            .await?;
        if let Value::Array(values) = control {
            ensure!(scan || !self.own, "Expected manifest");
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
            self.pipeline,
            self.revision,
            self.owner,
        )?;
        let isolated = scenario.is_some() && self.own;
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
            Inputs::Sources(sources) => {
                (self.load_inputs(sources, isolated).await?, Vec::new())
            },
            Inputs::Replay(branches) => {
                self.restore_branches(branches, isolated, &manifest.decision)
                    .await?
            },
        };
        if !self.own {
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
            let decision = self.resolve_decision(manifest.decision).await?;
            response
                .as_object_mut()
                .context("Expected scope")?
                .insert("decision".to_owned(), decision);
        }
        Ok(response)
    }

    async fn resolve_decision(&self, mut decision: Value) -> Result<Value> {
        if let Some(link) = decision.get_mut("study") {
            self.evidence.study(link).await?;
        }
        if let Some(key) = decision.get("key").and_then(Value::as_str) {
            let digest = decision
                .get("sha256")
                .and_then(Value::as_str)
                .context("Missing digest")?;
            let rows = self
                .evidence
                .raw(key, None, Some(digest), MAX_MANIFEST)
                .await?;
            decision::check_rows(&rows)?;
            let fields = decision
                .as_object_mut()
                .context("Missing decision fields")?;
            fields.remove("key");
            fields.insert("rows".to_owned(), rows);
        }
        Ok(decision)
    }

    async fn restore_branches(
        &self,
        branches: Vec<Branch>,
        isolated: bool,
        decision: &Value,
    ) -> Result<(Rows, Vec<Value>)> {
        let mut priors = Vec::with_capacity(branches.len());
        let mut initial = None;
        for branch in branches {
            let (report, origin) = self
                .evidence
                .report(&branch.run_id, &branch.data_digest)
                .await?;
            ensure!(
                report.get("scenario").is_some() == isolated,
                "Replay scope mismatch"
            );
            if isolated {
                result_rows::scenario_record(&report)?;
            }
            decision::check_predecessor(decision, &report)?;
            if report.get("base_run").is_none() {
                initial = Some(origin);
            }
            priors.push(report);
        }
        let (base, digest) = common_base(&priors)?;
        let origin = if let Some(origin) = initial {
            origin
        } else {
            self.evidence.report(base, digest).await?.1
        };
        let original = self
            .evidence
            .raw(
                origin
                    .object
                    .strip_prefix("raw:")
                    .context("Missing origin")?,
                Some(&origin.revision),
                None,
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
                self.pipeline,
                self.revision,
                self.owner,
            )?;
            let Inputs::Sources(sources) = base.inputs else {
                anyhow::bail!("Nested replay");
            };
            self.load_inputs(sources, isolated).await?
        };
        Ok((rows, priors))
    }
}
