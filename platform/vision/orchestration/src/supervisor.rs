//! Single-owner admission, affinity and worker lifecycle state.

use std::collections::HashMap;
use std::collections::hash_map::Entry;
use std::num::NonZeroUsize;

use thiserror::Error;

use crate::wire::{Requirements, ResourceVector, RuntimeName, WorkerId};

/// A model can be reused only inside the same tenant and immutable binding.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Affinity {
    tenant: RuntimeName,
    binding: RuntimeName,
    profile: RuntimeName,
    model: RuntimeName,
}

impl Affinity {
    /// Creates an affinity from trusted application and runtime catalogue
    /// identities.
    #[must_use]
    pub const fn new(
        tenant: RuntimeName,
        binding: RuntimeName,
        profile: RuntimeName,
        model: RuntimeName,
    ) -> Self {
        Self {
            tenant,
            binding,
            profile,
            model,
        }
    }

    /// Returns the tenant that owns each reservation with this affinity.
    #[must_use]
    pub const fn tenant(&self) -> &RuntimeName {
        &self.tenant
    }

    /// Returns the immutable application binding.
    #[must_use]
    pub const fn binding(&self) -> &RuntimeName {
        &self.binding
    }

    /// Returns the configured worker profile.
    #[must_use]
    pub const fn profile(&self) -> &RuntimeName {
        &self.profile
    }

    /// Returns the configured model.
    #[must_use]
    pub const fn model(&self) -> &RuntimeName {
        &self.model
    }
}

/// A worker's lifecycle as observed by its orchestration owner.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum WorkerState {
    /// The generation is reserved, but its model has yet to become ready.
    Starting,
    /// The generation is ready to accept one execution.
    Idle,
    /// An execution holds admission until it settles.
    Executing,
    /// An admitted execution is finishing before shutdown.
    Draining,
    /// Shutdown has been requested and capacity is still reserved.
    Stopping,
    /// The controller cannot confirm whether the worker still uses its
    /// resources.
    Quarantined,
}

/// The sole authority to apply one completion to a worker generation.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct ExecutionTicket {
    worker: WorkerId,
    sequence: u64,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
enum State {
    Starting,
    Idle,
    Executing { cancelled: bool },
    Draining { cancelled: bool },
    Stopping,
    Quarantined,
}

impl From<State> for WorkerState {
    fn from(state: State) -> Self {
        match state {
            State::Starting => Self::Starting,
            State::Idle => Self::Idle,
            State::Executing { .. } => Self::Executing,
            State::Draining { .. } => Self::Draining,
            State::Stopping => Self::Stopping,
            State::Quarantined => Self::Quarantined,
        }
    }
}

struct Reservation {
    affinity: Affinity,
    requirements: Requirements,
    state: State,
    sequence: u64,
}

/// Owns the logical reservations of workers across one controller.
///
/// Every tracked generation counts against capacity, including a quarantined
/// generation. A caller must establish physical termination before removing
/// its reservation. The owner can move across tasks without shared mutation.
pub struct Supervisor {
    capacity: ResourceVector,
    tenant_capacity: ResourceVector,
    worker_limit: NonZeroUsize,
    reservations: HashMap<WorkerId, Reservation>,
}

impl Supervisor {
    /// Creates an empty supervisor with hard logical reservation limits.
    #[must_use]
    pub fn new(
        capacity: ResourceVector,
        tenant_capacity: ResourceVector,
        worker_limit: NonZeroUsize,
    ) -> Self {
        Self {
            capacity,
            tenant_capacity,
            worker_limit,
            reservations: HashMap::new(),
        }
    }

    /// Finds an idle worker in the same scope with the same model and
    /// requirements.
    #[must_use]
    pub fn warm_worker(
        &self,
        affinity: &Affinity,
        requirements: Requirements,
    ) -> Option<WorkerId> {
        self.reservations.iter().find_map(|(&worker, reservation)| {
            (reservation.state == State::Idle &&
                reservation.requirements == requirements &&
                reservation.affinity == *affinity)
                .then_some(worker)
        })
    }

    /// Reserves capacity before requesting worker creation.
    ///
    /// # Errors
    ///
    /// Fails if global capacity, tenant capacity or the worker count is
    /// exhausted. A generated identity collision also fails without
    /// changing the owner.
    pub fn reserve(
        &mut self,
        affinity: Affinity,
        requirements: Requirements,
    ) -> Result<WorkerId, LifecycleError> {
        if self.reservations.len() >= self.worker_limit.get() {
            return Err(LifecycleError::WorkerLimit);
        }

        self.check_budget(
            &affinity.tenant,
            requirements,
            self.reservations.values(),
        )?;

        let worker = WorkerId::fresh();
        let Entry::Vacant(reservation) = self.reservations.entry(worker)
        else {
            return Err(LifecycleError::GenerationCollision);
        };
        reservation.insert(Reservation {
            affinity,
            requirements,
            state: State::Starting,
            sequence: 0,
        });

        Ok(worker)
    }

    /// Restores an unresolved generation from trusted durable ownership.
    ///
    /// Recovery retains all historical reservations even when the operator
    /// has lowered the current capacity. Restored generations are never
    /// eligible for execution.
    ///
    /// # Errors
    ///
    /// Returns an error if this generation is already tracked.
    pub fn restore_quarantined(
        &mut self,
        worker: WorkerId,
        affinity: Affinity,
        requirements: Requirements,
    ) -> Result<(), LifecycleError> {
        let Entry::Vacant(reservation) = self.reservations.entry(worker)
        else {
            return Err(LifecycleError::GenerationCollision);
        };
        reservation.insert(Reservation {
            affinity,
            requirements,
            state: State::Quarantined,
            sequence: 0,
        });

        Ok(())
    }

    /// Checks whether one confirmed idle retirement would allow admission.
    pub(crate) fn can_replace_idle(
        &self,
        retired: WorkerId,
        affinity: &Affinity,
        requirements: Requirements,
    ) -> bool {
        if self.reservations.len() > self.worker_limit.get() ||
            self.state(retired) != Some(WorkerState::Idle)
        {
            return false;
        }

        let retained =
            self.reservations
                .iter()
                .filter_map(|(&worker, reservation)| {
                    (worker != retired).then_some(reservation)
                });
        self.check_budget(&affinity.tenant, requirements, retained)
            .is_ok()
    }

    fn check_budget<'a>(
        &self,
        tenant: &RuntimeName,
        requirements: Requirements,
        reservations: impl Iterator<Item = &'a Reservation>,
    ) -> Result<(), LifecycleError> {
        let mut available = self.capacity;
        let mut tenant_available = self.tenant_capacity;
        for reservation in reservations {
            available = available
                .after_reserving(reservation.requirements)
                .ok_or(LifecycleError::GlobalBudget)?;
            if reservation.affinity.tenant == *tenant {
                tenant_available = tenant_available
                    .after_reserving(reservation.requirements)
                    .ok_or(LifecycleError::TenantBudget)?;
            }
        }

        tenant_available
            .after_reserving(requirements)
            .ok_or(LifecycleError::TenantBudget)?;
        available
            .after_reserving(requirements)
            .ok_or(LifecycleError::GlobalBudget)?;

        Ok(())
    }

    /// Returns the current logical state of a tracked generation.
    #[must_use]
    pub fn state(&self, worker: WorkerId) -> Option<WorkerState> {
        self.reservations
            .get(&worker)
            .map(|reservation| reservation.state.into())
    }

    /// Makes a generation eligible after successful provisioning and model
    /// load.
    ///
    /// # Errors
    ///
    /// Fails if the generation is unknown or has already left startup.
    pub fn mark_ready(
        &mut self,
        worker: WorkerId,
    ) -> Result<(), LifecycleError> {
        let reservation = self.reservation(worker)?;
        if reservation.state != State::Starting {
            return Err(LifecycleError::InvalidState);
        }

        reservation.state = State::Idle;
        Ok(())
    }

    /// Records a new execution before sending it to the worker.
    ///
    /// # Errors
    ///
    /// Fails if the generation is unknown, busy, retiring or out of ticket
    /// IDs.
    pub fn begin(
        &mut self,
        worker: WorkerId,
    ) -> Result<ExecutionTicket, LifecycleError> {
        let reservation = self.reservation(worker)?;
        if reservation.state != State::Idle {
            return Err(LifecycleError::InvalidState);
        }

        reservation.sequence = reservation
            .sequence
            .checked_add(1)
            .ok_or(LifecycleError::TicketExhausted)?;
        reservation.state = State::Executing { cancelled: false };

        Ok(ExecutionTicket {
            worker,
            sequence: reservation.sequence,
        })
    }

    /// Discards an execution's eventual result while retaining admission.
    ///
    /// # Errors
    ///
    /// Fails if the ticket no longer identifies the generation's active
    /// execution.
    pub fn cancel(
        &mut self,
        ticket: ExecutionTicket,
    ) -> Result<(), LifecycleError> {
        let reservation = self.execution(ticket)?;
        match &mut reservation.state {
            State::Executing { cancelled } | State::Draining { cancelled } => {
                *cancelled = true
            },
            _ => return Err(LifecycleError::StaleTicket),
        }

        Ok(())
    }

    /// Records that the runtime operation has settled and returns result
    /// eligibility.
    ///
    /// # Errors
    ///
    /// Fails if the generation or execution ticket has been fenced.
    pub fn finish(
        &mut self,
        ticket: ExecutionTicket,
    ) -> Result<bool, LifecycleError> {
        let reservation = self.execution(ticket)?;
        let (next, allow_result) = match reservation.state {
            State::Executing { cancelled } => (State::Idle, !cancelled),
            State::Draining { cancelled } => (State::Stopping, !cancelled),
            _ => return Err(LifecycleError::StaleTicket),
        };

        reservation.state = next;
        Ok(allow_result)
    }

    /// Stops admitting work and allows an active execution to finish before
    /// shutdown.
    ///
    /// # Errors
    ///
    /// Fails if the generation is unknown.
    pub fn retire(&mut self, worker: WorkerId) -> Result<(), LifecycleError> {
        let reservation = self.reservation(worker)?;
        reservation.state = match reservation.state {
            State::Starting | State::Idle => State::Stopping,
            State::Executing { cancelled } => State::Draining { cancelled },
            retiring => retiring,
        };

        Ok(())
    }

    /// Retains capacity when the backend can no longer account for the
    /// generation.
    ///
    /// # Errors
    ///
    /// Fails if the generation is unknown.
    pub fn quarantine(
        &mut self,
        worker: WorkerId,
    ) -> Result<(), LifecycleError> {
        self.reservation(worker)?.state = State::Quarantined;
        Ok(())
    }

    /// Releases the reservation after the caller has confirmed physical
    /// cessation.
    ///
    /// # Errors
    ///
    /// Fails if the generation is unknown or has yet to enter shutdown or
    /// quarantine.
    pub fn confirm_terminated(
        &mut self,
        worker: WorkerId,
    ) -> Result<(), LifecycleError> {
        let Entry::Occupied(reservation) = self.reservations.entry(worker)
        else {
            return Err(LifecycleError::UnknownWorker);
        };
        if !matches!(
            reservation.get().state,
            State::Stopping | State::Quarantined
        ) {
            return Err(LifecycleError::InvalidState);
        }

        reservation.remove();
        Ok(())
    }

    fn reservation(
        &mut self,
        worker: WorkerId,
    ) -> Result<&mut Reservation, LifecycleError> {
        self.reservations
            .get_mut(&worker)
            .ok_or(LifecycleError::UnknownWorker)
    }

    fn execution(
        &mut self,
        ticket: ExecutionTicket,
    ) -> Result<&mut Reservation, LifecycleError> {
        let reservation = self.reservation(ticket.worker)?;
        if reservation.sequence != ticket.sequence {
            return Err(LifecycleError::StaleTicket);
        }

        Ok(reservation)
    }
}

/// A failed reservation, state transition or fenced completion.
#[derive(Clone, Copy, Debug, Eq, Error, PartialEq)]
pub enum LifecycleError {
    /// The tenant has exhausted its reserved resources.
    #[error("tenant resource budget exhausted")]
    TenantBudget,
    /// The controller has exhausted its reserved resources.
    #[error("controller resource budget exhausted")]
    GlobalBudget,
    /// The configured worker count has been reached.
    #[error("worker count limit reached")]
    WorkerLimit,
    /// A newly allocated generation matched an existing generation.
    #[error("worker generation collision")]
    GenerationCollision,
    /// The generation is absent from the controller.
    #[error("unknown worker generation")]
    UnknownWorker,
    /// The requested operation is unavailable in the current state.
    #[error("invalid worker state")]
    InvalidState,
    /// The execution has already completed or was fenced.
    #[error("execution ticket is stale")]
    StaleTicket,
    /// The worker must be retired before its execution sequence can be reused.
    #[error("execution ticket sequence exhausted")]
    TicketExhausted,
}
