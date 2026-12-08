//! Maps Local runtime failures to Vision's scientific execution port.

use vision_orchestration::pool::{ExecutionError, LocalOrchestrator};
use vision_orchestration::runtime::{
    WorkerInvocation, WorkerReply, WorkerRuntime,
};
use vision_orchestration::supervisor::LifecycleError;

use crate::ports::{RuntimeDispatchError, ScientificRuntime};

impl ScientificRuntime for LocalOrchestrator {
    async fn execute(
        &self,
        invocation: WorkerInvocation,
    ) -> Result<WorkerReply, RuntimeDispatchError> {
        WorkerRuntime::execute(self, invocation)
            .await
            .map_err(|error| match error {
                ExecutionError::Saturated |
                ExecutionError::Admission(
                    LifecycleError::GlobalBudget |
                    LifecycleError::TenantBudget |
                    LifecycleError::WorkerLimit,
                ) => RuntimeDispatchError::Backpressure,
                other if other.deadline_exceeded() => {
                    RuntimeDispatchError::DeadlineExceeded
                },
                other if other.cessation_confirmed() => {
                    RuntimeDispatchError::Unavailable
                },
                _ => RuntimeDispatchError::CessationUnconfirmed,
            })
    }
}
