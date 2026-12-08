//! Supervisor tests for generation ownership, tenant budgets and retirement.

use std::error::Error;
use std::num::NonZeroUsize;

use vision_orchestration::model::{BindingId, ModelId, ProfileId, TenantId};
use vision_orchestration::supervisor::{
    Affinity, LifecycleError, Supervisor, WorkerState,
};
use vision_orchestration::wire::{Requirements, ResourceVector};

fn affinity(
    tenant: &str,
    publication: &str,
) -> Result<Affinity, Box<dyn Error>> {
    Ok(Affinity::new(
        TenantId::try_from(tenant)?,
        BindingId::try_from(publication)?,
        ProfileId::try_from("inference")?,
        ModelId::try_from("encoder-v1")?,
    ))
}

fn supervisor() -> Result<Supervisor, Box<dyn Error>> {
    Ok(Supervisor::new(
        ResourceVector::new(2000, 2048, 0, 0),
        ResourceVector::new(1000, 1024, 0, 0),
        NonZeroUsize::try_from(2)?,
    ))
}

#[test]
fn logical_cancellation_preserves_admission_until_execution_ends()
-> Result<(), Box<dyn Error>> {
    let mut supervisor = supervisor()?;
    let affinity = affinity("tenant-a", "pipeline/revision-a")?;
    let requirements =
        Requirements::try_from(ResourceVector::new(1000, 1024, 0, 0))?;
    let worker = supervisor.reserve(affinity.clone(), requirements)?;
    supervisor.mark_ready(worker)?;

    let ticket = supervisor.begin(worker)?;
    supervisor.cancel(ticket)?;
    assert_eq!(supervisor.state(worker), Some(WorkerState::Executing));
    assert_eq!(supervisor.warm_worker(&affinity, requirements), None);
    assert_eq!(
        supervisor.reserve(affinity.clone(), requirements),
        Err(LifecycleError::TenantBudget)
    );

    assert!(!supervisor.finish(ticket)?);
    assert_eq!(
        supervisor.warm_worker(&affinity, requirements),
        Some(worker)
    );
    assert_eq!(supervisor.finish(ticket), Err(LifecycleError::StaleTicket));
    Ok(())
}

#[test]
fn draining_requires_confirmed_termination_and_fences_old_tickets()
-> Result<(), Box<dyn Error>> {
    let mut supervisor = supervisor()?;
    let affinity = affinity("tenant-a", "pipeline/revision-a")?;
    let requirements =
        Requirements::try_from(ResourceVector::new(1000, 1024, 0, 0))?;
    let worker = supervisor.reserve(affinity.clone(), requirements)?;
    supervisor.mark_ready(worker)?;

    let ticket = supervisor.begin(worker)?;
    supervisor.retire(worker)?;
    assert_eq!(supervisor.state(worker), Some(WorkerState::Draining));
    assert_eq!(
        supervisor.confirm_terminated(worker),
        Err(LifecycleError::InvalidState)
    );
    assert!(supervisor.finish(ticket)?);
    assert_eq!(supervisor.state(worker), Some(WorkerState::Stopping));
    assert_eq!(
        supervisor.reserve(affinity.clone(), requirements),
        Err(LifecycleError::TenantBudget)
    );

    supervisor.confirm_terminated(worker)?;
    let replacement = supervisor.reserve(affinity, requirements)?;
    assert_ne!(replacement, worker);
    assert_eq!(
        supervisor.finish(ticket),
        Err(LifecycleError::UnknownWorker)
    );
    Ok(())
}

#[test]
fn warm_workers_are_scoped_and_global_capacity_is_bounded()
-> Result<(), Box<dyn Error>> {
    let mut supervisor = supervisor()?;
    let first = affinity("tenant-a", "pipeline/revision-a")?;
    let other_revision = affinity("tenant-a", "pipeline/revision-b")?;
    let second = affinity("tenant-b", "pipeline/revision-a")?;
    let third = affinity("tenant-c", "pipeline/revision-a")?;
    let requirements =
        Requirements::try_from(ResourceVector::new(1000, 1024, 0, 0))?;

    let worker = supervisor.reserve(first.clone(), requirements)?;
    supervisor.mark_ready(worker)?;
    assert_eq!(supervisor.warm_worker(&first, requirements), Some(worker));
    assert_eq!(supervisor.warm_worker(&other_revision, requirements), None);
    assert_eq!(supervisor.warm_worker(&second, requirements), None);

    let second_worker = supervisor.reserve(second, requirements)?;
    assert_eq!(
        supervisor.reserve(third, requirements),
        Err(LifecycleError::WorkerLimit)
    );

    supervisor.retire(second_worker)?;
    assert_eq!(supervisor.state(second_worker), Some(WorkerState::Stopping));
    supervisor.confirm_terminated(second_worker)?;
    assert_eq!(supervisor.state(second_worker), None);
    Ok(())
}

#[test]
fn restores_overcommitted_generations_without_making_them_warm()
-> Result<(), Box<dyn Error>> {
    let resources =
        Requirements::try_from(ResourceVector::new(1_000, 1_024, 0, 0))?;
    let affinity = affinity("tenant-a", "pipeline/revision-a")?;
    let mut previous = supervisor()?;
    let worker = previous.reserve(affinity.clone(), resources)?;
    let limit = NonZeroUsize::try_from(1)?;
    let mut restarted = Supervisor::new(
        ResourceVector::default(),
        ResourceVector::default(),
        limit,
    );

    restarted.restore_quarantined(worker, affinity.clone(), resources)?;
    assert_eq!(restarted.state(worker), Some(WorkerState::Quarantined));
    assert_eq!(restarted.warm_worker(&affinity, resources), None);
    assert_eq!(
        restarted.reserve(affinity.clone(), resources),
        Err(LifecycleError::WorkerLimit)
    );
    assert_eq!(
        restarted.restore_quarantined(worker, affinity.clone(), resources),
        Err(LifecycleError::GenerationCollision)
    );

    restarted.confirm_terminated(worker)?;
    assert_eq!(
        restarted.reserve(affinity, resources),
        Err(LifecycleError::TenantBudget)
    );
    Ok(())
}
