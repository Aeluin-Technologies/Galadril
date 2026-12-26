//! Registry and Vision composition qualification with RustFS, PostgreSQL and
//! the actual sealed execution credentials. Gateway/IAM, broker delivery
//! and the two plugin computations are test fixtures.

mod authority;
mod execution;

use std::num::NonZeroU32;
use std::sync::Mutex;
use std::time::Duration;

use anyhow::{Context, Result};
use galadril_registry::gol::projection::ProjectionApproval;
use galadril_vision::admission::PipelineCommand;
use galadril_vision::clock::SystemClock;
use galadril_vision::gol::{GolError, GolPublicationGate};
use galadril_vision::ledger::LeaseDuration;
use galadril_vision::ledger_postgres::{
    EXECUTION_SCHEMA_SQL, IDENTITY_OWNERSHIP_SCHEMA_SQL,
    PostgresExecutionLedger,
};
use galadril_vision::publication::{
    Publication, PublicationCatalog, PublicationId, ResourceClass,
};
use galadril_vision::worker_service::{
    BrokerFailure, CommandPublisher, DeliveryOutcome, ScientificBinding,
    WorkerDestination, WorkerPublication, WorkerService, WorkerServiceError,
};
use gol_linkage_fixture::{LinkedPair, TENANT, Wiring};
use serde_json::{Value, json};
use sqlx::PgPool;
use testcontainers_modules::postgres::Postgres;
use testcontainers_modules::testcontainers::ImageExt;
use testcontainers_modules::testcontainers::runners::AsyncRunner;
use uuid::Uuid;
use vision_orchestration::wire::{Requirements, ResourceVector, RuntimeName};

#[derive(Default)]
struct Broker(Mutex<Vec<WorkerPublication>>);

impl CommandPublisher for &Broker {
    async fn publish(
        &self,
        scope: &PublicationId,
        event: WorkerPublication,
    ) -> Result<(), BrokerFailure> {
        assert_eq!(scope.tenant_id(), TENANT);
        self.0
            .lock()
            .map_err(|_| BrokerFailure::Rejected)?
            .push(event);
        Ok(())
    }
}

impl Broker {
    fn take(&self, destination: WorkerDestination) -> Result<Value> {
        let mut events =
            self.0.lock().map_err(|_| anyhow::anyhow!("broker lock"))?;
        let index = events
            .iter()
            .position(|event| event.destination == destination)
            .context("missing publication")?;
        Ok(events.remove(index).payload)
    }
}

fn binding(
    publication: &Publication,
    step: &str,
    artifact: &str,
    limit: u8,
    wiring: Wiring,
) -> Result<ScientificBinding> {
    let mut profile = json!({
        "schema":format!(r#"module fixture.linkage version "1.0.0"; refine Percent = i64[0..{limit}] @label(Public) @requires(transfer);"#),
        "input_port":"Percent","read":"Percent","write":"Percent","output_port":"Percent"
    });
    if wiring == Wiring::Parent && step == "decision" {
        profile
            .as_object_mut()
            .context("profile")?
            .insert("parent_output".into(), json!("first"));
    }
    let approval = serde_json::from_value::<ProjectionApproval>(profile)?;
    Ok(ScientificBinding::plugin_algorithm_with_projection(
        publication,
        RuntimeName::try_from(step)?,
        RuntimeName::try_from(format!("isolated-{step}"))?,
        Requirements::try_from(ResourceVector::new(1_000, 4_096, 0, 0))?,
        artifact,
        Some(approval),
    )?)
}

fn observation(id: &PublicationId, value: i64) -> Result<PipelineCommand> {
    source_command(id, value, None)
}

fn source_command(
    id: &PublicationId,
    value: i64,
    injected: Option<Value>,
) -> Result<PipelineCommand> {
    let mut event = json!({
        "schema_version":1,"event_id":Uuid::new_v4(),"correlation_id":Uuid::new_v4(),
        "occurred_at":"2026-12-05T10:00:00Z","tenant_id":TENANT,
        "pipeline":id.execution_identity(),"step":"sample","step_type":"algorithm",
        "resource_class":"cpu","lineage":"test-admission","attributes":{"source_id":"input"},
        "payload":{"data":{"raw":value},"record":{"tenant_id":TENANT,"storage_path":format!("s3://lake/{TENANT}/raw/file")}}
    });
    if let Some(result) = injected {
        event
            .get_mut("payload")
            .and_then(Value::as_object_mut)
            .context("payload")?
            .insert("algorithm_results".into(), result);
    }
    Ok(PipelineCommand::decode(&serde_json::to_vec(&event)?)?)
}

async fn ledger(
    host: &str,
    port: u16,
    lease: LeaseDuration,
) -> Result<PostgresExecutionLedger> {
    let admin = PgPool::connect(&format!(
        "postgres://postgres:postgres@{host}:{port}/postgres"
    ))
    .await?;
    sqlx::raw_sql("CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app;")
        .execute(&admin).await?;
    let url =
        format!("postgres://galadril_app:galadril_app@{host}:{port}/postgres");
    let migration = PgPool::connect(&url).await?;
    for sql in [EXECUTION_SCHEMA_SQL, IDENTITY_OWNERSHIP_SCHEMA_SQL] {
        sqlx::raw_sql(sql).execute(&migration).await?;
    }
    Ok(PostgresExecutionLedger::connect(
        &url,
        NonZeroU32::new(4).context("pool size")?,
        lease,
    )
    .await?)
}

#[tokio::test]
async fn sealed_plugins_follow_the_live_registry_and_a_checkpointed_parent()
-> Result<()> {
    qualify(Wiring::Control, 84).await
}

#[tokio::test]
async fn the_second_plugin_receives_only_the_sealed_parent_value() -> Result<()>
{
    qualify(Wiring::Parent, 86).await
}

async fn qualify(wiring: Wiring, expected: i64) -> Result<()> {
    let (registry, _storage) = LinkedPair::with_wiring(wiring).await?;
    let id = PublicationId::new(TENANT, "chain", &registry.revision)?;
    let wire = registry.runtime().await?;
    let publication = Publication::from_runtime_definition(id.clone(), &wire)?;
    let first = "a".repeat(64);
    let second = "b".repeat(64);
    assert!(binding(&publication, "sample", &first, 101, wiring).is_err());
    assert!(binding(&publication, "decision", &first, 100, wiring).is_err());
    let capture = binding(&publication, "sample", &first, 100, wiring)?;
    let inspect = binding(&publication, "decision", &second, 100, wiring)?;
    let postgres = Postgres::default().with_tag("18.6-alpine").start().await?;
    let lease = LeaseDuration::new(Duration::from_secs(60))?;
    let store = ledger(
        &postgres.get_host().await?.to_string(),
        postgres.get_host_port_ipv4(5432).await?,
        lease,
    )
    .await?;
    let broker = Broker::default();
    let (runtime, controller) = execution::start(&wire).await?;
    let catalogue = PublicationCatalog::new([publication])?;
    let service = WorkerService::with_clock(
        store,
        runtime,
        &broker,
        GolPublicationGate::new(authority::Gateway::new(
            registry.clone(),
            &wire,
        )),
        lease,
        Duration::from_secs(5),
        SystemClock,
    )?;
    let lane = ResourceClass::Cpu;
    let sent = WorkerDestination::Commands(lane);

    if wiring == Wiring::Parent {
        for injection in [json!({"first":42}), json!({"foreign":42})] {
            let forged = source_command(&id, 42, Some(injection))?;
            assert_eq!(
                service.handle(&catalogue, lane, forged, &capture).await?,
                DeliveryOutcome::FailurePublished
            );
            broker.take(WorkerDestination::DeadLetter)?;
        }
    }
    for invalid in [-1, 101] {
        assert_eq!(
            service
                .handle(&catalogue, lane, observation(&id, invalid)?, &capture)
                .await?,
            DeliveryOutcome::FailurePublished
        );
        assert_eq!(
            broker.take(WorkerDestination::DeadLetter)?.get("output"),
            Some(&json!({}))
        );
    }
    assert!(controller.calls()?.is_empty());
    assert!(broker.take(sent).is_err());
    assert_eq!(
        service
            .handle(&catalogue, lane, observation(&id, 100)?, &capture)
            .await?,
        DeliveryOutcome::FailurePublished
    );
    assert_eq!(
        broker.take(WorkerDestination::DeadLetter)?.get("output"),
        Some(&json!({}))
    );
    assert!(broker.take(sent).is_err());
    assert!(broker.take(WorkerDestination::Results).is_err());

    assert_eq!(
        service
            .handle(&catalogue, lane, observation(&id, 42)?, &capture)
            .await?,
        DeliveryOutcome::Completed
    );
    assert_eq!(
        broker
            .take(WorkerDestination::Results)?
            .pointer("/output/algorithm_results"),
        Some(&json!({"first":43}))
    );
    let child = broker.take(sent)?;
    for field in ["/payload/data/raw", "/payload/algorithm_results/first"] {
        let mut forged = child.clone();
        *forged
            .pointer_mut(field)
            .context("missing downstream payload")? = json!(5);
        assert!(matches!(
            service
                .handle(
                    &catalogue,
                    lane,
                    PipelineCommand::decode(&serde_json::to_vec(&forged)?)?,
                    &inspect
                )
                .await,
            Err(WorkerServiceError::InvalidResult)
        ));
    }
    let bytes = serde_json::to_vec(&child)?;
    let successor = || PipelineCommand::decode(&bytes);
    assert_eq!(
        service
            .handle(&catalogue, lane, successor()?, &inspect)
            .await?,
        DeliveryOutcome::Completed
    );
    assert_eq!(
        broker
            .take(WorkerDestination::Results)?
            .pointer("/output/algorithm_results"),
        Some(&json!({"first":43,"second":expected}))
    );
    assert_eq!(
        controller.calls()?,
        [
            "capture.algorithm.acquire",
            "capture.algorithm.acquire",
            "review.algorithm.inspect"
        ]
    );

    assert_eq!(
        service
            .handle(&catalogue, lane, successor()?, &inspect)
            .await?,
        DeliveryOutcome::Replayed
    );
    assert_eq!(
        broker
            .take(WorkerDestination::Results)?
            .pointer("/output/algorithm_results"),
        Some(&json!({"first":43,"second":expected}))
    );
    assert_eq!(controller.calls()?.len(), 3);

    registry.revoke().await?;
    assert!(registry.runtime().await.is_err());
    assert!(matches!(
        service
            .handle(&catalogue, lane, successor()?, &inspect)
            .await,
        Err(WorkerServiceError::Authorization(GolError::Denied))
    ));
    assert!(broker.take(WorkerDestination::Results).is_err());
    assert_eq!(controller.calls()?.len(), 3);
    drop(service);
    controller.stop().await
}
