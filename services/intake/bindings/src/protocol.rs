//! Bounded binary framing. No caller-supplied path, URI or signing input.

mod session;
#[cfg(test)]
mod tests;
mod trace;

use std::collections::HashMap;
use std::io::{Read, Write};

use anyhow::{Context, Result, bail, ensure};
use galadril_ingestion_bronze::domain::permits::PermitPhase;
use galadril_ingestion_bronze::domain::ports::InvalidRecord;
use galadril_ingestion_bronze::telemetry::w3c_carrier;
use tracing::Instrument as _;
use tracing_opentelemetry::OpenTelemetrySpanExt as _;

pub(super) use self::session::Session;
pub(super) use self::trace::Trace;
use crate::ports::{Coordinates, Signed};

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
    let operation = decode(opcode, len, input)?;
    Ok(Some(Request { opcode, operation }))
}

fn decode(opcode: u8, len: usize, input: &mut impl Read) -> Result<Operation> {
    if len == 0 {
        return empty_command(opcode);
    }
    match (opcode, len) {
        (2 | 11, _) => {
            let mut raw = vec![0; len];
            input.read_exact(&mut raw)?;
            if opcode == 2 {
                Ok(Operation::Open(raw))
            } else {
                Ok(Operation::Probe(raw))
            }
        },
        (3, 4) => {
            let mut raw = [0; 4];
            input.read_exact(&mut raw)?;
            let index = usize::try_from(u32::from_be_bytes(raw))?;
            Ok(Operation::Inspect(index))
        },
        (12, 8..=575) => {
            let mut fields = input.take(u64::try_from(len)?);
            let parent = trace_field(&mut fields, 55)?;
            let state = trace_field(&mut fields, 512)?;
            ensure!(fields.limit() == 0, "Trailing trace data");
            Ok(Operation::Parent(HashMap::from([
                ("traceparent".to_owned(), parent),
                ("tracestate".to_owned(), state),
            ])))
        },
        _ => bail!("Unknown operation or length"),
    }
}

fn empty_command(opcode: u8) -> Result<Operation> {
    Ok(match opcode {
        1 => Operation::Config,
        4 => Operation::Permit(PermitPhase::Read),
        5 => Operation::Permit(PermitPhase::Publish),
        6 => Operation::Permit(PermitPhase::Rejected),
        7 => Operation::Permit(PermitPhase::Published),
        8 => Operation::Resolve,
        9 => Operation::Prepare,
        10 => Operation::Next,
        13 => Operation::Finish(true),
        14 => Operation::Finish(false),
        _ => bail!("Unknown operation or length"),
    })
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

/// Only deterministic payload failures close a rejected attempt.
fn preparation(result: Result<usize>) -> Result<Response> {
    match result {
        Ok(size) => count(size),
        Err(error) if error.is::<InvalidRecord>() => Ok(Response::Invalid),
        Err(error) => Err(error),
    }
}

/// Preserve the binary datum and MAC. W3C metadata is outside the tag.
fn delivery(frame: &Signed) -> Result<Response> {
    let mut bytes = coordinates(&frame.pin)?;
    field(&mut bytes, frame.topic.as_bytes())?;
    field(&mut bytes, frame.key.as_bytes())?;
    field(&mut bytes, &frame.value)?;
    field(&mut bytes, &frame.mac)?;
    let context = tracing::Span::current().context();
    let carrier = w3c_carrier(&context);
    for key in ["traceparent", "tracestate"] {
        field(&mut bytes, carrier.get(key).unwrap_or_default().as_bytes())?;
    }
    Ok(Response::Data(bytes))
}

impl Operation {
    pub(super) async fn execute(
        self,
        ports: &mut impl Session,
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
        ports: &mut impl Session,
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
            Self::Prepare => preparation(ports.prepare().await),
            Self::Next => delivery(&ports.next()?),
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
