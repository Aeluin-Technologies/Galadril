//! Execution and physical cessation contract exposed by runtime backends.

use std::future::Future;

use serde_json::{Map, Value};

use crate::model::{Affinity, Requirements, RuntimeName};

/// Owns worker allocation, supervised execution and shutdown evidence.
/// Dropping an invocation never authorizes reuse of an unconfirmed worker.
pub trait WorkerRuntime: Send + Sync {
    /// A backend-specific error that retains admission and cessation evidence.
    type Error;

    /// The backend's report on physical shutdown and unresolved workers.
    type Shutdown;

    /// Executes one admitted invocation on a matching worker generation.
    /// # Errors
    /// Reports failed admission or execution with the backend's evidence of
    /// cessation.
    fn execute(
        &self,
        affinity: Affinity,
        requirements: Requirements,
        entrypoint: RuntimeName,
        input: Map<String, Value>,
    ) -> impl Future<Output = Result<Map<String, Value>, Self::Error>> + Send;

    /// Drains the runtime and reports which resources can be safely released.
    /// # Errors
    /// Reports failures that prevent the backend from producing a shutdown
    /// report.
    fn shutdown(
        &mut self,
    ) -> impl Future<Output = Result<Self::Shutdown, Self::Error>> + Send;
}
