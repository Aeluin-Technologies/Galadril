//! Tests durable reservations across a change of controller ownership.

use std::error::Error;

use galadril_vision::runtime_journal::{
    PgRayJournal, RayJournalConnectError, SCHEMA_SQL,
};
use sqlx::{Connection, PgConnection};
use testcontainers_modules::postgres::Postgres;
use testcontainers_modules::testcontainers::ImageExt as _;
use testcontainers_modules::testcontainers::runners::AsyncRunner as _;
use uuid::Uuid;
use vision_orchestration::model::{
    BindingId, ModelId, ProfileId, RayActorId, RayJobId, RayJournalScope,
    RaySessionId, TenantId,
};
use vision_orchestration::ray::{RayClaim, RayJournal, RayJournalError};
use vision_orchestration::supervisor::Affinity;
use vision_orchestration::wire::{
    RayActorIdentity, Requirements, ResourceVector, WorkerId,
};

#[tokio::test]
async fn ray_reservations_survive_controller_loss_and_require_exact_fencing()
-> Result<(), Box<dyn Error + Send + Sync>> {
    let postgres = Postgres::default().with_tag("18.6-alpine").start().await?;
    let host = postgres.get_host().await?;
    let port = postgres.get_host_port_ipv4(5432).await?;
    let url = format!("postgres://postgres:postgres@{host}:{port}/postgres");
    let mut provisioner = PgConnection::connect(&url).await?;
    sqlx::raw_sql(SCHEMA_SQL).execute(&mut provisioner).await?;

    let scope = RayJournalScope::try_from("external-fixture")?;
    let mut controller = PgRayJournal::connect(&url, scope.clone()).await?;
    assert!(matches!(
        PgRayJournal::connect(&url, scope.clone()).await,
        Err(RayJournalConnectError::Owned)
    ));

    let worker = WorkerId::try_from(Uuid::new_v4())?;
    let nonce = WorkerId::try_from(Uuid::new_v4())?;
    let wrong = WorkerId::try_from(Uuid::new_v4())?;
    let claim = RayClaim {
        worker,
        nonce,
        affinity: Affinity::new(
            TenantId::try_from("tenant")?,
            BindingId::try_from("revision")?,
            ProfileId::try_from("cpu")?,
            ModelId::try_from("model")?,
        ),
        requirements: Requirements::try_from(ResourceVector::new(
            1_000, 1_024, 0, 0,
        ))?,
        identity: None,
    };
    controller.prepare(&claim).await?;
    assert!(matches!(
        controller.confirm_retired(worker, wrong).await,
        Err(RayJournalError::InvalidClaim)
    ));
    let identity = RayActorIdentity::new(
        RaySessionId::try_from("session")?,
        RayJobId::try_from("job")?,
        RayActorId::try_from("actor")?,
    );
    controller.record_identity(worker, nonce, &identity).await?;
    controller.record_identity(worker, nonce, &identity).await?;
    let different_actor = RayActorIdentity::new(
        RaySessionId::try_from("session")?,
        RayJobId::try_from("job")?,
        RayActorId::try_from("replacement")?,
    );
    assert!(matches!(
        controller
            .record_identity(worker, nonce, &different_actor)
            .await,
        Err(RayJournalError::InvalidClaim)
    ));
    drop(controller);

    let mut recovered = PgRayJournal::connect(&url, scope).await?;
    let rows = recovered.outstanding().await?;
    let [retained] = rows.as_slice() else {
        return Err(
            "the replacement did not load exactly one reservation".into()
        );
    };
    assert_eq!(retained.worker, worker);
    assert_eq!(retained.nonce, nonce);
    assert_eq!(retained.affinity, claim.affinity);
    assert_eq!(retained.requirements, claim.requirements);
    assert_eq!(retained.identity, Some(identity));
    recovered.confirm_retired(worker, nonce).await?;
    recovered.confirm_retired(worker, nonce).await?;
    assert!(recovered.outstanding().await?.is_empty());

    sqlx::raw_sql(
        "CREATE FUNCTION vision_runtime.drop_session_fence() RETURNS trigger
         LANGUAGE plpgsql AS $$ BEGIN
             PERFORM pg_advisory_unlock_all();
             RETURN NEW;
         END $$;
         CREATE TRIGGER drop_session_fence AFTER INSERT ON vision_runtime.ray_generation
         FOR EACH ROW EXECUTE FUNCTION vision_runtime.drop_session_fence();",
    )
    .execute(&mut provisioner)
    .await?;
    recovered.prepare(&claim).await?;
    assert!(matches!(
        recovered
            .record_identity(worker, nonce, &different_actor)
            .await,
        Err(RayJournalError::Fenced)
    ));
    assert!(matches!(
        recovered.outstanding().await,
        Err(RayJournalError::Fenced)
    ));
    Ok(())
}
