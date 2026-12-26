//! An external effect retains its calculation boundary until completion.

#[path = "../src/application/usecases/gol/effect_scope.rs"]
mod effect_scope;

use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

use effect_scope::Permits;
use tokio::sync::Mutex;

type TestResult = Result<(), Box<dyn std::error::Error>>;

#[tokio::test]
async fn a_live_effect_excludes_other_calculation_inputs() -> TestResult {
    let permits = Permits::new(2, Duration::from_secs(2))?;
    let gate = Arc::new(Mutex::new(()));
    let invalid = Arc::new(AtomicBool::new(false));
    let guard = Arc::clone(&gate).lock_owned().await;
    let token = permits.begin(
        "tenant_a",
        "calculation_a",
        Arc::clone(&invalid),
        guard,
        Instant::now(),
        None,
    )?;
    assert!(gate.try_lock().is_err());
    assert!(
        permits
            .complete(
                &token,
                "tenant_b",
                "calculation_a",
                true,
                Instant::now()
            )?
            .is_none()
    );
    assert!(gate.try_lock().is_err());
    assert!(
        permits
            .complete(
                &token,
                "tenant_a",
                "calculation_b",
                true,
                Instant::now(),
            )?
            .is_none()
    );
    assert!(gate.try_lock().is_err());
    assert!(
        permits
            .complete(
                &token,
                "tenant_a",
                "calculation_a",
                true,
                Instant::now()
            )?
            .is_some()
    );
    assert!(gate.try_lock().is_ok());
    assert!(!invalid.load(Ordering::Acquire));
    assert!(
        permits
            .complete(
                &token,
                "tenant_a",
                "calculation_a",
                true,
                Instant::now()
            )?
            .is_none()
    );
    Ok(())
}

#[tokio::test]
async fn failure_or_unknown_outcome_invalidates_before_unlock() -> TestResult {
    let now = Instant::now();
    for (success, elapsed) in
        [(false, Duration::ZERO), (true, Duration::from_secs(2))]
    {
        let permits = Permits::new(2, Duration::from_secs(1))?;
        let gate = Arc::new(Mutex::new(()));
        let invalid = Arc::new(AtomicBool::new(false));
        let token = permits.begin(
            "tenant_a",
            "calculation_a",
            Arc::clone(&invalid),
            Arc::clone(&gate).lock_owned().await,
            now,
            None,
        )?;
        let accepted = permits.complete(
            &token,
            "tenant_a",
            "calculation_a",
            success,
            now + elapsed,
        )?;
        assert_eq!(accepted.is_some(), elapsed.is_zero());
        assert!(invalid.load(Ordering::Acquire));
        assert!(gate.try_lock().is_ok());
    }
    Ok(())
}

#[tokio::test]
async fn abandoned_effects_cannot_resume_a_lower_labeled_calculation()
-> TestResult {
    let now = Instant::now();
    let permits = Permits::new(1, Duration::from_secs(1))?;
    let gate = Arc::new(Mutex::new(()));
    let invalid = Arc::new(AtomicBool::new(false));
    let token = permits.begin(
        "tenant_a",
        "calculation_a",
        Arc::clone(&invalid),
        Arc::clone(&gate).lock_owned().await,
        now,
        None,
    )?;
    permits.reap(now + Duration::from_secs(1))?;
    assert!(invalid.load(Ordering::Acquire));
    assert!(gate.try_lock().is_ok());
    assert!(
        permits
            .complete(
                &token,
                "tenant_a",
                "calculation_a",
                true,
                now + Duration::from_secs(1)
            )?
            .is_none()
    );
    assert!(
        permits
            .begin(
                "tenant_a",
                "calculation_a",
                Arc::clone(&invalid),
                Arc::clone(&gate).lock_owned().await,
                now + Duration::from_secs(1),
                None,
            )
            .is_err()
    );
    Ok(())
}

#[tokio::test]
async fn durable_native_holds_are_distinct_and_never_cache_a_receipt()
-> TestResult {
    let permits = Permits::new(2, Duration::from_secs(2))?;
    let native_gate = Arc::new(Mutex::new(()));
    let native_invalid = Arc::new(AtomicBool::new(false));
    let original = uuid::Uuid::new_v4();
    let native = permits.begin_reserved_native(
        "tenant_a",
        "native",
        Arc::clone(&native_invalid),
        Arc::clone(&native_gate).try_lock_owned()?,
        original,
    )?;
    let ordinary_gate = Arc::new(Mutex::new(()));
    let ordinary = permits.begin(
        "tenant_a",
        "ordinary",
        Arc::new(AtomicBool::new(false)),
        Arc::clone(&ordinary_gate).try_lock_owned()?,
        Instant::now(),
        None,
    )?;
    assert_eq!(native, original.simple().to_string());
    assert!(!permits.is_ordinary(&native)?);
    assert!(permits.is_ordinary(&ordinary)?);
    assert!(native_gate.try_lock().is_err());
    assert!(
        permits
            .complete(&native, "tenant_a", "ordinary", true, Instant::now())?
            .is_none()
    );
    assert!(native_gate.try_lock().is_err());
    let outcome = permits
        .complete(&native, "tenant_a", "native", true, Instant::now())?
        .ok_or("exact durable settlement must release the local hold")?;
    assert!(outcome.native_authorization.is_none());
    assert!(native_gate.try_lock().is_ok());
    assert!(!native_invalid.load(Ordering::Acquire));
    assert!(
        permits
            .complete(&native, "tenant_a", "native", true, Instant::now())?
            .is_none()
    );
    assert!(permits.is_ordinary(&ordinary)?);
    assert!(ordinary_gate.try_lock().is_err());
    Ok(())
}

#[test]
fn release_needs_a_full_permit_window_after_evidence_persistence() -> TestResult
{
    let length = Duration::from_secs(30);
    let permits = Permits::new(1, length)?;
    let start = Instant::now();
    let deadline = start.checked_add(length).ok_or("deadline")?;
    assert_eq!(permits.worker_start(start, deadline)?, start);
    assert!(
        permits
            .worker_start(start + Duration::from_nanos(1), deadline)
            .is_err()
    );
    assert!(permits.worker_start(deadline, deadline).is_err());
    Ok(())
}
