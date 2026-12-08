//! Local pool tests for admission, affinity and resource retention.

use std::collections::{BTreeMap, HashMap};
use std::error::Error;
use std::ffi::OsString;
use std::fs;
use std::future::{Future, poll_fn};
use std::num::{NonZeroU16, NonZeroUsize};
use std::path::PathBuf;
use std::task::Poll;
use std::time::Duration;

use serde_json::{Map, Value};
use tokio::time::{sleep, timeout};
use uuid::Uuid;

use super::{ExecutionError, LocalOrchestrator, LocalPolicy, LocalProfile};
use crate::model::{BindingId, ModelId, ProfileId, TenantId};
use crate::supervisor::{Affinity, LifecycleError, Supervisor};
use crate::wire::{Requirements, ResourceVector, RuntimeName};

// Reply to each line before the controller sends the next request or closes
// stdin.
const FIXTURE: &str = r#"
    case "$(export -p)" in
        *' PATH='*) ambient_path=inherited ;;
        *) ambient_path=absent ;;
    esac

    wait_gate() {
        printf '%s\n' active > "$VISION_MARKER"
        while [ ! -s "$VISION_GATE" ]; do :; done
    }

    while IFS= read -r frame; do
        id=${frame#*'"id":'}
        id=${id%%,*}
        worker=${frame#*'"worker":"'}
        worker=${worker%%'"'*}
        case "$id" in ''|*[!0-9]*) exit 2 ;; esac
        case "$worker" in ''|*[!0-9a-f-]*) exit 2 ;; esac

        case "$frame" in
            *'"type":"execute"'*)
                case "$frame" in
                    *'"slow":true'*) wait_gate ;;
                esac
                case "$frame" in
                    *'"entrypoint":"malformed"'*) id=$((id + 1)) ;;
                esac
                printf '{"version":1,"id":%s,"outcome":{"type":"result","output":{"id":%s,"worker":"%s","explicit":"%s","ambient_path":"%s"}}}\n' \
                    "$id" "$id" "$worker" "$VISION_FIXTURE" "$ambient_path"
                ;;
            *'"type":"destroy"'*)
                if [ "${VISION_BLOCK_DESTROY-}" = yes ]; then wait_gate; fi
                printf '{"version":1,"id":%s,"outcome":{"type":"ack"}}\n' "$id"
                ;;
            *)
                printf '{"version":1,"id":%s,"outcome":{"type":"ack"}}\n' "$id"
                ;;
        esac
    done
"#;

fn affinity() -> Result<Affinity, Box<dyn Error>> {
    Ok(Affinity::new(
        TenantId::try_from("tenant")?,
        BindingId::try_from("binding")?,
        ProfileId::try_from("profile")?,
        ModelId::try_from("model")?,
    ))
}

fn start(idle_timeout: Duration) -> Result<LocalOrchestrator, Box<dyn Error>> {
    start_with(idle_timeout, 1, None, "/bin/sh")
}

fn start_with(
    idle_timeout: Duration,
    workers: u32,
    gate: Option<&Gate>,
    executable: &str,
) -> Result<LocalOrchestrator, Box<dyn Error>> {
    let resources =
        ResourceVector::new(1_000 * workers, u64::from(workers) * 1_024, 0, 0);
    let worker_limit = NonZeroUsize::try_from(usize::try_from(workers)?)?;
    let supervisor = Supervisor::new(resources, resources, worker_limit);
    let mut environment = BTreeMap::from([(
        OsString::from("VISION_FIXTURE"),
        OsString::from("configured"),
    )]);
    if let Some(gate) = gate {
        environment.insert(
            OsString::from("VISION_MARKER"),
            gate.marker().into_os_string(),
        );
        environment.insert(
            OsString::from("VISION_GATE"),
            gate.release_path().into_os_string(),
        );
        if gate.block_destroy {
            environment.insert("VISION_BLOCK_DESTROY".into(), "yes".into());
        }
    }

    let profile = LocalProfile::new(
        PathBuf::from(executable),
        vec![OsString::from("-c"), OsString::from(FIXTURE)],
        environment,
    )?;
    let profiles =
        HashMap::from([(RuntimeName::try_from("profile")?, profile)]);
    let policy = LocalPolicy {
        queue_capacity: NonZeroU16::MIN,
        max_frame_bytes: NonZeroUsize::new(512).unwrap_or(NonZeroUsize::MIN),
        idle_timeout,
        lifecycle_timeout: Duration::from_secs(3),
        execution_timeout: Duration::from_secs(3),
    };

    Ok(LocalOrchestrator::start(supervisor, profiles, policy)?)
}

struct Gate {
    directory: PathBuf,
    block_destroy: bool,
}

impl Gate {
    fn new() -> std::io::Result<Self> {
        let directory = std::env::temp_dir()
            .join(format!("vision-pool-{}", Uuid::new_v4()));
        fs::create_dir(&directory)?;

        Ok(Self {
            directory,
            block_destroy: false,
        })
    }

    fn marker(&self) -> PathBuf {
        self.directory.join("active")
    }

    fn release_path(&self) -> PathBuf {
        self.directory.join("release")
    }

    fn release(&self) -> std::io::Result<()> {
        fs::write(self.release_path(), b"continue\n")
    }

    async fn wait_until_active(&self) {
        let marker = self.marker();
        while !marker.is_file() {
            sleep(Duration::from_millis(5)).await;
        }
    }
}

impl Drop for Gate {
    fn drop(&mut self) {
        if let Err(error) = fs::remove_dir_all(&self.directory) {
            eprintln!("failed to remove worker test directory: {error}");
        }
    }
}

#[tokio::test]
async fn provisions_loads_reuses_and_retires_one_generation()
-> Result<(), Box<dyn Error>> {
    let mut pool = start(Duration::from_secs(5))?;
    let requirements =
        Requirements::try_from(ResourceVector::new(1_000, 1_024, 0, 0))?;
    let entrypoint = RuntimeName::try_from("run")?;
    let first = pool
        .execute(affinity()?, requirements, entrypoint.clone(), Map::new())
        .await?;
    let second = pool
        .execute(affinity()?, requirements, entrypoint, Map::new())
        .await?;

    assert_eq!(first.get("id"), Some(&3.into()));
    assert_eq!(second.get("id"), Some(&4.into()));
    assert_eq!(first.get("worker"), second.get("worker"));
    assert_eq!(first.get("explicit"), Some(&"configured".into()));
    assert_eq!(first.get("ambient_path"), Some(&"absent".into()));
    pool.shutdown().await?;

    Ok(())
}

#[tokio::test]
async fn idle_generation_expires_and_replacement_has_a_new_identity()
-> Result<(), Box<dyn Error>> {
    let mut pool = start(Duration::from_millis(30))?;
    let requirements =
        Requirements::try_from(ResourceVector::new(1_000, 1_024, 0, 0))?;
    let entrypoint = RuntimeName::try_from("run")?;
    let first = pool
        .execute(affinity()?, requirements, entrypoint.clone(), Map::new())
        .await?;

    let second = tokio::time::timeout(Duration::from_secs(3), async {
        tokio::time::sleep(Duration::from_millis(60)).await;
        loop {
            match pool
                .execute(
                    affinity()?,
                    requirements,
                    entrypoint.clone(),
                    Map::new(),
                )
                .await
            {
                Err(ExecutionError::Admission(
                    LifecycleError::WorkerLimit,
                )) => {
                    tokio::time::sleep(Duration::from_millis(10)).await;
                },
                Ok(output) => break Ok::<_, Box<dyn Error>>(output),
                Err(error) => break Err(error.into()),
            }
        }
    })
    .await??;

    assert_eq!(second.get("id"), Some(&3.into()));
    assert_ne!(first.get("worker"), second.get("worker"));
    pool.shutdown().await?;

    Ok(())
}

#[tokio::test]
async fn cancelled_caller_holds_capacity_until_native_execution_settles()
-> Result<(), Box<dyn Error>> {
    let gate = Gate::new()?;
    let mut pool =
        start_with(Duration::from_secs(5), 1, Some(&gate), "/bin/sh")?;
    let requirements =
        Requirements::try_from(ResourceVector::new(1_000, 1_024, 0, 0))?;
    let entrypoint = RuntimeName::try_from("run")?;
    let slow = Map::from_iter([("slow".to_owned(), Value::Bool(true))]);

    {
        let first =
            pool.execute(affinity()?, requirements, entrypoint.clone(), slow);
        tokio::pin!(first);
        tokio::select! {
            biased;
            result = &mut first => return Err(format!("blocked worker unexpectedly replied: {result:?}").into()),
            active = timeout(Duration::from_secs(3), gate.wait_until_active()) => active?,
        }
    }

    let denied = pool
        .execute(affinity()?, requirements, entrypoint.clone(), Map::new())
        .await;
    assert!(matches!(
        denied,
        Err(ExecutionError::Admission(LifecycleError::WorkerLimit))
    ));
    gate.release()?;
    let completed = timeout(Duration::from_secs(3), async {
        loop {
            match pool
                .execute(
                    affinity()?,
                    requirements,
                    entrypoint.clone(),
                    Map::new(),
                )
                .await
            {
                Err(ExecutionError::Admission(
                    LifecycleError::WorkerLimit,
                )) => {
                    sleep(Duration::from_millis(5)).await;
                },
                result => break Ok::<_, Box<dyn Error>>(result?),
            }
        }
    })
    .await??;
    assert_eq!(completed.get("id"), Some(&4.into()));
    pool.shutdown().await?;

    Ok(())
}

#[tokio::test]
async fn independent_workers_execute_in_parallel_within_capacity()
-> Result<(), Box<dyn Error>> {
    let gate = Gate::new()?;
    let mut pool =
        start_with(Duration::from_secs(5), 2, Some(&gate), "/bin/sh")?;
    let requirements =
        Requirements::try_from(ResourceVector::new(1_000, 1_024, 0, 0))?;
    let entrypoint = RuntimeName::try_from("run")?;
    let slow = Map::from_iter([("slow".to_owned(), Value::Bool(true))]);

    {
        let first =
            pool.execute(affinity()?, requirements, entrypoint.clone(), slow);
        tokio::pin!(first);
        tokio::select! {
            biased;
            result = &mut first => return Err(format!("blocked worker unexpectedly replied: {result:?}").into()),
            active = timeout(Duration::from_secs(3), gate.wait_until_active()) => active?,
        }

        let second = timeout(
            Duration::from_secs(1),
            pool.execute(affinity()?, requirements, entrypoint, Map::new()),
        )
        .await??;
        gate.release()?;
        let first = first.await?;
        assert_ne!(first.get("worker"), second.get("worker"));
    }
    pool.shutdown().await?;

    Ok(())
}

#[tokio::test]
async fn rejects_queue_saturation_before_reserving_a_worker()
-> Result<(), Box<dyn Error>> {
    let mut pool = start(Duration::from_secs(5))?;
    let requirements =
        Requirements::try_from(ResourceVector::new(1_000, 1_024, 0, 0))?;
    let entrypoint = RuntimeName::try_from("run")?;

    {
        let first = pool.execute(
            affinity()?,
            requirements,
            entrypoint.clone(),
            Map::new(),
        );
        tokio::pin!(first);
        let sent = poll_fn(|cx| Poll::Ready(first.as_mut().poll(cx))).await;
        assert!(sent.is_pending());
        assert!(matches!(
            pool.execute(affinity()?, requirements, entrypoint, Map::new())
                .await,
            Err(ExecutionError::Saturated)
        ));
        first.await?;
    }
    pool.shutdown().await?;

    Ok(())
}

#[tokio::test]
async fn correlation_failure_reaps_worker_before_replacement()
-> Result<(), Box<dyn Error>> {
    let mut pool = start(Duration::from_secs(5))?;
    let requirements =
        Requirements::try_from(ResourceVector::new(1_000, 1_024, 0, 0))?;

    let error = pool
        .execute(
            affinity()?,
            requirements,
            RuntimeName::try_from("malformed")?,
            Map::new(),
        )
        .await;
    assert!(matches!(
        error,
        Err(ExecutionError::Worker(super::SessionError::Protocol(
            crate::wire::WireError::Uncorrelated
        )))
    ));

    let replacement = pool
        .execute(
            affinity()?,
            requirements,
            RuntimeName::try_from("run")?,
            Map::new(),
        )
        .await?;
    assert_eq!(replacement.get("id"), Some(&3.into()));
    pool.shutdown().await?;

    Ok(())
}

#[tokio::test]
async fn unconfirmed_launch_failure_retains_the_reservation()
-> Result<(), Box<dyn Error>> {
    let mut pool = start_with(
        Duration::from_secs(5),
        1,
        None,
        "/no-vision-worker-fixture",
    )?;
    let requirements =
        Requirements::try_from(ResourceVector::new(1_000, 1_024, 0, 0))?;
    let entrypoint = RuntimeName::try_from("run")?;

    let launch = pool
        .execute(affinity()?, requirements, entrypoint.clone(), Map::new())
        .await;
    assert!(matches!(launch, Err(ExecutionError::UnconfirmedStop(_))));
    let second = pool
        .execute(affinity()?, requirements, entrypoint, Map::new())
        .await;
    assert!(matches!(
        second,
        Err(ExecutionError::Admission(LifecycleError::WorkerLimit))
    ));
    assert!(matches!(
        pool.shutdown().await,
        Err(ExecutionError::QuarantinedWorkers)
    ));

    Ok(())
}

#[tokio::test]
async fn shutdown_drains_an_active_execution_after_the_caller_leaves()
-> Result<(), Box<dyn Error>> {
    let gate = Gate::new()?;
    let mut pool =
        start_with(Duration::from_secs(5), 1, Some(&gate), "/bin/sh")?;
    let requirements =
        Requirements::try_from(ResourceVector::new(1_000, 1_024, 0, 0))?;
    let entrypoint = RuntimeName::try_from("run")?;
    let slow = Map::from_iter([("slow".to_owned(), Value::Bool(true))]);

    {
        let run = pool.execute(affinity()?, requirements, entrypoint, slow);
        tokio::pin!(run);
        tokio::select! {
            biased;
            result = &mut run => return Err(format!("blocked worker unexpectedly replied: {result:?}").into()),
            active = timeout(Duration::from_secs(3), gate.wait_until_active()) => active?,
        }
    }

    assert!(
        timeout(Duration::from_millis(30), pool.shutdown())
            .await
            .is_err()
    );
    gate.release()?;
    timeout(Duration::from_secs(3), pool.shutdown()).await??;
    pool.shutdown().await?;

    Ok(())
}

#[tokio::test]
async fn cold_tenant_replaces_an_incompatible_idle_worker_before_ttl()
-> Result<(), Box<dyn Error>> {
    let mut gate = Gate::new()?;
    gate.block_destroy = true;
    let mut pool =
        start_with(Duration::from_secs(60), 1, Some(&gate), "/bin/sh")?;
    let requirements =
        Requirements::try_from(ResourceVector::new(1_000, 1_024, 0, 0))?;
    let entrypoint = RuntimeName::try_from("run")?;
    let first = pool
        .execute(affinity()?, requirements, entrypoint.clone(), Map::new())
        .await?;

    let other_tenant = Affinity::new(
        TenantId::try_from("other-tenant")?,
        BindingId::try_from("binding")?,
        ProfileId::try_from("profile")?,
        ModelId::try_from("model")?,
    );
    let second = {
        let replacement = pool.execute(
            other_tenant,
            requirements,
            entrypoint.clone(),
            Map::new(),
        );
        tokio::pin!(replacement);
        tokio::select! {
            biased;
            result = &mut replacement => return Err(format!("replacement completed before retirement: {result:?}").into()),
            active = timeout(Duration::from_secs(2), gate.wait_until_active()) => active?,
        }

        assert!(matches!(
            pool.execute(affinity()?, requirements, entrypoint, Map::new())
                .await,
            Err(ExecutionError::Admission(LifecycleError::WorkerLimit))
        ));
        gate.release()?;
        timeout(Duration::from_secs(2), replacement).await??
    };

    assert_eq!(second.get("id"), Some(&3.into()));
    assert_ne!(first.get("worker"), second.get("worker"));
    pool.shutdown().await?;

    Ok(())
}
