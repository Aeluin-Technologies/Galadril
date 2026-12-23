//! Compares Local and Ray Managed round trips for one warm CPU fixture worker.

use std::collections::{BTreeMap, HashMap};
use std::error::Error;
use std::ffi::OsString;
use std::num::{NonZeroU16, NonZeroUsize};
use std::path::PathBuf;
use std::time::{Duration, Instant};

use serde_json::{Map, Value, json};
use tokio::process::Command;
use uuid::Uuid;
use vision_orchestration::model::{BindingId, ModelId, ProfileId, TenantId};
use vision_orchestration::pool::{
    LocalOrchestrator, LocalPolicy, LocalProfile,
};
use vision_orchestration::ray::{DriverExit, RayLimits, RayOrchestrator};
use vision_orchestration::supervisor::{Affinity, Supervisor};
use vision_orchestration::wire::{Requirements, ResourceVector, RuntimeName};

const WARMUP: usize = 50;
const ITERATIONS: usize = 1_000;
const LIMIT: Duration = Duration::from_secs(60);
const CAPACITY: ResourceVector = ResourceVector::new(1_000, 1_024, 0, 0);

enum Transport {
    Local(LocalOrchestrator),
    Ray(RayOrchestrator),
}

impl Transport {
    fn start(mode: &str) -> Result<Self, Box<dyn Error>> {
        let python = PathBuf::from(required_env("VISION_BENCHMARK_PYTHON")?);
        let root = PathBuf::from(required_env("VISION_BENCHMARK_ROOT")?);
        let vision = root.join("platform/vision");
        let runner = vision.join("rust/tests/transport_worker.py");
        let python_path = std::env::join_paths([
            vision.join("execution_adapter"),
            vision.join("scientific_worker"),
        ])?;
        let mut environment = BTreeMap::from([
            (OsString::from("PYTHONPATH"), python_path),
            (
                OsString::from("PYTHONDONTWRITEBYTECODE"),
                OsString::from("1"),
            ),
        ]);
        let frame_limit = NonZeroUsize::try_from(1024 * 1024)?;

        match mode {
            "local" => {
                let profile = LocalProfile::new(
                    python,
                    vec![runner.into_os_string(), OsString::from(mode)],
                    environment,
                )?;
                let policy = LocalPolicy {
                    queue_capacity: NonZeroU16::MIN,
                    max_frame_bytes: frame_limit,
                    idle_timeout: LIMIT,
                    lifecycle_timeout: LIMIT,
                    execution_timeout: LIMIT,
                };
                let supervisor =
                    Supervisor::new(CAPACITY, CAPACITY, NonZeroUsize::MIN);
                let profiles = HashMap::from([(
                    RuntimeName::try_from("fixture")?,
                    profile,
                )]);
                Ok(Self::Local(LocalOrchestrator::start(
                    supervisor, profiles, policy,
                )?))
            },
            "ray" => {
                environment.extend([
                    (OsString::from("PATH"), OsString::from("/usr/bin:/bin")),
                    (OsString::from("RAY_AUTH_MODE"), OsString::from("token")),
                    (
                        OsString::from("RAY_AUTH_TOKEN"),
                        OsString::from(Uuid::new_v4().to_string()),
                    ),
                    (
                        OsString::from("RAY_USAGE_STATS_ENABLED"),
                        OsString::from("0"),
                    ),
                    (
                        OsString::from("RAY_ENABLE_UV_RUN_RUNTIME_ENV"),
                        OsString::from("0"),
                    ),
                ]);
                let mut driver = Command::new(python);
                driver
                    .args([runner.into_os_string(), OsString::from(mode)])
                    .env_clear()
                    .envs(environment);
                let limits = RayLimits {
                    capacity: CAPACITY,
                    tenant_capacity: CAPACITY,
                    worker_limit: NonZeroUsize::MIN,
                    queue_capacity: NonZeroU16::MIN,
                    max_frame_bytes: frame_limit,
                    idle_timeout: LIMIT,
                    operation_timeout: LIMIT,
                    execution_timeout: LIMIT,
                };
                Ok(Self::Ray(RayOrchestrator::spawn(driver, limits)?))
            },
            _ => Err("VISION_BENCHMARK_TRANSPORT must be local or ray".into()),
        }
    }

    async fn execute(
        &mut self,
        affinity: Affinity,
        entrypoint: RuntimeName,
        requirements: Requirements,
    ) -> Result<Map<String, Value>, Box<dyn Error>> {
        let input = Map::from_iter([("batch".to_owned(), Value::from(1))]);
        match self {
            Self::Local(pool) => Ok(pool
                .execute(affinity, requirements, entrypoint, input)
                .await?),
            Self::Ray(driver) => Ok(driver
                .execute(affinity, requirements, entrypoint, input)
                .await?),
        }
    }

    async fn shutdown(&mut self) -> Result<(), Box<dyn Error>> {
        match self {
            Self::Local(pool) => pool.shutdown().await?,
            Self::Ray(driver) => {
                let report = driver.shutdown().await?;
                if !report.unconfirmed_workers().is_empty() ||
                    report.driver_exit() != DriverExit::Graceful
                {
                    return Err(
                        "Ray benchmark did not confirm worker and driver exit"
                            .into(),
                    );
                }
            },
        }
        Ok(())
    }
}

fn required_env(name: &str) -> Result<OsString, Box<dyn Error>> {
    std::env::var_os(name).ok_or_else(|| format!("Set {name}").into())
}

fn verify_receipt(
    actual: &Map<String, Value>,
    expected: &Map<String, Value>,
) -> Result<(), Box<dyn Error>> {
    if actual != expected {
        return Err("Transport fixture receipt changed".into());
    }
    Ok(())
}

async fn measure(
    pool: &mut Transport,
    started: Instant,
) -> Result<Value, Box<dyn Error>> {
    let affinity = Affinity::new(
        TenantId::try_from("benchmark")?,
        BindingId::try_from("retail")?,
        ProfileId::try_from("fixture")?,
        ModelId::try_from("model-1")?,
    );
    let requirements = Requirements::try_from(CAPACITY)?;
    let entrypoint = RuntimeName::try_from("predict")?;
    let expected = Map::from_iter([
        ("batch".to_owned(), Value::from(1)),
        ("entrypoint".to_owned(), Value::from("predict")),
        ("model".to_owned(), Value::from("model-1")),
    ]);

    let first = pool
        .execute(affinity.clone(), entrypoint.clone(), requirements)
        .await?;
    let cold_ns = u64::try_from(started.elapsed().as_nanos())?;
    verify_receipt(&first, &expected)?;
    for _ in 0..WARMUP {
        let reply = pool
            .execute(affinity.clone(), entrypoint.clone(), requirements)
            .await?;
        verify_receipt(&reply, &expected)?;
    }

    let mut samples = Vec::with_capacity(ITERATIONS);
    let wall_started = Instant::now();
    for _ in 0..ITERATIONS {
        let sample_started = Instant::now();
        let reply = pool
            .execute(affinity.clone(), entrypoint.clone(), requirements)
            .await?;
        samples.push(sample_started.elapsed());
        verify_receipt(&reply, &expected)?;
    }
    let wall = wall_started.elapsed();

    samples.sort_unstable();
    let percentile = |percent: usize| -> Result<u64, Box<dyn Error>> {
        let rank = (samples.len() * percent).div_ceil(100);
        let sample = samples
            .get(rank.saturating_sub(1))
            .ok_or("missing sample")?;
        Ok(u64::try_from(sample.as_nanos())?)
    };
    Ok(json!({
        "cold_ns": cold_ns,
        "samples": samples.len(),
        "operations_per_second": f64::from(u32::try_from(samples.len())?) / wall.as_secs_f64(),
        "p50_ns": percentile(50)?,
        "p95_ns": percentile(95)?,
        "p99_ns": percentile(99)?,
    }))
}

#[tokio::test]
#[ignore = "manual CPU benchmark with the Python fixture and optional local Ray cluster"]
async fn measure_vision_transport() -> Result<(), Box<dyn Error>> {
    let mode = std::env::var("VISION_BENCHMARK_TRANSPORT")?;
    let started = Instant::now();
    let mut pool = Transport::start(&mode)?;
    let measured = measure(&mut pool, started).await;
    let shutdown_started = Instant::now();
    let terminated = pool.shutdown().await;
    let shutdown_ns = u64::try_from(shutdown_started.elapsed().as_nanos())?;
    let report = measured?;
    terminated?;

    println!(
        "{}",
        json!({"transport": mode, "timings": report, "shutdown_ns": shutdown_ns})
    );
    Ok(())
}
