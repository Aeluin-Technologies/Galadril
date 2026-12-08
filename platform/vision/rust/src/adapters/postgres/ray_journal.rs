//! PostgreSQL ownership of unresolved Ray worker generations.

use std::future::Future;
use std::time::Duration;

use sqlx::postgres::PgRow;
use sqlx::types::Json;
use sqlx::{Connection, PgConnection, Row};
use thiserror::Error;
use tokio::time::timeout;
use uuid::Uuid;
use vision_orchestration::model::{
    BindingId, ModelId, ProfileId, RayActorId, RayJobId, RayJournalScope,
    RaySessionId, TenantId,
};
use vision_orchestration::ray::{
    RayClaim, RayJournal, RayJournalError, RayJournalFuture,
};
use vision_orchestration::supervisor::Affinity;
use vision_orchestration::wire::{RayActorIdentity, Requirements, WorkerId};

/// Schema provisioned for the dedicated controller database role.
pub const SCHEMA_SQL: &str =
    include_str!("../../../sql/ray_runtime_journal.sql");

const STORAGE_TIMEOUT: Duration = Duration::from_secs(5);

/// A journal backed by one exclusive PostgreSQL session.
///
/// A controller owns the advisory lock for one deployment scope. Its
/// connection never reconnects implicitly. On session loss the engine stops
/// admitting work, and another controller must reconcile the retained rows.
pub struct PgRayJournal {
    connection: PgConnection,
    scope: RayJournalScope,
    owner: String,
}

impl PgRayJournal {
    /// Opens the dedicated controller session and acquires its scope.
    ///
    /// # Errors
    ///
    /// Fails if another controller owns the scope, the runtime schema was not
    /// provisioned, or PostgreSQL cannot confirm the lock.
    pub async fn connect(
        database_url: &str,
        scope: RayJournalScope,
    ) -> Result<Self, RayJournalConnectError> {
        let owner = Uuid::new_v4().simple().to_string();
        let (connection, acquired) = database(async {
            let mut connection = PgConnection::connect(database_url).await?;
            let acquired: bool = sqlx::query_scalar(
                "SELECT CASE
                     WHEN vision_runtime.ray_scope_held($1) THEN false
                     WHEN pg_catalog.pg_try_advisory_lock(
                         pg_catalog.hashtextextended('galadril-vision-ray:' || $1, 0)
                     ) THEN pg_catalog.set_config('galadril.ray_journal_owner', $2, false) = $2
                     ELSE false
                 END",
            )
            .bind(scope.as_str())
            .bind(&owner)
            .fetch_one(&mut connection)
            .await?;
            Ok((connection, acquired))
        })
        .await?;
        if !acquired {
            return Err(RayJournalConnectError::Owned);
        }

        let mut journal = Self {
            connection,
            scope,
            owner,
        };
        journal.ensure_owner().await?;
        Ok(journal)
    }
}

/// A journal session could not be established.
#[derive(Debug, Error)]
pub enum RayJournalConnectError {
    /// Another live controller owns this runtime scope.
    #[error("Ray journal scope already has an owner")]
    Owned,
    /// Storage or scope ownership could not be established.
    #[error(transparent)]
    Journal(#[from] RayJournalError),
}

impl RayJournal for PgRayJournal {
    fn outstanding(&mut self) -> RayJournalFuture<'_, Vec<RayClaim>> {
        Box::pin(async move {
            let rows = database(
                sqlx::query(
                    "SELECT owner.held, claim.*
                     FROM (SELECT vision_runtime.ray_scope_owned($1, $2) AS held) AS owner
                     LEFT JOIN vision_runtime.ray_generation AS claim
                       ON owner.held AND claim.scope = $1
                     ORDER BY claim.worker_id",
                )
                .bind(self.scope.as_str())
                .bind(&self.owner)
                .fetch_all(&mut self.connection),
            )
            .await?;

            let mut claims = Vec::new();
            for row in rows {
                owner_held(field(&row, "held")?)?;
                if field::<Option<Uuid>>(&row, "worker_id")?.is_some() {
                    claims.push(read_claim(row)?);
                }
            }
            Ok(claims)
        })
    }

    fn ensure_owner(&mut self) -> RayJournalFuture<'_, ()> {
        Box::pin(async move {
            let held = database(
                sqlx::query_scalar(
                    "SELECT vision_runtime.ray_scope_owned($1, $2)",
                )
                .bind(self.scope.as_str())
                .bind(&self.owner)
                .fetch_one(&mut self.connection),
            )
            .await?;
            owner_held(held)
        })
    }

    fn prepare<'a>(
        &'a mut self,
        claim: &'a RayClaim,
    ) -> RayJournalFuture<'a, ()> {
        Box::pin(async move {
            if claim.identity.is_some() {
                return Err(RayJournalError::InvalidClaim);
            }

            confirmed(
                database(
                    sqlx::query_as(
                        "WITH owner AS (SELECT vision_runtime.ray_scope_owned($1, $2) AS held),
                              inserted AS (
                                  INSERT INTO vision_runtime.ray_generation (
                                      scope, worker_id, nonce, tenant, binding, profile, model, requirements
                                  ) SELECT $1, $3, $4, $5, $6, $7, $8, $9 FROM owner WHERE held
                                    ON CONFLICT DO NOTHING RETURNING worker_id
                              )
                         SELECT held, EXISTS (SELECT 1 FROM inserted) FROM owner",
                    )
                    .bind(self.scope.as_str())
                    .bind(&self.owner)
                    .bind(Uuid::from(claim.worker))
                    .bind(Uuid::from(claim.nonce))
                    .bind(claim.affinity.tenant().as_str())
                    .bind(claim.affinity.binding().as_str())
                    .bind(claim.affinity.profile().as_str())
                    .bind(claim.affinity.model().as_str())
                    .bind(Json(claim.requirements))
                    .fetch_one(&mut self.connection),
                )
                .await?,
            )
        })
    }

    fn record_identity<'a>(
        &'a mut self,
        worker: WorkerId,
        nonce: WorkerId,
        identity: &'a RayActorIdentity,
    ) -> RayJournalFuture<'a, ()> {
        Box::pin(async move {
            confirmed(
                database(
                    sqlx::query_as(
                        "WITH owner AS (SELECT vision_runtime.ray_scope_owned($1, $2) AS held),
                              recorded AS (
                                  UPDATE vision_runtime.ray_generation
                                  SET ray_session = $5, ray_job = $6, ray_actor = $7
                                  FROM owner WHERE held AND scope = $1 AND worker_id = $3 AND nonce = $4
                                    AND (ray_actor IS NULL OR
                                         (ray_session, ray_job, ray_actor) = ($5, $6, $7))
                                  RETURNING worker_id
                              )
                         SELECT held, EXISTS (SELECT 1 FROM recorded) FROM owner",
                    )
                    .bind(self.scope.as_str())
                    .bind(&self.owner)
                    .bind(Uuid::from(worker))
                    .bind(Uuid::from(nonce))
                    .bind(identity.session().as_str())
                    .bind(identity.job().as_str())
                    .bind(identity.actor().as_str())
                    .fetch_one(&mut self.connection),
                )
                .await?,
            )
        })
    }

    fn confirm_retired(
        &mut self,
        worker: WorkerId,
        nonce: WorkerId,
    ) -> RayJournalFuture<'_, ()> {
        Box::pin(async move {
            // An absent generation makes a repeated confirmation a no-op.
            // An extant row with a different nonce is never released.
            confirmed(
                database(
                    sqlx::query_as(
                        "WITH owner AS (SELECT vision_runtime.ray_scope_owned($1, $2) AS held),
                              removed AS (
                                  DELETE FROM vision_runtime.ray_generation
                                  USING owner WHERE held AND scope = $1 AND worker_id = $3 AND nonce = $4
                                  RETURNING worker_id
                              )
                         SELECT held, EXISTS (SELECT 1 FROM removed) OR NOT EXISTS (
                             SELECT 1 FROM vision_runtime.ray_generation WHERE scope = $1 AND worker_id = $3
                         ) FROM owner",
                    )
                    .bind(self.scope.as_str())
                    .bind(&self.owner)
                    .bind(Uuid::from(worker))
                    .bind(Uuid::from(nonce))
                    .fetch_one(&mut self.connection),
                )
                .await?,
            )
        })
    }
}

fn read_claim(row: PgRow) -> Result<RayClaim, RayJournalError> {
    let identity = match (
        field::<Option<String>>(&row, "ray_session")?,
        field::<Option<String>>(&row, "ray_job")?,
        field::<Option<String>>(&row, "ray_actor")?,
    ) {
        (None, None, None) => None,
        (Some(session), Some(job), Some(actor)) => {
            Some(RayActorIdentity::new(
                runtime_identity::<RaySessionId>(session)?,
                runtime_identity::<RayJobId>(job)?,
                runtime_identity::<RayActorId>(actor)?,
            ))
        },
        _ => return Err(RayJournalError::InvalidClaim),
    };
    let affinity = Affinity::new(
        identity_field::<TenantId>(&row, "tenant")?,
        identity_field::<BindingId>(&row, "binding")?,
        identity_field::<ProfileId>(&row, "profile")?,
        identity_field::<ModelId>(&row, "model")?,
    );
    let Json(requirements) =
        field::<Json<Requirements>>(&row, "requirements")?;

    Ok(RayClaim {
        worker: WorkerId::try_from(field::<Uuid>(&row, "worker_id")?)
            .map_err(|_| RayJournalError::InvalidClaim)?,
        nonce: WorkerId::try_from(field::<Uuid>(&row, "nonce")?)
            .map_err(|_| RayJournalError::InvalidClaim)?,
        affinity,
        requirements,
        identity,
    })
}

fn runtime_identity<T: TryFrom<String>>(
    value: String,
) -> Result<T, RayJournalError> {
    T::try_from(value).map_err(|_| RayJournalError::InvalidClaim)
}

fn identity_field<T: TryFrom<String>>(
    row: &PgRow,
    column: &str,
) -> Result<T, RayJournalError> {
    T::try_from(field::<String>(row, column)?)
        .map_err(|_| RayJournalError::InvalidClaim)
}

fn field<T>(row: &PgRow, column: &str) -> Result<T, RayJournalError>
where
    for<'data> T:
        sqlx::Decode<'data, sqlx::Postgres> + sqlx::Type<sqlx::Postgres>,
{
    row.try_get(column)
        .map_err(|_| RayJournalError::InvalidClaim)
}

fn owner_held(held: bool) -> Result<(), RayJournalError> {
    if !held {
        return Err(RayJournalError::Fenced);
    }

    Ok(())
}

fn confirmed((held, changed): (bool, bool)) -> Result<(), RayJournalError> {
    owner_held(held)?;
    if !changed {
        return Err(RayJournalError::InvalidClaim);
    }

    Ok(())
}

async fn database<T>(
    operation: impl Future<Output = Result<T, sqlx::Error>>,
) -> Result<T, RayJournalError> {
    timeout(STORAGE_TIMEOUT, operation)
        .await
        .map_err(|_| RayJournalError::Unavailable)?
        .map_err(|_| RayJournalError::Unavailable)
}
