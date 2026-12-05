//! Native forward and filter steps bound to one immutable publication.

use std::sync::Arc;

use serde_json::{Map, Value};

use super::WorkerServiceError;
use crate::admission::AdmittedCommand;
use crate::publication::{Publication, PublicationId, StepKind};

#[path = "worker_service_filter.rs"]
mod filter;
use filter::Filter;

/// A compiled operator-selected step requiring no scientific runtime.
pub struct NativeBinding {
    publication: PublicationId,
    step: String,
    operation: Operation,
}

enum Operation {
    Forward,
    Filter(Arc<Filter>),
}

impl NativeBinding {
    /// Compiles a native forward or filter step from the exact published
    /// graph.
    ///
    /// # Errors
    ///
    /// Rejects unknown steps, invalid filter conditions and plugin bindings.
    pub fn compile(
        publication: &Publication,
        step: &str,
    ) -> Result<Self, WorkerServiceError> {
        let route = publication
            .step(step)
            .ok_or(WorkerServiceError::UnsupportedStep)?;
        if route.capability_id().is_some() {
            return Err(WorkerServiceError::UnsupportedStep);
        }

        let operation = match route.kind() {
            StepKind::Forward => Operation::Forward,
            StepKind::Filter => {
                let filter = Filter::compile(route.parameters())
                    .map_err(|_| WorkerServiceError::InvalidNativeFilter)?;
                Operation::Filter(Arc::new(filter))
            },
            _ => return Err(WorkerServiceError::UnsupportedStep),
        };

        Ok(Self {
            publication: publication.identity().clone(),
            step: step.to_owned(),
            operation,
        })
    }

    pub(super) fn check(
        &self,
        admitted: &AdmittedCommand<'_>,
    ) -> Result<(), WorkerServiceError> {
        if admitted.publication().identity() != &self.publication ||
            admitted.step().id() != self.step
        {
            return Err(WorkerServiceError::UnsupportedStep);
        }

        Ok(())
    }

    pub(super) async fn execute(
        &self,
        payload: &Map<String, Value>,
    ) -> Result<Map<String, Value>, WorkerServiceError> {
        let output = payload.clone();
        let Operation::Filter(filter) = &self.operation else {
            return Ok(output);
        };
        let filter = Arc::clone(filter);

        // A caller can stop waiting, but an independent blocking task owns the
        // immutable predicate and input until the pure computation finishes.
        tokio::task::spawn_blocking(move || evaluate(&filter, output))
            .await
            .map_err(|_| WorkerServiceError::NativeTask)
    }
}

fn evaluate(
    filter: &Filter,
    mut output: Map<String, Value>,
) -> Map<String, Value> {
    let accepted = filter.matches(&output);
    output.insert("filter_accepted".to_owned(), Value::Bool(accepted));
    output
}
