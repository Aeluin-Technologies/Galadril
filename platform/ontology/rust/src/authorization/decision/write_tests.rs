//! Check the exact fields sent to the host without installing a global logger.

use std::sync::mpsc::{SyncSender, sync_channel};

use tracing::field::{Field, Visit};
use tracing::span::{Attributes, Id, Record};
use tracing::{Event, Metadata, Subscriber};

use super::{Denial, FlowError, WriteFailure, write_denial};
use crate::{FieldRef, ModuleVersion, Reference, Version};

#[derive(Default)]
struct Fields(Vec<(String, String)>);

impl Visit for Fields {
    fn record_str(&mut self, field: &Field, value: &str) {
        self.0.push((field.name().to_owned(), value.to_owned()));
    }

    fn record_debug(&mut self, field: &Field, _: &dyn std::fmt::Debug) {
        self.record_str(field, "unexpected non-string field");
    }
}

struct Capture(SyncSender<Fields>);

impl Subscriber for Capture {
    fn enabled(&self, _: &Metadata<'_>) -> bool {
        true
    }

    fn new_span(&self, _: &Attributes<'_>) -> Id {
        Id::from_u64(1)
    }

    fn record(&self, _: &Id, _: &Record<'_>) {}

    fn record_follows_from(&self, _: &Id, _: &Id) {}

    fn enter(&self, _: &Id) {}

    fn exit(&self, _: &Id) {}

    fn event(&self, event: &Event<'_>) {
        let mut fields = Fields::default();
        event.record(&mut fields);
        assert!(self.0.try_send(fields).is_ok());
    }
}

#[test]
fn write_failures_preserve_denial_and_disclose_only_codes()
-> Result<(), Box<dyn std::error::Error>> {
    let owner =
        ModuleVersion::new("private.module".parse()?, Version::new(1, 0, 0))
            .reference("Sensitive".parse()?);
    let field = FieldRef::new(owner.clone(), "hidden".parse()?);
    let (send, receive) = sync_channel(1);
    let _guard = tracing::subscriber::set_default(Capture(send));
    for (target, kind) in [
        (Reference::Symbol(owner), "symbol"),
        (Reference::Field(field), "field"),
    ] {
        for (error, reason) in [
            (WriteFailure::Compound, "Compound"),
            (WriteFailure::Flow(FlowError::WriteDown), "WriteDown"),
            (WriteFailure::Flow(FlowError::Restriction), "Restriction"),
            (WriteFailure::Flow(FlowError::Poisoned), "Poisoned"),
            (WriteFailure::Flow(FlowError::Clearance), "Clearance"),
            (WriteFailure::Flow(FlowError::Binding), "Binding"),
            (WriteFailure::Flow(FlowError::Busy), "Busy"),
        ] {
            assert_eq!(write_denial(&target, error), Denial::Flow);
            let mut fields = receive.try_recv()?.0;
            fields.sort();
            assert_eq!(
                fields,
                [
                    ("event.name", "gol.authorization.write.denied"),
                    ("operation", "Write"),
                    ("reason", reason),
                    ("target_kind", kind),
                ]
                .map(|(key, value)| (key.to_owned(), value.to_owned()))
            );
        }
    }
    assert!(receive.try_recv().is_err());
    Ok(())
}
