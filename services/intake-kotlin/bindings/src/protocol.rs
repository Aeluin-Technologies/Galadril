//! Bounded binary framing. No caller-supplied path, URI or signing input.

mod trace;

use std::collections::HashMap;
use std::io::{Read, Write};

use anyhow::{Context, Result, bail, ensure};
use galadril_ingestion_bronze::domain::permits::PermitPhase;
use galadril_ingestion_bronze::domain::ports::InvalidRecord;
use galadril_ingestion_bronze::telemetry::w3c_carrier;
use tracing::Instrument as _;
use tracing_opentelemetry::OpenTelemetrySpanExt as _;

pub(super) use self::trace::Trace;
use crate::ports::{Coordinates, Ports};

const PREFIX: [u8; 3] = [b'I', b'B', 1];
const LIMIT: usize = 1 << 20;

pub(super) struct Request {
    pub(super) opcode: u8,
    pub(super) operation: Operation,
}

pub(super) enum Operation {
    Config,
    Open(Vec<u8>),
    Inspect(usize),
    Permit(PermitPhase),
    Resolve,
    Prepare,
    Next,
    Probe(Vec<u8>),
    Parent(HashMap<String, String>),
    Finish(bool),
}

pub(super) enum Response {
    Data(Vec<u8>),
    Absent,
    Invalid,
}

pub(super) fn read(input: &mut impl Read) -> Result<Option<Request>> {
    let mut first = [0];
    if input.read(&mut first)? == 0 {
        return Ok(None);
    }
    let mut suffix = [0; 7];
    input.read_exact(&mut suffix)?;
    let [a, b, opcode, w, x, y, z] = suffix;
    let [start] = first;
    ensure!([start, a, b] == PREFIX, "Unsupported protocol version");
    let len = usize::try_from(u32::from_be_bytes([w, x, y, z]))?;
    ensure!(len <= LIMIT, "Oversize request");
    let operation = match (opcode, len) {
        (1, 0) => Operation::Config,
        (2 | 11, 1..) => {
            let mut raw = vec![0; len];
            input.read_exact(&mut raw)?;
            if opcode == 2 {
                Operation::Open(raw)
            } else {
                Operation::Probe(raw)
            }
        },
        (3, 4) => {
            let mut raw = [0; 4];
            input.read_exact(&mut raw)?;
            Operation::Inspect(usize::try_from(u32::from_be_bytes(raw))?)
        },
        (4, 0) => Operation::Permit(PermitPhase::Read),
        (5, 0) => Operation::Permit(PermitPhase::Publish),
        (6, 0) => Operation::Permit(PermitPhase::Rejected),
        (7, 0) => Operation::Permit(PermitPhase::Published),
        (8, 0) => Operation::Resolve,
        (9, 0) => Operation::Prepare,
        (10, 0) => Operation::Next,
        (12, 8..=575) => {
            let mut fields = input.take(u64::try_from(len)?);
            let parent = trace_field(&mut fields, 55)?;
            let state = trace_field(&mut fields, 512)?;
            ensure!(fields.limit() == 0, "Trailing trace data");
            Operation::Parent(HashMap::from([
                ("traceparent".to_owned(), parent),
                ("tracestate".to_owned(), state),
            ]))
        },
        (13, 0) => Operation::Finish(true),
        (14, 0) => Operation::Finish(false),
        _ => bail!("Unknown operation or length"),
    };
    Ok(Some(Request { opcode, operation }))
}

fn trace_field(input: &mut impl Read, max: usize) -> Result<String> {
    let mut size = [0; 4];
    input.read_exact(&mut size)?;
    let length = usize::try_from(u32::from_be_bytes(size))?;
    ensure!(length <= max, "Oversize carrier");
    let mut value = vec![0; length];
    input.read_exact(&mut value)?;
    Ok(String::from_utf8(value)?)
}

fn field(bytes: &mut Vec<u8>, raw: &[u8]) -> Result<()> {
    let remaining = LIMIT.saturating_sub(bytes.len());
    ensure!(raw.len().saturating_add(4) <= remaining, "Oversize field");
    bytes.extend_from_slice(&u32::try_from(raw.len())?.to_be_bytes());
    bytes.extend_from_slice(raw);
    Ok(())
}

fn text<'a>(fields: impl IntoIterator<Item = &'a str>) -> Result<Vec<u8>> {
    let mut out = Vec::new();
    for value in fields {
        field(&mut out, value.as_bytes())?;
    }
    Ok(out)
}

fn coordinates(pin: &Coordinates) -> Result<Vec<u8>> {
    text([
        pin.tenant.as_str(),
        &pin.pipeline,
        &pin.revision,
        &pin.source,
    ])
}

fn count(value: usize) -> Result<Response> {
    Ok(Response::Data(u32::try_from(value)?.to_be_bytes().to_vec()))
}

impl Operation {
    pub(super) async fn execute(
        self,
        ports: &mut Ports,
        trace: &mut Trace,
    ) -> Result<Response> {
        let span = match &self {
            Self::Parent(_) | Self::Finish(_) => tracing::Span::none(),
            Self::Inspect(_) => {
                trace.start_object()?;
                trace.active()
            },
            _ => trace.active(),
        };
        self.dispatch(ports, trace).instrument(span).await
    }

    async fn dispatch(
        self,
        ports: &mut Ports,
        trace: &mut Trace,
    ) -> Result<Response> {
        match self {
            Self::Parent(headers) => {
                ports.clear();
                trace.reset(&headers);
                Ok(Response::Data(Vec::new()))
            },
            Self::Finish(success) => {
                ports.clear();
                trace.finish(success);
                Ok(Response::Data(Vec::new()))
            },
            Self::Config => {
                let (brokers, group, notifications) = ports.connection();
                Ok(Response::Data(text([brokers, group, notifications])?))
            },
            Self::Open(bytes) => count(ports.open(&bytes)?),
            Self::Inspect(index) => match ports.inspect(index).await? {
                Some(tenant) => Ok(Response::Data(text([tenant.as_str()])?)),
                None => Ok(Response::Absent),
            },
            Self::Permit(phase) => match ports.permit(phase).await? {
                Some(pin) => Ok(Response::Data(coordinates(&pin)?)),
                None => Ok(Response::Absent),
            },
            Self::Resolve => {
                Ok(Response::Data(coordinates(&ports.resolve().await?)?))
            },
            Self::Prepare => match ports.prepare().await {
                Ok(size) => count(size),
                Err(error) if error.is::<InvalidRecord>() => {
                    Ok(Response::Invalid)
                },
                Err(error) => Err(error),
            },
            Self::Next => {
                let frame = ports.next()?;
                let mut bytes = coordinates(&frame.pin)?;
                field(&mut bytes, frame.topic.as_bytes())?;
                field(&mut bytes, frame.key.as_bytes())?;
                field(&mut bytes, &frame.value)?;
                field(&mut bytes, &frame.mac)?;
                let context = tracing::Span::current().context();
                let carrier = w3c_carrier(&context);
                for key in ["traceparent", "tracestate"] {
                    field(
                        &mut bytes,
                        carrier.get(key).unwrap_or_default().as_bytes(),
                    )?;
                }
                Ok(Response::Data(bytes))
            },
            Self::Probe(_) => bail!("Not a probe session"),
        }
    }
}

pub(super) fn reply(
    output: &mut impl Write,
    opcode: u8,
    result: Result<Response>,
) -> Result<()> {
    let (status, data) = match result {
        Ok(Response::Data(bytes)) => (0, bytes),
        Err(_) => (1, Vec::new()),
        Ok(Response::Absent) => (2, Vec::new()),
        Ok(Response::Invalid) => (3, Vec::new()),
    };
    ensure!(data.len() <= LIMIT, "Oversize response");
    output.write_all(&PREFIX)?;
    output.write_all(&[opcode, status])?;
    output.write_all(&u32::try_from(data.len())?.to_be_bytes())?;
    output.write_all(&data)?;
    output.flush().context("Reply failed")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn completion_commands_have_no_payload() -> Result<()> {
        for opcode in [13, 14] {
            let frame = [73, 66, 1, opcode, 0, 0, 0, 0];
            let request = read(&mut frame.as_slice())?.context("missing")?;
            assert_eq!(request.opcode, opcode);
            let Operation::Finish(success) = request.operation else {
                bail!("Missing completion command")
            };
            assert_eq!(success, opcode == 13);
            let mut response = Vec::new();
            reply(&mut response, opcode, Ok(Response::Data(Vec::new())))?;
            assert_eq!(response, [73, 66, 1, opcode, 0, 0, 0, 0, 0]);
            let extra = [73, 66, 1, opcode, 0, 0, 0, 1, 0];
            assert!(read(&mut extra.as_slice()).is_err());
        }
        Ok(())
    }

    #[test]
    fn trace_reset_requires_a_single_bounded_pair() -> Result<()> {
        let reset = [73, 66, 1, 12, 0, 0, 0, 8, 0, 0, 0, 0, 0, 0, 0, 0];
        assert!(read(&mut reset.as_slice())?.is_some());
        let mut malformed = reset;
        malformed[11] = 1;
        assert!(read(&mut malformed.as_slice()).is_err());
        Ok(())
    }

    #[test]
    fn rejects_version_command_and_length_confusion() -> Result<()> {
        for frame in [
            vec![73, 66, 0, 1, 0, 0, 0, 0],
            vec![73, 66, 1, 0, 0, 0, 0, 0],
            vec![73, 66, 1, 1, 0, 0, 0, 1, 1],
            vec![73, 66, 1, 2, 0, 16, 0, 1],
            vec![73, 66, 1, 3, 0, 0, 0, 3, 0, 0, 0],
            vec![73, 66, 1, 2, 0, 0, 0, 2, 0],
            vec![73, 66],
        ] {
            assert!(read(&mut frame.as_slice()).is_err());
        }
        let mut bytes = [73, 66, 1, 3, 0, 0, 0, 4, 0, 0, 0, 7].as_slice();
        let request = read(&mut bytes)?.context("missing request")?;
        assert!(matches!(request.operation, Operation::Inspect(7)));
        assert!(read(&mut bytes)?.is_none());
        Ok(())
    }

    #[test]
    fn never_returns_diagnostics_or_raw_credentials_on_error() -> Result<()> {
        let mut bytes = Vec::new();
        reply(&mut bytes, 4, Err(anyhow::anyhow!("sensitive")))?;
        assert_eq!(bytes, [73, 66, 1, 4, 1, 0, 0, 0, 0]);
        Ok(())
    }
}
