//! Immutable broker input bound by an authenticated handoff.

use std::io::{self, Write};

use serde::{Serialize, Serializer};
use serde_json::{Map, Value};
use sha2::{Digest, Sha256};
use uuid::Uuid;

use crate::admission::{AdmissionError, PipelineCommand};
use crate::publication::{ResourceClass, StepKind};

#[cfg(test)]
#[path = "../../../../tests/unit/command/input.rs"]
mod tests;

#[derive(Clone, Copy, Eq, PartialEq)]
pub(crate) struct CommandInputDigest([u8; 32]);

impl CommandInputDigest {
    pub(crate) fn calculate(
        command: &PipelineCommand,
    ) -> Result<Self, AdmissionError> {
        let input = BusinessInput {
            domain: "galadril-vision-command-input-v1",
            event_id: command.event_id(),
            correlation_id: command.correlation_id(),
            causation_id: command.causation_id(),
            pipeline: command.execution_identity(),
            step: command.step_id(),
            step_kind: command.step_kind(),
            resource_class: command.resource_class(),
            entity_id: command.entity_id(),
            payload: CanonicalObject(command.payload()),
            attributes: CanonicalObject(command.attributes()),
        };
        let mut writer = HashWriter(Sha256::new());
        serde_json::to_writer(&mut writer, &input)
            .map_err(|_| AdmissionError::InvalidCommand)?;
        Ok(Self(writer.0.finalize().into()))
    }

    pub(crate) fn bytes(self) -> [u8; 32] {
        self.0
    }
}

impl Serialize for CommandInputDigest {
    fn serialize<S: Serializer>(
        &self,
        serializer: S,
    ) -> Result<S::Ok, S::Error> {
        #[derive(Serialize)]
        struct WireDigest {
            version: u8,
            sha256: String,
        }

        WireDigest {
            version: 1,
            sha256: hex::encode(self.0),
        }
        .serialize(serializer)
    }
}

/// The selected publication and the values available to native execution.
/// Delivery time, attempt and authority tokens can change during replay.
#[derive(Serialize)]
struct BusinessInput<'a> {
    domain: &'static str,
    event_id: Uuid,
    correlation_id: Uuid,
    causation_id: Option<Uuid>,
    pipeline: &'a str,
    step: &'a str,
    step_kind: StepKind,
    resource_class: ResourceClass,
    entity_id: Option<&'a str>,
    payload: CanonicalObject<'a>,
    attributes: CanonicalObject<'a>,
}

struct CanonicalObject<'a>(&'a Map<String, Value>);

impl Serialize for CanonicalObject<'_> {
    fn serialize<S: Serializer>(
        &self,
        serializer: S,
    ) -> Result<S::Ok, S::Error> {
        // Cargo can unify serde_json's insertion-order feature across crates.
        let mut sorted = self.0.iter().collect::<Vec<_>>();
        sorted.sort_unstable_by_key(|(key, _)| *key);
        serializer.collect_map(
            sorted
                .into_iter()
                .map(|(key, value)| (key, CanonicalValue(value))),
        )
    }
}

struct CanonicalValue<'a>(&'a Value);

impl<'a> Serialize for CanonicalValue<'a> {
    fn serialize<S: Serializer>(
        &self,
        serializer: S,
    ) -> Result<S::Ok, S::Error> {
        match self.0 {
            Value::Object(object) => {
                CanonicalObject(object).serialize(serializer)
            },
            Value::Array(values) => {
                serializer.collect_seq(values.iter().map(Self))
            },
            scalar => scalar.serialize(serializer),
        }
    }
}

struct HashWriter(Sha256);

impl Write for HashWriter {
    fn write(&mut self, data: &[u8]) -> io::Result<usize> {
        self.0.update(data);
        Ok(data.len())
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}
