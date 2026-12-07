//! Validated execution outputs before constructing publication envelopes.

use serde_json::{Map, Value, json};

type Payload = Map<String, Value>;

pub(crate) enum ExecutionOutput {
    Dynamic(Payload),
    Inference(Payload),
    Routing(Payload),
    Resolution {
        record: Payload,
        observations: Vec<Payload>,
    },
    Persistence(CommitReceipt),
    Causal {
        record: Payload,
        receipt: Payload,
    },
}

/// The exact admitted record for a confirmed or effect-free sink outcome.
pub(crate) struct CommitReceipt {
    pub(crate) record: Payload,
}

impl ExecutionOutput {
    pub(crate) fn into_payload(self) -> Payload {
        match self {
            Self::Dynamic(payload) |
            Self::Inference(payload) |
            Self::Routing(payload) => payload,
            Self::Resolution {
                record,
                observations,
            } => envelope(
                record,
                Value::Array(
                    observations.into_iter().map(Value::Object).collect(),
                ),
            ),
            Self::Persistence(receipt) => {
                envelope(receipt.record, json!({"persisted": true}))
            },
            Self::Causal { record, receipt } => {
                envelope(record, Value::Object(receipt))
            },
        }
    }
}

fn envelope(record: Payload, data: Value) -> Payload {
    Map::from_iter([
        ("record".to_owned(), Value::Object(record)),
        ("data".to_owned(), data),
    ])
}
