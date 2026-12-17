//! All sources are admitted before returning any row, total, or snapshot.

use std::collections::BTreeSet;

use anyhow::{Context, Result, ensure};
use serde_json::{Value, json};

use super::super::{
    Evidence, GolService, ObservationKind, Permission, Principal,
    QueryContext, StoredObservation, StoredSource, approved_row, column,
    read_fields, text,
};
use super::{Causal, Pin, Projection, Selection, Source, estimates};
use crate::application::usecases::gol::host::result_rows::result_rows;
use crate::application::usecases::instances::Installation;

struct Reader<'a> {
    gol: &'a GolService,
    actor: Principal<'a>,
}

impl GolService {
    /// Resolve a closed selector for the authenticated principal. Never use a
    /// worker admission or disclose partial results on authorization failure.
    pub(crate) async fn analytical_rows(
        &self,
        principal: (&str, &str),
        facts: &QueryContext,
        request: &Value,
    ) -> Result<Value> {
        let selection = Selection::parse(request)?;
        self.actor(principal.0, principal.1).await?;
        let reader = Reader {
            gol: self,
            actor: Principal {
                tenant: principal.0,
                user: principal.1,
                context: facts,
            },
        };
        let projection = reader.load(&selection.source).await?;
        projection.finish(&selection, principal.0, request)
    }
}

impl Reader<'_> {
    fn principal(&self) -> (&str, &str) {
        (self.actor.tenant, self.actor.user)
    }

    async fn load(&self, source: &Source) -> Result<Projection> {
        match source {
            Source::Analysis(Causal::Causal { ids, fields, run }) => {
                self.causal(ids, fields, run.as_deref()).await
            },
            Source::Stored(StoredSource::Instances {
                installation,
                ids,
                fields,
            }) => self.instances(installation, ids, fields).await,
            Source::Stored(StoredSource::Pipeline {
                pipeline,
                step,
                run,
                fields,
            }) => self.report(pipeline, step, run, fields).await,
            Source::Stored(StoredSource::Events {
                ids,
                start_ms,
                end_ms,
                fields,
            }) => {
                self.observations(
                    ObservationKind::Events,
                    ids,
                    *start_ms,
                    *end_ms,
                    fields,
                )
                .await
            },
            Source::Stored(StoredSource::History {
                ids,
                start_ms,
                end_ms,
                fields,
            }) => {
                self.observations(
                    ObservationKind::History,
                    ids,
                    *start_ms,
                    *end_ms,
                    fields,
                )
                .await
            },
        }
    }

    async fn view(
        &self,
        kind: &str,
        id: &str,
        facts: &QueryContext,
    ) -> Result<()> {
        ensure!(
            self.gol
                .auth
                .is_authorized(
                    self.actor.user,
                    self.actor.tenant,
                    Permission::View,
                    kind,
                    id,
                    Some(facts)
                )
                .await?,
            "Analytical resource unavailable"
        );
        Ok(())
    }

    async fn bind_signed(
        &self,
        projection: &mut Projection,
        evidence: &Evidence<'_>,
        fields: &[String],
        publication: Option<&str>,
    ) -> Result<()> {
        let receipt = self
            .gol
            .backend()?
            .signer
            .as_ref()
            .context("Missing signer")?
            .verify(
                evidence.encoded,
                self.actor.tenant,
                evidence.instance,
                evidence.value,
            )?;
        let first = projection.pin.is_none();
        projection.bind(Pin {
            symbol: evidence.key.to_owned(),
            revision: publication
                .unwrap_or(&receipt.source_revision)
                .to_owned(),
            generation: receipt.generation.clone(),
        })?;
        if first {
            let symbol = self
                .gol
                .analytical_symbol(
                    self.principal(),
                    self.actor.context,
                    evidence.key,
                    &receipt.generation,
                    &receipt.source_revision,
                )
                .await?;
            ensure!(symbol.key == evidence.key, "Unexpected declaration");
            if !fields.is_empty() {
                projection.schema(&symbol, fields, false)?;
            }
        }
        Ok(())
    }

    async fn instances(
        &self,
        installation: &Installation,
        ids: &[String],
        fields: &[String],
    ) -> Result<Projection> {
        let instances = self.gol.scope_instances()?;
        let mut projection = Projection::default();
        for id in ids {
            let item = instances
                .analytical_instance(&self.actor, installation, id)
                .await?;
            ensure!(
                item.instance_id == *id && item.tenant_id == self.actor.tenant,
                "Unbound instance"
            );
            projection.evidence.push(json!(item.revision));
            let definition = item.definition;
            let first = projection.pin.is_none();
            projection.bind(Pin {
                symbol: format!(
                    "{}::{}",
                    definition.ontology_id, definition.symbol
                ),
                revision: definition.source_revision.clone(),
                generation: definition.generation.clone(),
            })?;
            if first {
                let (pin, schema) = self
                    .gol
                    .instance_definition(
                        self.actor.tenant,
                        self.actor.user,
                        self.actor.context,
                        &definition.ontology_id,
                        &definition.symbol,
                    )
                    .await?;
                ensure!(pin == definition, "Inactive definition");
                for field in fields {
                    let (alias, selector) = column(field);
                    if let Some(role) = selector.strip_prefix("@role.") {
                        let target = schema
                            .role_target(role)
                            .context("Unknown relation role")?;
                        projection.types.insert(
                            alias.to_owned(),
                            format!("List<Ref<{target}>>"),
                        );
                    } else {
                        projection.schema(
                            &schema.symbol,
                            std::slice::from_ref(field),
                            true,
                        )?;
                    }
                }
            }
            let mut values = item.body.fields;
            for (name, ids) in item.body.roles {
                values.insert(
                    format!("@role.{name}"),
                    serde_json::to_value(ids)?,
                );
            }
            projection.push(
                id,
                approved_row(&serde_json::to_value(values)?, fields, id)?,
            )?;
        }
        Ok(projection)
    }

    async fn observations(
        &self,
        kind: ObservationKind,
        ids: &[String],
        start: i64,
        end: i64,
        fields: &[String],
    ) -> Result<Projection> {
        ensure!(
            start < end &&
                start >= -62_135_596_800_000 &&
                end <= 253_402_300_800_000,
            "Invalid observation interval"
        );
        let records = self
            .gol
            .scope_search()?
            .store
            .observations(self.actor.tenant, kind, ids, start, end)
            .await?;
        ensure!(
            (1..=64).contains(&records.len()),
            "Observation budget unavailable"
        );
        let mut projection = Projection::default();
        let mut found = BTreeSet::new();
        for record in &records {
            let id = record.entity.as_ref().unwrap_or(&record.event);
            ensure!(
                ids.contains(id) &&
                    (start..end).contains(&record.time_us.div_euclid(1000)),
                "Invalid observation coordinates"
            );
            found.insert(id);
            self.observation(&mut projection, kind, record, id, fields)
                .await?;
        }
        ensure!(found.len() == ids.len(), "Incomplete observation selection");
        Ok(projection)
    }

    async fn observation(
        &self,
        projection: &mut Projection,
        kind: ObservationKind,
        record: &StoredObservation,
        id: &str,
        fields: &[String],
    ) -> Result<()> {
        let mut facts = self.actor.context.clone();
        let reads = read_fields(fields);
        let mut selected = reads
            .iter()
            .map(String::as_str)
            .filter(|s| *s != "@id")
            .collect::<Vec<_>>();
        let evidence = match (kind, &record.entity) {
            (ObservationKind::Events, None) => {
                let event = Evidence::event(id, &record.properties)?;
                ensure!(
                    event.value.get("partition_report").is_none(),
                    "Expected pipeline selector"
                );
                event
            },
            (ObservationKind::History, Some(entity)) => {
                let state =
                    Evidence::state(record, self.actor.tenant, entity)?;
                facts.entity_id = Some(entity.clone());
                facts.state_type = record.state_type.clone();
                self.view("entity_state", entity, &facts).await?;
                selected.extend([
                    "tenant_id",
                    "entity_id",
                    "event_id",
                    "state_type",
                    "event_time",
                ]);
                state
            },
            _ => anyhow::bail!("Unexpected observation"),
        };
        self.view("event", &record.event, &facts).await?;
        self.gol
            .verify_record_release(
                self.principal(),
                &facts,
                (evidence.instance, evidence.key, evidence.encoded),
                evidence.value,
                &selected,
            )
            .await?;
        self.bind_signed(projection, &evidence, fields, None)
            .await?;
        if record.entity.is_some() {
            projection.evidence.push(json!([
                record.event,
                record.time_us,
                record.state_type
            ]));
        }
        projection.push(id, approved_row(evidence.value, fields, id)?)
    }

    async fn report(
        &self,
        pipeline: &str,
        step: &str,
        run: &str,
        fields: &[String],
    ) -> Result<Projection> {
        let facts = self.actor.context;
        ensure!((1..=128).contains(&pipeline.len()), "Invalid pipeline");
        self.view("pipeline", pipeline, facts).await?;
        let (id, props) = self
            .gol
            .scope_search()?
            .partition_run(self.actor.tenant, pipeline, step, run)
            .await?;
        self.view("event", &id, facts).await?;
        let event = Evidence::event(&id, &props)?;
        let origin = self
            .gol
            .verify_partition_origin(
                self.principal(),
                facts,
                (&id, event.key, event.encoded),
                event.value,
                (pipeline, step),
            )
            .await?;
        let mut projection = Projection::default();
        projection.evidence.push(json!(id));
        self.bind_signed(
            &mut projection,
            &event,
            &[],
            Some(&origin.pipeline_revision_id),
        )
        .await?;
        let report =
            serde_json::from_str(text(event.value, "partition_report")?)?;
        let selectors = fields
            .iter()
            .filter(|f| column(f).1 != "@id")
            .cloned()
            .collect::<Vec<_>>();
        for row in result_rows(&report, &selectors)? {
            projection.derived(run, fields, row, false)?;
        }
        Ok(projection)
    }

    async fn causal(
        &self,
        ids: &[String],
        fields: &[String],
        run: Option<&str>,
    ) -> Result<Projection> {
        let service = self
            .gol
            .analytics_causal
            .get()
            .and_then(std::sync::Weak::upgrade)
            .context("Causal analysis unavailable")?;
        let mut projection = Projection::default();
        let study = fields.iter().any(|f| column(f).1.starts_with("@study."));
        for id in ids {
            let (key, envelope, summary) = if study {
                let (key, envelope) = service
                    .signed_study(
                        self.actor.tenant,
                        self.actor.user,
                        self.actor.context,
                        id,
                        run,
                    )
                    .await?
                    .context("Causal analysis unavailable")?;
                (key, envelope, None)
            } else {
                let (analysis, envelope) = service
                    .signed_analysis(
                        self.actor.tenant,
                        self.actor.user,
                        self.actor.context,
                        id,
                    )
                    .await?
                    .context("Causal analysis unavailable")?;
                (analysis.cache_key, envelope, Some(analysis.summary))
            };
            self.bind_signed(
                &mut projection,
                &Evidence {
                    instance: &envelope.gol_id,
                    key: &envelope.gol_symbol_key,
                    encoded: &envelope.gol_receipt,
                    value: &envelope.gol_value,
                },
                &[],
                None,
            )
            .await?;
            let rows = if let Some(summary) = summary {
                estimates(&serde_json::to_value(summary)?, fields)?
            } else {
                super::study::rows(&envelope.gol_value, &key, fields)?
            };
            projection.evidence.push(json!(key));
            for row in rows {
                projection.derived(id, fields, row, true)?;
            }
        }
        Ok(projection)
    }
}
