//! Read a single protected report field through the signed event release path.

use anyhow::{Context, Result, ensure};
use serde::Deserialize;
use serde_json::Value;

use super::SearchService;
use crate::application::usecases::authorization::{Permission, QueryContext};
use crate::application::usecases::gol::GolService;
use crate::domain::discovery::{HISTORY_LIMIT, ReleasedReport, history};

#[derive(Deserialize)]
struct ReportEnvelope {
    gol_receipt: String,
    gol_symbol_key: String,
    gol_value: Value,
}

impl ReportEnvelope {
    fn select(&self, pipeline: &str, step: &str) -> Option<&str> {
        let field = |key| self.gol_value.get(key).and_then(Value::as_str);
        if field("pipeline_id")? != pipeline || field("step_id")? != step {
            return None;
        }
        field("partition_report")
            .filter(|text| (1..=131_072).contains(&text.len()))
    }
}

fn selected_run(
    rows: Vec<(String, Value)>,
    pipeline: &str,
    step: &str,
    run: &str,
) -> Result<(String, Value)> {
    ensure!(rows.len() <= 8, "Ambiguous run");
    let mut matches = rows.into_iter().filter(|(_, properties)| {
        let Some(value) = properties.get("gol_value") else {
            return false;
        };
        value.get("pipeline_id").and_then(Value::as_str) == Some(pipeline) &&
            value.get("step_id").and_then(Value::as_str) == Some(step) &&
            value
                .get("partition_report")
                .and_then(Value::as_str)
                .filter(|text| text.len() <= 131_072)
                .and_then(|text| serde_json::from_str::<Value>(text).ok())
                .is_some_and(|report| {
                    report.get("run_id").and_then(Value::as_str) == Some(run)
                })
    });
    let result = matches.next().context("Run unavailable")?;
    ensure!(matches.next().is_none(), "Ambiguous run");
    Ok(result)
}

impl SearchService {
    /// Locate one untrusted candidate. Callers must verify GOL provenance and
    /// event access before use.
    ///
    /// # Errors
    /// Rejects missing, invalid or ambiguous coordinates.
    pub(crate) async fn partition_run(
        &self,
        tenant: &str,
        pipeline: &str,
        step: &str,
        run: &str,
    ) -> Result<(String, Value)> {
        ensure!(
            (1..=128).contains(&pipeline.len()) &&
                (1..=128).contains(&step.len()) &&
                run.len() == 64 &&
                run.bytes().all(
                    |b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)
                ),
            "Invalid run"
        );
        let rows = self.store.stored_run(tenant, pipeline, step, run).await?;
        selected_run(rows, pipeline, step, run)
    }

    /// Rebuild discovery history from individually authorized observations.
    ///
    /// # Errors
    /// Fails if listing, authorization or bounded serialization fails.
    pub async fn discovery_history(
        &self,
        principal: (&str, &str),
        context: &QueryContext,
        pipeline: &str,
        step: &str,
        gol: &GolService,
    ) -> Result<Vec<String>> {
        history(
            self.released_reports(
                principal,
                context,
                (pipeline, step),
                None,
                HISTORY_LIMIT,
                gol,
            )
            .await?,
        )
    }

    /// Require both pipeline and event access, then recheck the receipt,
    /// dependencies, target, IFC and every released or filtered property.
    ///
    /// # Errors
    /// Returns an error when the listing itself is unavailable.
    pub async fn partition_reports(
        &self,
        (tenant, user): (&str, &str),
        context: &QueryContext,
        pipeline: &str,
        step: &str,
        run: Option<&str>,
        gol: &GolService,
    ) -> Result<Vec<String>> {
        let reports = self
            .released_reports(
                (tenant, user),
                context,
                (pipeline, step),
                run,
                8,
                gol,
            )
            .await?;
        Ok(reports.into_iter().map(|report| report.encoded).collect())
    }

    async fn released_reports(
        &self,
        principal: (&str, &str),
        context: &QueryContext,
        (pipeline, step): (&str, &str),
        run: Option<&str>,
        limit: u8,
        gol: &GolService,
    ) -> Result<Vec<ReleasedReport>> {
        let candidates = self
            .visible_report_candidates(
                principal, context, pipeline, step, run, limit,
            )
            .await?;
        let mut reports = Vec::new();
        for (event, properties) in candidates {
            let Ok(envelope) =
                serde_json::from_value::<ReportEnvelope>(properties)
            else {
                continue;
            };
            let Some(report) = envelope.select(pipeline, step) else {
                continue;
            };
            if let Ok(producer) = gol
                .verify_partition_release(
                    principal,
                    context,
                    (&event, &envelope.gol_symbol_key, &envelope.gol_receipt),
                    &envelope.gol_value,
                    (pipeline, step),
                )
                .await
            {
                reports.push(ReleasedReport {
                    event,
                    producer,
                    encoded: report.to_owned(),
                });
            }
        }
        Ok(reports)
    }

    pub(super) async fn visible_report_candidates(
        &self,
        (tenant, user): (&str, &str),
        context: &QueryContext,
        pipeline: &str,
        step: &str,
        run: Option<&str>,
        limit: u8,
    ) -> Result<Vec<(String, Value)>> {
        ensure!(
            (1..=128).contains(&pipeline.len()) &&
                (1..=128).contains(&step.len()),
            "Partition listing unavailable"
        );
        if !self
            .auth
            .is_authorized(
                user,
                tenant,
                Permission::View,
                "pipeline",
                pipeline,
                Some(context),
            )
            .await?
        {
            return Ok(Vec::new());
        }
        let candidates = if let Some(run) = run {
            self.partition_run(tenant, pipeline, step, run)
                .await
                .into_iter()
                .collect()
        } else {
            self.store
                .partition_candidates(tenant, pipeline, step, limit)
                .await?
        };
        let mut visible = Vec::new();
        for (event, properties) in
            candidates.into_iter().take(usize::from(limit))
        {
            if self
                .auth
                .is_authorized(
                    user,
                    tenant,
                    Permission::View,
                    "event",
                    &event,
                    Some(context),
                )
                .await?
            {
                visible.push((event, properties));
            }
        }
        Ok(visible)
    }
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::{ReportEnvelope, selected_run};

    #[test]
    fn run_filter_rechecks_inner_identity_and_rejects_ambiguity()
    -> anyhow::Result<()> {
        let run = "b".repeat(64);
        let wrong = (
            "other".to_owned(),
            json!({"gol_value":{"pipeline_id":"p","step_id":"s","partition_report":json!({"run_id":"old","upstream":run}).to_string()}}),
        );
        let wanted = (
            "current".to_owned(),
            json!({"gol_value":{"pipeline_id":"p","step_id":"s","partition_report":json!({"run_id":run}).to_string()}}),
        );
        assert!(
            selected_run(vec![wanted.clone(), wanted.clone()], "p", "s", &run)
                .is_err()
        );
        assert!(
            selected_run(vec![wanted.clone()], "other", "s", &run).is_err()
        );
        assert_eq!(
            selected_run(vec![wrong, wanted], "p", "s", &run)?.0,
            "current"
        );
        Ok(())
    }

    #[test]
    fn report_selection_rechecks_the_signed_coordinate() {
        let item = ReportEnvelope {
            gol_receipt: String::new(),
            gol_symbol_key: String::new(),
            gol_value: json!({"pipeline_id":"a","step_id":"b","partition_report":"{}","extra":"private"}),
        };
        assert_eq!(item.select("a", "b"), Some("{}"));
        assert_eq!(item.select("a", "c"), None);
        assert_eq!(item.select("x", "b"), None);
        let oversized = ReportEnvelope {
            gol_value: json!({"pipeline_id":"a","step_id":"b","partition_report":"x".repeat(131_073)}),
            ..item
        };
        assert_eq!(oversized.select("a", "b"), None);
    }
}
