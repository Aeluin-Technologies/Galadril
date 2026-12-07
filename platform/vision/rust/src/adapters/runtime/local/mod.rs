//! Maps Local runtime failures to Vision's scientific execution port.

use serde_json::{Map, Value};
use vision_orchestration::model::{Affinity, Requirements, RuntimeName};
use vision_orchestration::pool::{ExecutionError, LocalOrchestrator};
use vision_orchestration::runtime::WorkerRuntime;
use vision_orchestration::supervisor::LifecycleError;

use crate::ports::{RuntimeDispatchError, ScientificRuntime};

impl ScientificRuntime for LocalOrchestrator {
    async fn execute(
        &self,
        affinity: Affinity,
        requirements: Requirements,
        entrypoint: RuntimeName,
        input: Map<String, Value>,
    ) -> Result<Map<String, Value>, RuntimeDispatchError> {
        WorkerRuntime::execute(self, affinity, requirements, entrypoint, input)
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
