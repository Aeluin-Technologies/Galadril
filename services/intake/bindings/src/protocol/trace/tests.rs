use std::sync::{Arc, Mutex, PoisonError};

use opentelemetry::metrics::SyncInstrument;
use tracing::span::Id;
use tracing_subscriber::layer::{Context as LayerContext, SubscriberExt};
use tracing_subscriber::{Layer, Registry};

use super::*;

#[derive(Clone, Default)]
struct Capture(Arc<Mutex<Vec<&'static str>>>);

impl Capture {
    fn push(&self, value: &'static str) {
        self.0
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .push(value);
    }

    fn drain(&self) -> Vec<&'static str> {
        let mut events = self.0.lock().unwrap_or_else(PoisonError::into_inner);
        std::mem::take(&mut *events)
    }
}

impl Layer<Registry> for Capture {
    fn on_event(
        &self,
        event: &tracing::Event<'_>,
        context: LayerContext<'_, Registry>,
    ) {
        if let Some(parent) = event.parent().and_then(|id| context.span(id)) {
            assert_eq!(parent.name(), "kafka.message.process");
            assert_eq!(*event.metadata().level(), tracing::Level::WARN);
            assert_eq!(event.fields().count(), 1);
            assert!(event.metadata().fields().field("message").is_some());
            self.push("unsettled");
        }
    }

    fn on_close(&self, id: Id, context: LayerContext<'_, Registry>) {
        if let Some(span) = context.span(&id) {
            self.push(span.name());
        }
    }
}

impl SyncInstrument<u64> for Capture {
    fn measure(&self, measurement: u64, attributes: &[KeyValue]) {
        assert_eq!(measurement, 1);
        let status = "messaging.process.status";
        if attributes == [KeyValue::new(status, "success")] {
            self.push("success");
        } else {
            assert_eq!(attributes, [KeyValue::new(status, "error")]);
            self.push("error");
        }
    }
}

impl SyncInstrument<f64> for Capture {
    fn measure(&self, measurement: f64, attributes: &[KeyValue]) {
        assert!(measurement.is_finite() && measurement >= 0.0);
        assert_eq!(attributes.len(), 1);
        self.push("duration");
    }
}

#[test]
fn settlement_closes_spans_and_drop_accounts_for_failure() -> Result<()> {
    let _fixture =
        TRACE_FIXTURE.lock().unwrap_or_else(PoisonError::into_inner);
    let events = Capture::default();
    let registry = tracing_subscriber::registry().with(events.clone());
    let _guard = tracing::subscriber::set_default(registry);
    let mut trace = Trace::new(
        Counter::new(Arc::new(events.clone())),
        Histogram::new(Arc::new(events.clone())),
    );
    let headers = HashMap::new();
    let closed = |status| {
        let mut events = vec!["intake.process_object"];
        if status == "error" {
            events.push("unsettled");
        }
        events.extend(["kafka.message.process", status, "duration"]);
        events
    };
    assert!(trace.start_object().is_err());
    for (success, status) in [(true, "success"), (false, "error")] {
        trace.reset(&headers);
        trace.start_object()?;
        trace.start_object()?;
        assert_eq!(events.drain(), ["intake.process_object"]);
        trace.finish(success);
        assert_eq!(events.drain(), closed(status));
        assert!(trace.start_object().is_err());
        trace.finish(false);
        assert!(events.drain().is_empty());
    }
    trace.reset(&headers);
    trace.reset(&headers);
    let reset = ["unsettled", "kafka.message.process", "error", "duration"];
    assert_eq!(events.drain(), reset);
    trace.start_object()?;
    drop(trace);
    assert_eq!(events.drain(), closed("error"));
    Ok(())
}
