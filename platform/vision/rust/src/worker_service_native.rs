//! Native forwarding, filtering and routing for one immutable publication.

use std::sync::Arc;

use serde_json::{Map, Value};

use super::WorkerServiceError;
use crate::admission::AdmittedCommand;
use crate::ledger::NativePreparationCapability;
use crate::publication::{
    Publication, PublicationId, RoutingStrategy, StepDecision, StepKind,
};

#[path = "worker_service_filter.rs"]
mod filter;
use filter::Filter;

#[path = "worker_service_metadata.rs"]
mod metadata;
use metadata::Metadata;

const GOL_PARAMETERS: &[&str] = &[
    "gol_transfer_symbol_key",
    "gol_state_symbol_key",
    "gol_derived_symbol_key",
    "gol_required_symbols",
    "gol_allowed_kinds",
];

fn business_parameters(
    parameters: &Map<String, Value>,
) -> impl Iterator<Item = (&String, &Value)> {
    parameters
        .iter()
        .filter(|(key, _)| !GOL_PARAMETERS.contains(&key.as_str()))
}

/// A compiled operator-selected step requiring no scientific runtime.
pub struct NativeBinding {
    publication: PublicationId,
    step: String,
    operation: Operation,
}

enum Operation {
    Forward,
    Filter(Arc<Filter>),
    Metadata(Metadata),
}

impl NativeBinding {
    /// Compiles a forward, filter or metadata route from the published graph.
    ///
    /// # Errors
    ///
    /// Rejects unsupported strategies, invalid predicates and plugin bindings.
    /// The Registry route contract currently publishes metadata, regex and
    /// Scribe. Regex and Scribe require their existing execution adapters.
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
            StepKind::Route
                if route.routing() == Some(RoutingStrategy::Metadata) =>
            {
                let metadata = Metadata::compile(route.parameters())
                    .map_err(|_| WorkerServiceError::InvalidNativeRoute)?;
                for branch in metadata.labels() {
                    route
                        .successors(StepDecision::Branch(branch))
                        .map_err(|_| WorkerServiceError::InvalidNativeRoute)?;
                }
                Operation::Metadata(metadata)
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

    pub(super) const fn preparation_capability(
        &self,
    ) -> NativePreparationCapability {
        match self.operation {
            Operation::Forward => NativePreparationCapability::Forward,
            Operation::Filter(_) => NativePreparationCapability::Filter,
            Operation::Metadata(_) => NativePreparationCapability::Metadata,
        }
    }

    pub(super) async fn execute(
        &self,
        payload: &Map<String, Value>,
    ) -> Result<Map<String, Value>, WorkerServiceError> {
        let mut output = payload.clone();
        match &self.operation {
            Operation::Forward => Ok(output),
            Operation::Metadata(metadata) => {
                let branch = metadata.branch(payload);
                output.insert(
                    "branch".to_owned(),
                    Value::String(branch.to_owned()),
                );
                Ok(output)
            },
            Operation::Filter(filter) => {
                let filter = Arc::clone(filter);

                // The blocking task owns the predicate and payload through
                // completion.
                tokio::task::spawn_blocking(move || evaluate(&filter, output))
                    .await
                    .map_err(|_| WorkerServiceError::NativeTask)
            },
        }
    }
}

pub(super) fn value_at<'a>(
    payload: &'a Map<String, Value>,
    path: &[Box<str>],
) -> Option<&'a Value> {
    let (first, rest) = path.split_first()?;
    rest.iter()
        .try_fold(payload.get(first.as_ref())?, |value, key| {
            value.as_object()?.get(key.as_ref())
        })
}

fn evaluate(
    filter: &Filter,
    mut output: Map<String, Value>,
) -> Map<String, Value> {
    let accepted = filter.matches(&output);
    output.insert("filter_accepted".to_owned(), Value::Bool(accepted));
    output
}

#[cfg(test)]
#[path = "worker_service_native_routing_tests.rs"]
mod tests;
