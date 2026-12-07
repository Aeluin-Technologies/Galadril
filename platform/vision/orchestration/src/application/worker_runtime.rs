//! Execution and physical cessation contract exposed by runtime backends.

use std::future::Future;

use serde_json::{Map, Value};

use crate::model::{Affinity, Requirements, RuntimeName};

/// A validated worker operation name, distinct from profile and model names.
pub struct Entrypoint(RuntimeName);

impl From<RuntimeName> for Entrypoint {
    fn from(name: RuntimeName) -> Self {
        Self(name)
    }
}

impl Entrypoint {
    /// Returns the validated name for matching and logging.
    #[must_use]
    pub fn as_str(&self) -> &str {
        self.0.as_str()
    }

    /// Converts the operation name at the worker protocol boundary.
    #[must_use]
    pub fn into_runtime_name(self) -> RuntimeName {
        self.0
    }
}

/// An admitted invocation and its runtime-specific input object.
pub struct WorkerInvocation {
    /// Tenant, immutable binding, profile and model selected by admission.
    pub affinity: Affinity,
    /// Reservation required until physical cessation is confirmed.
    pub requirements: Requirements,
    /// Operation selected by the admitted step.
    pub entrypoint: Entrypoint,
    /// Dynamic input owned by the worker protocol.
    pub input: Map<String, Value>,
}

/// The runtime's reply object, before application-specific outcome validation.
pub struct WorkerReply(Map<String, Value>);

impl From<Map<String, Value>> for WorkerReply {
    fn from(value: Map<String, Value>) -> Self {
        Self(value)
    }
}

impl WorkerReply {
    /// Transfers the reply to its application-specific decoder.
    #[must_use]
    pub fn into_object(self) -> Map<String, Value> {
        self.0
    }
}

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
        invocation: WorkerInvocation,
    ) -> impl Future<Output = Result<WorkerReply, Self::Error>> + Send;

    /// Drains the runtime and reports which resources can be safely released.
    /// # Errors
    /// Reports failures that prevent the backend from producing a shutdown
    /// report.
    fn shutdown(
        &mut self,
    ) -> impl Future<Output = Result<Self::Shutdown, Self::Error>> + Send;
}
