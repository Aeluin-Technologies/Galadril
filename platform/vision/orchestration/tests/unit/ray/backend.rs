//! Ray lifecycle tests covering recovery, cancellation and uncertain
//! cessation.

use std::error::Error;
use std::fs;
use std::future::ready;
use std::net::{SocketAddr, TcpStream};
use std::num::{NonZeroU16, NonZeroUsize};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use serde_json::{Map, Value};
use tokio::process::Command;
use tokio::time::{sleep, timeout};
use uuid::Uuid;

use super::{
    DriverExit, RayClaim, RayError, RayJournal, RayJournalError,
    RayJournalFuture, RayLimits, RayOrchestrator,
};
use crate::model::{BindingId, ModelId, ProfileId, TenantId};
use crate::supervisor::Affinity;
use crate::wire::{
    RayActorIdentity, Requirements, ResourceVector, RuntimeName, WorkerId,
};

const FIXTURE: &str = r#"
loads=0
executions=0
held=
late=
waiting=
rejected=
while IFS= read -r request; do
    id=${request#*\"id\":}
    id=${id%%,*}
    worker=${request#*\"worker\":\"}
    worker=${worker%%\"*}

    case "$request" in
        *'"type":"start"'*) outcome='{"type":"ack"}' ;;
        *'"type":"load"'*)
            loads=$((loads + 1))
            outcome='{"type":"ack"}' ;;
        *'"type":"begin_execution"'*)
            case "$request" in
                *'"block":true'*)
                    held="$worker"
                    : > "$1.started" ;;
                *'"reject_poll":true'*) rejected="$worker" ;;
                *'"sdk_wait":true'*)
                    if [ -n "$waiting" ]; then exit 1; fi
                    waiting="$worker" ;;
                *'"release":true'*) : > "$1.release" ;;
                *'"late":true'*)
                    late="$worker"
                    sleep 0.18 ;;
                *'"corrupt":true'*) id=$((id + 1)) ;;
                *'"unavailable":true'*)
                    printf '{"version":1,"id":%s,"outcome":{"type":"error","code":"unavailable"}}\n' "$id"
                    continue ;;
            esac
            outcome='{"type":"ack"}' ;;
        *'"type":"poll_execution"'*)
            if [ "$worker" = "$rejected" ]; then
                printf '{"version":1,"id":%s,"outcome":{"type":"error","code":"invalid_request"}}\n' "$id"
                continue
            fi
            if [ "$worker" = "$waiting" ]; then
                waiting=settled
                printf '{"version":1,"id":%s,"outcome":{"type":"pending"}}\n' "$id"
                continue
            fi
            if [ "$worker" = "$late" ]; then
                sleep 0.18
                late=
            fi
            if [ "$worker" = "$held" ] && [ ! -f "$1.release" ]; then
                outcome='{"type":"pending"}'
            else
                executions=$((executions + 1))
                output=$(printf '{"worker":"%s","loads":%s,"executions":%s}' "$worker" "$loads" "$executions")
                outcome=$(printf '{"type":"result","output":%s}' "$output")
            fi ;;
        *'"type":"execute"'*)
            case "$request" in
                *'"block":true'*)
                    : > "$1.started"
                    while [ ! -f "$1.release" ]; do sleep 0.02; done ;;
                *'"corrupt":true'*) id=$((id + 1)) ;;
                *'"unavailable":true'* | *'"sdk_wait":true'*)
                    printf '{"version":1,"id":%s,"outcome":{"type":"error","code":"unavailable"}}\n' "$id"
                    continue ;;
            esac

            executions=$((executions + 1))
            output=$(printf '{"worker":"%s","loads":%s,"executions":%s}' "$worker" "$loads" "$executions")
            outcome=$(printf '{"type":"result","output":%s}' "$output") ;;
        *'"type":"destroy"'*)
            if [ "$2" = "uncertain" ]; then
                outcome='{"type":"error","code":"termination_unconfirmed"}'
            else
                outcome='{"type":"ack"}'
            fi ;;
        *) exit 2 ;;
    esac
    printf '{"version":1,"id":%s,"outcome":%s}\n' "$id" "$outcome"
done
"#;

fn affinity(tenant: &str) -> Result<Affinity, Box<dyn Error>> {
    Ok(Affinity::new(
        TenantId::try_from(tenant)?,
        BindingId::try_from("revision-1")?,
        ProfileId::try_from("fixture")?,
        ModelId::try_from("model-1")?,
    ))
}

fn fixtures(
    marker: Option<&PathBuf>,
    uncertain: bool,
    worker_count: NonZeroUsize,
) -> Result<(RayOrchestrator, Requirements, RuntimeName), Box<dyn Error>> {
    fixture_with_idle_timeout(
        marker,
        uncertain,
        worker_count,
        Duration::from_secs(60),
    )
}

fn fixture_with_idle_timeout(
    marker: Option<&PathBuf>,
    uncertain: bool,
    worker_count: NonZeroUsize,
    idle_timeout: Duration,
) -> Result<(RayOrchestrator, Requirements, RuntimeName), Box<dyn Error>> {
    fixture_with_timeouts(
        marker,
        uncertain,
        worker_count,
        idle_timeout,
        Duration::from_secs(5),
        Duration::from_secs(5),
    )
}

fn fixture_with_timeouts(
    marker: Option<&PathBuf>,
    uncertain: bool,
    worker_count: NonZeroUsize,
    idle_timeout: Duration,
    operation_timeout: Duration,
    execution_timeout: Duration,
) -> Result<(RayOrchestrator, Requirements, RuntimeName), Box<dyn Error>> {
    let markers = marker.map_or_else(PathBuf::new, PathBuf::from);
    let mut command = Command::new("/bin/sh");
    command
        .args(["-c", FIXTURE, "vision-fixture"])
        .arg(markers)
        .arg(if uncertain { "uncertain" } else { "confirmed" });

    let capacity = ResourceVector::new(200, 2048, 0, 0);
    let limits = RayLimits {
        capacity,
        tenant_capacity: capacity,
        worker_limit: worker_count,
        idle_timeout,
        queue_capacity: NonZeroU16::MIN,
        max_frame_bytes: NonZeroUsize::new(1024)
            .ok_or("invalid frame limit")?,
        operation_timeout,
        execution_timeout,
    };
    Ok((
        RayOrchestrator::spawn(command, limits)?,
        Requirements::try_from(ResourceVector::new(100, 1024, 0, 0))?,
        RuntimeName::try_from("predict")?,
    ))
}

#[tokio::test]
async fn single_slot_collects_the_same_execution_after_an_sdk_wait_expires()
-> Result<(), Box<dyn Error>> {
    let (mut driver, requirements, entrypoint) =
        fixtures(None, false, NonZeroUsize::MIN)?;
    let result = driver
        .execute(
            affinity("tenant-a")?,
            requirements,
            entrypoint,
            Map::from_iter([("sdk_wait".to_owned(), Value::Bool(true))]),
        )
        .await?;
    assert_eq!(result.get("executions"), Some(&Value::from(1)));
    assert!(driver.shutdown().await?.unconfirmed_workers().is_empty());
    Ok(())
}

#[tokio::test]
async fn reuses_warm_worker_only_inside_the_same_tenant()
-> Result<(), Box<dyn Error>> {
    let worker_count = NonZeroUsize::new(2).ok_or("invalid worker count")?;
    let (mut driver, requirements, entrypoint) =
        fixtures(None, false, worker_count)?;
    let first = driver
        .execute(
            affinity("tenant-a")?,
            requirements,
            entrypoint.clone(),
            Map::new(),
        )
        .await?;
    let again = driver
        .execute(
            affinity("tenant-a")?,
            requirements,
            entrypoint.clone(),
            Map::new(),
        )
        .await?;
    let other = driver
        .execute(affinity("tenant-b")?, requirements, entrypoint, Map::new())
        .await?;

    assert_eq!(first.get("worker"), again.get("worker"));
    assert_ne!(again.get("worker"), other.get("worker"));
    assert_eq!(again.get("loads"), Some(&Value::from(1)));
    assert_eq!(other.get("loads"), Some(&Value::from(2)));
    assert!(driver.shutdown().await?.unconfirmed_workers().is_empty());

    Ok(())
}

#[tokio::test]
async fn cold_affinity_replaces_a_confirmed_idle_actor_before_idle_expiry()
-> Result<(), Box<dyn Error>> {
    let (mut driver, requirements, entrypoint) =
        fixtures(None, false, NonZeroUsize::MIN)?;
    let first = driver
        .execute(
            affinity("tenant-a")?,
            requirements,
            entrypoint.clone(),
            Map::new(),
        )
        .await?;
    let replacement = driver
        .execute(affinity("tenant-b")?, requirements, entrypoint, Map::new())
        .await?;

    assert_ne!(first.get("worker"), replacement.get("worker"));
    assert_eq!(replacement.get("loads"), Some(&Value::from(2)));
    assert!(driver.shutdown().await?.unconfirmed_workers().is_empty());
    Ok(())
}

#[tokio::test]
async fn cold_affinity_keeps_unconfirmed_and_unhelpful_idle_reservations()
-> Result<(), Box<dyn Error>> {
    let (mut driver, requirements, entrypoint) =
        fixtures(None, true, NonZeroUsize::MIN)?;
    let original = driver
        .execute(
            affinity("tenant-a")?,
            requirements,
            entrypoint.clone(),
            Map::new(),
        )
        .await?;

    let oversized =
        Requirements::try_from(ResourceVector::new(300, 2048, 0, 0))?;
    let rejected = driver
        .execute(
            affinity("tenant-b")?,
            oversized,
            entrypoint.clone(),
            Map::new(),
        )
        .await;
    assert!(matches!(rejected, Err(RayError::Admission(_))));
    let warm = driver
        .execute(
            affinity("tenant-a")?,
            requirements,
            entrypoint.clone(),
            Map::new(),
        )
        .await?;
    assert_eq!(warm.get("worker"), original.get("worker"));

    let uncertain = driver
        .execute(
            affinity("tenant-b")?,
            requirements,
            entrypoint.clone(),
            Map::new(),
        )
        .await;
    assert!(matches!(uncertain, Err(RayError::Admission(_))));
    let still_reserved = driver
        .execute(affinity("tenant-a")?, requirements, entrypoint, Map::new())
        .await;
    assert!(matches!(still_reserved, Err(RayError::Admission(_))));
    assert_eq!(driver.shutdown().await?.unconfirmed_workers().len(), 1);
    Ok(())
}

#[tokio::test]
async fn cold_affinity_replaces_the_least_recently_used_eligible_actor()
-> Result<(), Box<dyn Error>> {
    let (mut driver, requirements, entrypoint) =
        fixtures(None, false, NonZeroUsize::try_from(2)?)?;
    let first = driver
        .execute(
            affinity("tenant-a")?,
            requirements,
            entrypoint.clone(),
            Map::new(),
        )
        .await?;
    let second = driver
        .execute(
            affinity("tenant-b")?,
            requirements,
            entrypoint.clone(),
            Map::new(),
        )
        .await?;
    driver
        .execute(
            affinity("tenant-a")?,
            requirements,
            entrypoint.clone(),
            Map::new(),
        )
        .await?;
    let replacement = driver
        .execute(
            affinity("tenant-c")?,
            requirements,
            entrypoint.clone(),
            Map::new(),
        )
        .await?;
    let retained = driver
        .execute(affinity("tenant-a")?, requirements, entrypoint, Map::new())
        .await?;

    assert_ne!(replacement.get("worker"), second.get("worker"));
    assert_eq!(retained.get("worker"), first.get("worker"));
    assert_eq!(retained.get("loads"), Some(&Value::from(3)));
    assert!(driver.shutdown().await?.unconfirmed_workers().is_empty());
    Ok(())
}

#[tokio::test]
async fn lost_driver_link_quarantines_all_connected_generations()
-> Result<(), Box<dyn Error>> {
    let worker_count = NonZeroUsize::new(2).ok_or("invalid worker count")?;
    let (mut driver, requirements, entrypoint) =
        fixtures(None, false, worker_count)?;
    driver
        .execute(
            affinity("tenant-a")?,
            requirements,
            entrypoint.clone(),
            Map::new(),
        )
        .await?;
    let result = driver
        .execute(
            affinity("tenant-b")?,
            requirements,
            entrypoint.clone(),
            Map::from_iter([("corrupt".to_owned(), Value::Bool(true))]),
        )
        .await;
    assert!(matches!(result, Err(RayError::Session(_))));

    let next = driver
        .execute(affinity("tenant-a")?, requirements, entrypoint, Map::new())
        .await;
    assert!(matches!(next, Err(RayError::DriverUnavailable)));
    let report = driver.shutdown().await?;
    assert_eq!(report.unconfirmed_workers().len(), 2);
    assert_eq!(report.driver_exit(), DriverExit::Ungraceful);

    Ok(())
}

#[tokio::test]
async fn unknown_remote_stop_is_not_confirmed_by_direct_driver_exit()
-> Result<(), Box<dyn Error>> {
    let (mut driver, requirements, entrypoint) =
        fixtures(None, true, NonZeroUsize::MIN)?;
    driver
        .execute(affinity("tenant-a")?, requirements, entrypoint, Map::new())
        .await?;
    let report = driver.shutdown().await?;
    assert_eq!(report.unconfirmed_workers().len(), 1);
    assert_eq!(report.driver_exit(), DriverExit::Graceful);
    assert_eq!(driver.shutdown().await?.unconfirmed_workers().len(), 1);

    Ok(())
}

#[tokio::test]
async fn rejecting_an_oversized_local_frame_keeps_the_warm_actor()
-> Result<(), Box<dyn Error>> {
    let (mut driver, requirements, entrypoint) =
        fixtures(None, false, NonZeroUsize::MIN)?;
    let first = driver
        .execute(
            affinity("tenant-a")?,
            requirements,
            entrypoint.clone(),
            Map::new(),
        )
        .await?;
    let result = driver
        .execute(
            affinity("tenant-a")?,
            requirements,
            entrypoint.clone(),
            Map::from_iter([(
                "payload".to_owned(),
                Value::String("x".repeat(4096)),
            )]),
        )
        .await;
    assert!(matches!(result, Err(error) if error.cessation_confirmed()));

    let next = driver
        .execute(affinity("tenant-a")?, requirements, entrypoint, Map::new())
        .await?;
    assert_eq!(next.get("worker"), first.get("worker"));
    assert_eq!(next.get("executions"), Some(&Value::from(2)));
    assert!(driver.shutdown().await?.unconfirmed_workers().is_empty());

    Ok(())
}

#[tokio::test]
async fn retires_an_expired_idle_actor_before_admitting_a_new_generation()
-> Result<(), Box<dyn Error>> {
    let (mut driver, requirements, entrypoint) = fixture_with_idle_timeout(
        None,
        false,
        NonZeroUsize::MIN,
        Duration::from_millis(20),
    )?;
    let first = driver
        .execute(
            affinity("tenant-a")?,
            requirements,
            entrypoint.clone(),
            Map::new(),
        )
        .await?;
    sleep(Duration::from_millis(80)).await;
    let replacement = driver
        .execute(affinity("tenant-a")?, requirements, entrypoint, Map::new())
        .await?;
    assert_ne!(replacement.get("worker"), first.get("worker"));
    assert_eq!(replacement.get("loads"), Some(&Value::from(2)));
    assert!(driver.shutdown().await?.unconfirmed_workers().is_empty());

    Ok(())
}

struct Markers(PathBuf);

impl Markers {
    fn new() -> Self {
        Self(
            std::env::temp_dir()
                .join(format!("vision-ray-{}", Uuid::new_v4())),
        )
    }

    fn started(&self) -> PathBuf {
        self.0.with_extension("started")
    }

    fn release(&self) -> PathBuf {
        self.0.with_extension("release")
    }
}

impl Drop for Markers {
    fn drop(&mut self) {
        let _started = fs::remove_file(self.started());
        let _released = fs::remove_file(self.release());
    }
}

#[tokio::test]
async fn dropping_a_caller_does_not_cancel_native_work_or_relaunch_the_driver()
-> Result<(), Box<dyn Error>> {
    let markers = Markers::new();
    let (mut driver, requirements, entrypoint) =
        fixtures(Some(&markers.0), false, NonZeroUsize::MIN)?;
    {
        let active = driver.execute(
            affinity("tenant-a")?,
            requirements,
            entrypoint.clone(),
            Map::from_iter([("block".to_owned(), Value::Bool(true))]),
        );
        tokio::pin!(active);
        tokio::select! {
            result = &mut active => return Err(format!("blocked operation replied: {result:?}").into()),
            _ = timeout(Duration::from_secs(2), async {
                while !markers.started().is_file() {
                    sleep(Duration::from_millis(10)).await;
                }
            }) => {}
        }
        assert!(markers.started().is_file());

        let queued = driver.execute(
            affinity("tenant-a")?,
            requirements,
            entrypoint.clone(),
            Map::new(),
        );
        tokio::pin!(queued);
        tokio::select! {
            biased;
            result = &mut queued => return Err(format!("queued operation replied: {result:?}").into()),
            () = ready(()) => {}
        }
        let saturated = driver
            .execute(
                affinity("tenant-a")?,
                requirements,
                entrypoint.clone(),
                Map::new(),
            )
            .await;
        assert!(matches!(saturated, Err(RayError::QueueFull)));
    }

    fs::write(markers.release(), b"")?;
    timeout(Duration::from_secs(2), async {
        while driver.queue.capacity() == 0 {
            sleep(Duration::from_millis(10)).await;
        }
    })
    .await?;
    let output = driver
        .execute(affinity("tenant-a")?, requirements, entrypoint, Map::new())
        .await?;
    assert_eq!(output.get("executions"), Some(&Value::from(2)));
    assert_eq!(output.get("loads"), Some(&Value::from(1)));
    assert!(driver.shutdown().await?.unconfirmed_workers().is_empty());

    Ok(())
}

#[tokio::test]
async fn independent_actor_runs_while_a_cancelled_caller_still_holds_its_generation()
-> Result<(), Box<dyn Error>> {
    let markers = Markers::new();
    let (mut driver, requirements, entrypoint) =
        fixtures(Some(&markers.0), false, NonZeroUsize::try_from(2)?)?;
    {
        let active = driver.execute(
            affinity("tenant-a")?,
            requirements,
            entrypoint.clone(),
            Map::from_iter([("block".to_owned(), Value::Bool(true))]),
        );
        tokio::pin!(active);
        tokio::select! {
            result = &mut active => return Err(format!("blocked operation replied: {result:?}").into()),
            arrived = timeout(Duration::from_secs(2), async {
                while !markers.started().is_file() {
                    sleep(Duration::from_millis(10)).await;
                }
            }) => arrived?,
        }
    }

    let second = timeout(
        Duration::from_secs(2),
        driver.execute(
            affinity("tenant-b")?,
            requirements,
            entrypoint.clone(),
            Map::from_iter([("release".to_owned(), Value::Bool(true))]),
        ),
    )
    .await??;
    assert_eq!(second.get("loads"), Some(&Value::from(2)));
    let report = driver.shutdown().await?;
    assert!(report.unconfirmed_workers().is_empty());
    assert_eq!(report.driver_exit(), DriverExit::Graceful);
    Ok(())
}

#[tokio::test]
async fn rejected_poll_is_not_a_rejected_execution()
-> Result<(), Box<dyn Error>> {
    let (mut driver, requirements, entrypoint) =
        fixtures(None, true, NonZeroUsize::try_from(2)?)?;
    let error = driver
        .execute(
            affinity("tenant-a")?,
            requirements,
            entrypoint,
            Map::from_iter([("reject_poll".to_owned(), Value::Bool(true))]),
        )
        .await
        .err()
        .ok_or("rejected poll yielded a result")?;
    assert!(!error.cessation_confirmed());
    assert_eq!(driver.shutdown().await?.unconfirmed_workers().len(), 1);
    Ok(())
}

#[tokio::test]
async fn the_execution_budget_alone_controls_result_eligibility()
-> Result<(), Box<dyn Error>> {
    for (operation_timeout, execution_timeout, eligible) in [
        (Duration::from_millis(300), Duration::from_secs(2), true),
        (Duration::from_secs(1), Duration::from_millis(200), false),
    ] {
        let markers = Markers::new();
        let (mut driver, requirements, entrypoint) = fixture_with_timeouts(
            Some(&markers.0),
            false,
            NonZeroUsize::MIN,
            Duration::from_secs(60),
            operation_timeout,
            execution_timeout,
        )?;
        let blocked = driver.execute(
            affinity("tenant-a")?,
            requirements,
            entrypoint,
            Map::from_iter([("block".to_owned(), Value::Bool(true))]),
        );
        let release = async {
            while !markers.started().is_file() {
                sleep(Duration::from_millis(5)).await;
            }
            sleep(Duration::from_millis(375)).await;
            fs::write(markers.release(), b"")
        };
        let (result, released) = timeout(Duration::from_secs(2), async {
            tokio::join!(blocked, release)
        })
        .await?;
        released?;
        if eligible {
            assert_eq!(result?.get("executions"), Some(&Value::from(1)));
        } else {
            assert!(matches!(result, Err(RayError::DeadlineSettled)));
        }
        assert!(driver.shutdown().await?.unconfirmed_workers().is_empty());
    }
    Ok(())
}

#[tokio::test]
async fn asynchronous_deadline_keeps_capacity_reserved_until_physical_stop()
-> Result<(), Box<dyn Error>> {
    let markers = Markers::new();
    let (mut driver, requirements, entrypoint) = fixture_with_timeouts(
        Some(&markers.0),
        true,
        NonZeroUsize::try_from(2)?,
        Duration::from_secs(60),
        Duration::from_millis(100),
        Duration::from_millis(100),
    )?;
    let timed_out = driver
        .execute(
            affinity("tenant-a")?,
            requirements,
            entrypoint.clone(),
            Map::from_iter([("block".to_owned(), Value::Bool(true))]),
        )
        .await;
    assert!(matches!(timed_out, Err(RayError::InvocationDeadline)));

    driver
        .execute(
            affinity("tenant-b")?,
            requirements,
            entrypoint.clone(),
            Map::new(),
        )
        .await?;
    let over_capacity = driver
        .execute(affinity("tenant-c")?, requirements, entrypoint, Map::new())
        .await;
    assert!(matches!(
        over_capacity,
        Err(RayError::Admission(
            crate::supervisor::LifecycleError::WorkerLimit
        ))
    ));
    let report = driver.shutdown().await?;
    assert_eq!(report.unconfirmed_workers().len(), 2);
    assert_eq!(report.driver_exit(), DriverExit::Graceful);
    Ok(())
}

#[tokio::test]
async fn a_late_result_is_discarded_after_confirming_execution_settlement()
-> Result<(), Box<dyn Error>> {
    let (mut driver, requirements, entrypoint) = fixture_with_timeouts(
        None,
        false,
        NonZeroUsize::try_from(2)?,
        Duration::from_secs(60),
        Duration::from_millis(300),
        Duration::from_millis(300),
    )?;
    let late = driver
        .execute(
            affinity("tenant-a")?,
            requirements,
            entrypoint.clone(),
            Map::from_iter([("late".to_owned(), Value::Bool(true))]),
        )
        .await;
    assert!(matches!(late, Err(RayError::DeadlineSettled)));
    let reused = driver
        .execute(affinity("tenant-a")?, requirements, entrypoint, Map::new())
        .await?;
    assert_eq!(reused.get("loads"), Some(&Value::from(1)));
    assert!(driver.shutdown().await?.unconfirmed_workers().is_empty());
    Ok(())
}

const JOURNALED_FIXTURE: &str = r#"
inspections=0
retirements=0
while IFS= read -r request; do
    id=${request#*\"id\":}
    id=${id%%,*}
    identity='{"type":"identity","identity":{"session":"session-1","job":"job-1","actor":"actor-1"}}'
    case "$request" in
        *'"type":"inspect"'*)
            inspections=$((inspections + 1))
            if [ "$1" = "missing" ] || { [ "$1" = "retry" ] && [ "$inspections" = "1" ]; }; then
                outcome='{"type":"error","code":"unavailable"}'
            else
                outcome="$identity"
            fi ;;
        *'"type":"start_recoverable"'*) outcome="$identity" ;;
        *'"type":"reconcile"'*)
            retirements=$((retirements + 1))
            if [ "$1" = "proof" ] && [ "$retirements" -gt 1 ]; then
                outcome='{"type":"error","code":"termination_unconfirmed"}'
            else
                outcome='{"type":"ack"}'
            fi ;;
        *'"type":"load"'* | *'"type":"begin_execution"'*) outcome='{"type":"ack"}' ;;
        *'"type":"execute"'* | *'"type":"poll_execution"'*)
            if [ "$1" = "fence" ]; then : > "$2"; fi
            outcome='{"type":"result","output":{"position":1}}' ;;
        *) exit 2 ;;
    esac
    printf '{"version":1,"id":%s,"outcome":%s}\n' "$id" "$outcome"
done
"#;

#[derive(Clone, Default)]
struct TestJournal {
    claims: Arc<Mutex<Vec<RayClaim>>>,
    retirement_outage: Arc<AtomicBool>,
    fence_marker: Option<PathBuf>,
}

impl TestJournal {
    fn seed(claim: RayClaim) -> Self {
        Self {
            claims: Arc::new(Mutex::new(vec![claim])),
            ..Self::default()
        }
    }

    fn claims(
        &self,
    ) -> Result<std::sync::MutexGuard<'_, Vec<RayClaim>>, RayJournalError>
    {
        self.claims.lock().map_err(|_| RayJournalError::Unavailable)
    }
}

impl RayJournal for TestJournal {
    fn outstanding(&mut self) -> RayJournalFuture<'_, Vec<RayClaim>> {
        Box::pin(async move { Ok(self.claims()?.clone()) })
    }

    fn ensure_owner(&mut self) -> RayJournalFuture<'_, ()> {
        let owner = if self.fence_marker.as_deref().is_some_and(Path::is_file)
        {
            Err(RayJournalError::Fenced)
        } else {
            Ok(())
        };
        Box::pin(ready(owner))
    }

    fn prepare<'a>(
        &'a mut self,
        claim: &'a RayClaim,
    ) -> RayJournalFuture<'a, ()> {
        Box::pin(async move {
            self.claims()?.push(claim.clone());
            Ok(())
        })
    }

    fn record_identity<'a>(
        &'a mut self,
        worker: WorkerId,
        nonce: WorkerId,
        identity: &'a RayActorIdentity,
    ) -> RayJournalFuture<'a, ()> {
        Box::pin(async move {
            let mut claims = self.claims()?;
            let claim = claims
                .iter_mut()
                .find(|claim| claim.worker == worker && claim.nonce == nonce)
                .ok_or(RayJournalError::InvalidClaim)?;
            claim.identity = Some(identity.clone());
            Ok(())
        })
    }

    fn confirm_retired(
        &mut self,
        worker: WorkerId,
        nonce: WorkerId,
    ) -> RayJournalFuture<'_, ()> {
        Box::pin(async move {
            if self.retirement_outage.swap(false, Ordering::SeqCst) {
                return Err(RayJournalError::Unavailable);
            }
            self.claims()?.retain(|claim| {
                claim.worker != worker || claim.nonce != nonce
            });
            Ok(())
        })
    }
}

fn journal_fixture(
    mode: &str,
) -> Result<(Command, RayLimits, TestJournal, RayClaim), Box<dyn Error>> {
    let claim = RayClaim {
        worker: WorkerId::fresh(),
        nonce: WorkerId::fresh(),
        affinity: affinity("tenant-a")?,
        requirements: Requirements::try_from(ResourceVector::new(
            100, 1024, 0, 0,
        ))?,
        identity: None,
    };
    let journal = TestJournal::seed(claim.clone());
    let mut command = Command::new("/bin/sh");
    command
        .args(["-c", JOURNALED_FIXTURE, "vision-fixture"])
        .arg(mode);
    let limits = ray_fixture_limits(NonZeroUsize::MIN)?;
    Ok((command, limits, journal, claim))
}

#[tokio::test]
async fn missing_prepared_actor_stays_quarantined_across_restart()
-> Result<(), Box<dyn Error>> {
    let (command, limits, journal, claim) = journal_fixture("missing")?;
    let mut driver = RayOrchestrator::spawn_recoverable(
        command,
        limits,
        Box::new(journal.clone()),
    )
    .await?;
    let result = driver
        .execute(
            affinity("tenant-b")?,
            claim.requirements,
            RuntimeName::try_from("predict")?,
            Map::new(),
        )
        .await;
    assert!(matches!(
        result,
        Err(RayError::Admission(
            crate::supervisor::LifecycleError::WorkerLimit
        ))
    ));
    assert_eq!(
        driver.shutdown().await?.unconfirmed_workers(),
        &[claim.worker]
    );
    assert_eq!(journal.claims()?.len(), 1);
    Ok(())
}

#[tokio::test]
async fn restarted_driver_retires_a_prepared_actor_before_reusing_capacity()
-> Result<(), Box<dyn Error>> {
    let (command, limits, journal, claim) = journal_fixture("ready")?;
    let mut driver = RayOrchestrator::spawn_recoverable(
        command,
        limits,
        Box::new(journal.clone()),
    )
    .await?;
    driver
        .execute(
            affinity("tenant-a")?,
            claim.requirements,
            RuntimeName::try_from("predict")?,
            Map::new(),
        )
        .await?;

    {
        let claims = journal.claims()?;
        let running = claims.first().ok_or("missing running actor claim")?;
        assert_eq!(claims.len(), 1);
        assert_ne!(running.worker, claim.worker);
        assert!(running.identity.is_some());
    }
    assert!(driver.shutdown().await?.unconfirmed_workers().is_empty());
    assert!(journal.claims()?.is_empty());
    Ok(())
}

#[test]
fn retirement_backoff_caps_delay_and_attempts() {
    assert_eq!(super::retirement_delay(0), Some(Duration::from_millis(250)));
    assert_eq!(super::retirement_delay(1), Some(Duration::from_millis(500)));
    assert_eq!(super::retirement_delay(7), Some(Duration::from_secs(30)));
    assert_eq!(super::retirement_delay(8), None);
}

#[tokio::test]
async fn transient_reconciliation_failure_releases_capacity_after_retry()
-> Result<(), Box<dyn Error>> {
    let (command, limits, journal, claim) = journal_fixture("retry")?;
    let mut driver = RayOrchestrator::spawn_recoverable(
        command,
        limits,
        Box::new(journal.clone()),
    )
    .await?;
    wait_for_retirement(&journal).await?;
    driver
        .execute(
            affinity("tenant-b")?,
            claim.requirements,
            RuntimeName::try_from("predict")?,
            Map::new(),
        )
        .await?;
    assert!(driver.shutdown().await?.unconfirmed_workers().is_empty());
    Ok(())
}

#[tokio::test]
async fn journal_retry_reuses_confirmed_physical_cessation()
-> Result<(), Box<dyn Error>> {
    let (command, limits, journal, _) = journal_fixture("proof")?;
    journal.retirement_outage.store(true, Ordering::SeqCst);
    let mut driver = RayOrchestrator::spawn_recoverable(
        command,
        limits,
        Box::new(journal.clone()),
    )
    .await?;
    wait_for_retirement(&journal).await?;
    assert!(driver.shutdown().await?.unconfirmed_workers().is_empty());
    Ok(())
}

async fn wait_for_retirement(
    journal: &TestJournal,
) -> Result<(), Box<dyn Error>> {
    timeout(Duration::from_secs(3), async {
        while !journal.claims()?.is_empty() {
            sleep(Duration::from_millis(10)).await;
        }
        Ok::<(), RayJournalError>(())
    })
    .await??;
    Ok(())
}

#[tokio::test]
async fn settled_results_are_withheld_when_the_journal_owner_was_fenced()
-> Result<(), Box<dyn Error>> {
    for worker_count in [NonZeroUsize::MIN, NonZeroUsize::try_from(2)?] {
        let marker = Markers::new();
        let mut command = Command::new("/bin/sh");
        command
            .args(["-c", JOURNALED_FIXTURE, "vision-fixture", "fence"])
            .arg(marker.started());
        let journal = TestJournal {
            fence_marker: Some(marker.started()),
            ..TestJournal::default()
        };
        let mut driver = RayOrchestrator::spawn_recoverable(
            command,
            ray_fixture_limits(worker_count)?,
            Box::new(journal.clone()),
        )
        .await?;
        let requirements =
            Requirements::try_from(ResourceVector::new(100, 1024, 0, 0))?;
        let result = driver
            .execute(
                affinity("tenant-a")?,
                requirements,
                RuntimeName::try_from("predict")?,
                Map::new(),
            )
            .await;
        assert!(marker.started().is_file());
        assert!(matches!(
            result,
            Err(RayError::Journal(RayJournalError::Fenced))
        ));
        assert_eq!(journal.claims()?.len(), 1);
        let report = driver.shutdown().await?;
        assert_eq!(report.unconfirmed_workers().len(), 1);
    }
    Ok(())
}

fn ray_fixture_command() -> Result<Command, Box<dyn Error>> {
    let interpreter = std::env::var_os("VISION_RAY_TEST_PYTHON").ok_or(
        "set VISION_RAY_TEST_PYTHON to the locked Python interpreter",
    )?;
    let manifest = option_env!("CARGO_MANIFEST_DIR")
        .ok_or("the fixture must run from the orchestration Cargo target")?;
    let adapter = Path::new(manifest).join("../execution_adapter");
    let mut command = Command::new(interpreter);
    command
        .arg(adapter.join("tests/test_managed_ray.py"))
        .env("PYTHONPATH", &adapter)
        .env("RAY_AUTH_MODE", "token")
        .env("RAY_USAGE_STATS_ENABLED", "0")
        .env("RAY_ENABLE_UV_RUN_RUNTIME_ENV", "0");

    Ok(command)
}

fn ray_fixture_limits(
    workers: NonZeroUsize,
) -> Result<RayLimits, Box<dyn Error>> {
    let capacity = ResourceVector::new(200, 2048, 0, 0);
    Ok(RayLimits {
        capacity,
        tenant_capacity: capacity,
        worker_limit: workers,
        queue_capacity: NonZeroU16::MIN,
        max_frame_bytes: NonZeroUsize::try_from(1024 * 1024)?,
        idle_timeout: Duration::from_secs(60),
        operation_timeout: Duration::from_secs(60),
        execution_timeout: Duration::from_secs(60),
    })
}

#[tokio::test]
#[ignore = "requires an installed Ray 2.59 environment and local loopback sockets"]
async fn rust_drives_the_managed_cpu_ray_actor_to_confirmed_exit()
-> Result<(), Box<dyn Error>> {
    let mut command = ray_fixture_command()?;
    command
        .arg("--run-managed-ray")
        .env("RAY_AUTH_TOKEN", Uuid::new_v4().to_string());
    let limits = ray_fixture_limits(NonZeroUsize::MIN)?;
    let journal = TestJournal::default();
    let mut driver = RayOrchestrator::spawn_recoverable(
        command,
        limits,
        Box::new(journal.clone()),
    )
    .await?;
    let requirements =
        Requirements::try_from(ResourceVector::new(100, 1024, 0, 0))?;
    let entrypoint = RuntimeName::try_from("predict")?;
    let input = Map::from_iter([
        ("batch".to_owned(), Value::from(1)),
        ("check_affinity".to_owned(), Value::Bool(true)),
    ]);
    let output = driver
        .execute(
            affinity("tenant-a")?,
            requirements,
            entrypoint.clone(),
            input.clone(),
        )
        .await?;
    let replacement = driver
        .execute(affinity("tenant-b")?, requirements, entrypoint, input)
        .await?;

    assert_eq!(output.get("model"), Some(&Value::from("model-1")));
    assert_eq!(output.get("entrypoint"), Some(&Value::from("predict")));
    assert_eq!(output.get("batch"), Some(&Value::from(1)));
    assert_ne!(replacement.get("instance_id"), output.get("instance_id"));
    assert_eq!(journal.claims()?.len(), 1);
    let report = driver.shutdown().await?;
    assert!(report.unconfirmed_workers().is_empty());
    assert_eq!(report.driver_exit(), DriverExit::Graceful);
    assert!(journal.claims()?.is_empty());

    Ok(())
}

#[tokio::test]
#[ignore = "requires a dedicated external Ray 2.59 head"]
async fn rust_drives_external_cpu_ray_actors_without_stopping_the_head()
-> Result<(), Box<dyn Error>> {
    let address = std::env::var("VISION_RAY_TEST_ADDRESS")?;
    let endpoint: SocketAddr = address.trim_start_matches("ray://").parse()?;
    let gcs: SocketAddr =
        std::env::var("VISION_RAY_TEST_GCS_ENDPOINT")?.parse()?;
    if !endpoint.ip().is_loopback() || !gcs.ip().is_loopback() {
        return Err(
            "the external Ray fixture must use loopback endpoints".into()
        );
    }

    let mut command = ray_fixture_command()?;
    command.arg("--run-distributed-ray").arg(address);
    let worker_count = NonZeroUsize::try_from(2)?;
    let mut driver =
        RayOrchestrator::spawn(command, ray_fixture_limits(worker_count)?)?;
    let requirements =
        Requirements::try_from(ResourceVector::new(100, 1024, 0, 0))?;
    let entrypoint = RuntimeName::try_from("predict")?;
    let input =
        Map::from_iter([("check_affinity".to_owned(), Value::Bool(true))]);
    let first = driver
        .execute(
            affinity("tenant-a")?,
            requirements,
            entrypoint.clone(),
            input.clone(),
        )
        .await?;
    let warm = driver
        .execute(
            affinity("tenant-a")?,
            requirements,
            entrypoint.clone(),
            input.clone(),
        )
        .await?;
    let isolated = driver
        .execute(affinity("tenant-b")?, requirements, entrypoint, input)
        .await?;

    assert_eq!(first.get("model"), Some(&Value::from("model-1")));
    let instance = first
        .get("instance_id")
        .ok_or("missing initial actor identity")?;
    assert_eq!(warm.get("instance_id"), Some(instance));
    assert_ne!(
        isolated
            .get("instance_id")
            .ok_or("missing isolated actor identity")?,
        instance
    );
    let report = driver.shutdown().await?;
    assert!(report.unconfirmed_workers().is_empty());
    assert_eq!(report.driver_exit(), DriverExit::Graceful);

    let _alive = TcpStream::connect_timeout(&gcs, Duration::from_secs(2))?;

    Ok(())
}

#[tokio::test]
#[ignore = "requires an installed Ray 2.59 environment and local loopback sockets"]
async fn real_cpu_ray_actors_reach_shared_barrier_concurrently()
-> Result<(), Box<dyn Error>> {
    let markers = Markers::new();
    let mut command = ray_fixture_command()?;
    match std::env::var("VISION_RAY_TEST_ADDRESS") {
        Ok(address) => {
            let endpoint: SocketAddr =
                address.trim_start_matches("ray://").parse()?;
            if !endpoint.ip().is_loopback() {
                return Err(
                    "the external Ray fixture must use a loopback endpoint"
                        .into(),
                );
            }
            command.arg("--run-distributed-ray").arg(address);
        },
        Err(std::env::VarError::NotPresent) => {
            command
                .arg("--run-managed-ray")
                .env("RAY_AUTH_TOKEN", Uuid::new_v4().to_string());
        },
        Err(error) => return Err(error.into()),
    }

    let mut limits = ray_fixture_limits(NonZeroUsize::try_from(2)?)?;
    limits.queue_capacity = NonZeroU16::try_from(2)?;
    let journal = TestJournal::default();
    let mut driver = RayOrchestrator::spawn_recoverable(
        command,
        limits,
        Box::new(journal.clone()),
    )
    .await?;
    let resources =
        Requirements::try_from(ResourceVector::new(100, 1024, 0, 0))?;
    let start = markers.started();
    let release = markers.release();
    let payload = |own: &Path, peer: &Path| {
        Map::from_iter([
            (
                "barrier_own".to_owned(),
                Value::from(own.to_string_lossy().into_owned()),
            ),
            (
                "barrier_peer".to_owned(),
                Value::from(peer.to_string_lossy().into_owned()),
            ),
            ("check_affinity".to_owned(), Value::Bool(true)),
        ])
    };
    let (a, b) = tokio::join!(
        driver.execute(
            affinity("tenant-a")?,
            resources,
            RuntimeName::try_from("predict")?,
            payload(&start, &release),
        ),
        driver.execute(
            affinity("tenant-b")?,
            resources,
            RuntimeName::try_from("predict")?,
            payload(&release, &start),
        )
    );
    let (a, b) = (a?, b?);
    assert_eq!(a.get("overlap_observed"), Some(&Value::Bool(true)));
    assert_eq!(b.get("overlap_observed"), Some(&Value::Bool(true)));
    assert_ne!(a.get("instance_id"), b.get("instance_id"));
    let stopped = driver.shutdown().await?;
    assert_eq!(stopped.driver_exit(), DriverExit::Graceful);
    assert!(stopped.unconfirmed_workers().is_empty());
    assert!(journal.claims()?.is_empty());
    Ok(())
}
