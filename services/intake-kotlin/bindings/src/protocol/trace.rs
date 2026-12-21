//! Lifetime of one broker notification and its current object.

#[cfg(test)]
mod tests;

use std::collections::HashMap;
use std::time::Instant;

use anyhow::{Context, Result};
use opentelemetry::metrics::{Counter, Histogram};
use opentelemetry::{KeyValue, global};
use tracing::Span;
use tracing_opentelemetry::OpenTelemetrySpanExt as _;

// Callsite interest is process-wide. The binary protocol fixture executes
// the same sites without a subscriber while the capture test installs one.
#[cfg(test)]
pub(super) static TRACE_FIXTURE: std::sync::Mutex<()> =
    std::sync::Mutex::new(());

pub(crate) struct Trace {
    message: Option<(Span, Instant)>,
    object: Option<Span>,
    messages: Counter<u64>,
    duration: Histogram<f64>,
}

impl Default for Trace {
    fn default() -> Self {
        let meter = global::meter("galadril.intake.kafka");
        Self::new(
            meter
                .u64_counter("messaging.process.count")
                .with_description("number of processed kafka messages")
                .build(),
            meter
                .f64_histogram("messaging.process.duration")
                .with_description("kafka message processing duration")
                .with_unit("s")
                .build(),
        )
    }
}

impl Trace {
    fn new(messages: Counter<u64>, duration: Histogram<f64>) -> Self {
        Self {
            message: None,
            object: None,
            messages,
            duration,
        }
    }

    pub(super) fn reset(&mut self, headers: &HashMap<String, String>) {
        self.finish(false);
        let parent = global::get_text_map_propagator(|p| p.extract(headers));
        let span = tracing::info_span!(
            parent: None,
            "kafka.message.process",
            otel.kind = "consumer",
            messaging.system = "kafka"
        );
        if span.set_parent(parent).is_err() {
            tracing::warn!("Trace parent unavailable");
        }
        self.message = Some((span, Instant::now()));
    }

    pub(super) fn start_object(&mut self) -> Result<()> {
        let (message, _) =
            self.message.as_ref().context("Missing notification")?;
        self.object = Some(tracing::info_span!(
            parent: message,
            "intake.process_object",
            pipeline = "intake",
            step = "validate_and_route"
        ));
        Ok(())
    }

    pub(super) fn active(&self) -> Span {
        self.object
            .as_ref()
            .or_else(|| self.message.as_ref().map(|(span, _)| span))
            .cloned()
            .unwrap_or_else(Span::none)
    }

    /// The caller reports success only after synchronous Kafka commit.
    /// No span or permit survives into the next consumer poll.
    pub(super) fn finish(&mut self, success: bool) {
        self.object = None;
        if let Some((span, started)) = self.message.take() {
            if !success {
                tracing::warn!(parent: &span, "Intake notification unsettled");
            }
            drop(span);
            let attributes = [KeyValue::new(
                "messaging.process.status",
                if success { "success" } else { "error" },
            )];
            self.messages.add(1, &attributes);
            self.duration
                .record(started.elapsed().as_secs_f64(), &attributes);
        }
    }
}

impl Drop for Trace {
    fn drop(&mut self) {
        self.finish(false);
    }
}
