//! A statically linked, stdio-only word count proposal for the independent
//! plugin smoke.

use std::collections::BTreeMap;
use std::io::{self, BufRead, Read, Write};
use std::num::{NonZeroU32, NonZeroU64};
use std::process::ExitCode;

use serde::de::IgnoredAny;
use serde::{Deserialize, Serialize};

const MAX_FRAME: u64 = 1024 * 1024;
const CAPABILITY: &str = "signalprobe.algorithm.count";
const VERSION: &str = "7.2.1";

#[derive(Deserialize, Eq, PartialEq)]
#[serde(deny_unknown_fields)]
struct Binding {
    capability_id: String,
    capability_version: String,
    publication_sha256: String,
    artifact_sha256: String,
}

struct Configuration {
    profile: String,
    entrypoint: String,
    binding: Binding,
}

impl Configuration {
    fn parse(arguments: impl IntoIterator<Item = String>) -> io::Result<Self> {
        let mut options = BTreeMap::new();
        let mut arguments = arguments.into_iter();
        while let Some(flag) = arguments.next() {
            let value = arguments.next().ok_or_else(invalid_request)?;
            if options.insert(flag, value).is_some() {
                return Err(invalid_request());
            }
        }
        let mut required =
            |key| options.remove(key).ok_or_else(invalid_request);
        let configuration = Self {
            profile: required("--profile")?,
            entrypoint: required("--entrypoint")?,
            binding: Binding {
                capability_id: required("--capability-id")?,
                capability_version: required("--capability-version")?,
                publication_sha256: required("--publication-sha256")?,
                artifact_sha256: required("--artifact-sha256")?,
            },
        };
        let binding = &configuration.binding;
        if !options.is_empty() ||
            configuration.profile.is_empty() ||
            configuration.entrypoint.is_empty() ||
            binding.capability_id != CAPABILITY ||
            binding.capability_version != VERSION ||
            !is_digest(&binding.publication_sha256) ||
            !is_digest(&binding.artifact_sha256)
        {
            return Err(invalid_request());
        }
        Ok(configuration)
    }
}

fn is_digest(value: &str) -> bool {
    value.len() == 64 &&
        value
            .bytes()
            .all(|byte| matches!(byte, b'0'..=b'9' | b'a'..=b'f'))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Resources {
    #[serde(rename = "cpu_millis")]
    _cpu_millis: NonZeroU32,
    #[serde(rename = "memory_bytes")]
    _memory_bytes: NonZeroU64,
    gpu_millis: u32,
    vram_bytes: u64,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Parameters {}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Invocation {
    plugin_binding: Binding,
    data: String,
    #[serde(rename = "parameters")]
    _parameters: Parameters,
}

#[derive(Deserialize)]
#[serde(tag = "type", rename_all = "snake_case", deny_unknown_fields)]
enum Operation {
    Start {
        worker: String,
        profile: String,
        resources: Resources,
    },
    Load {
        worker: String,
        model: String,
    },
    Execute {
        worker: String,
        entrypoint: String,
        input: Invocation,
    },
    Destroy {
        worker: String,
    },
    Status {
        worker: String,
    },
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    version: u8,
    id: NonZeroU64,
    operation: Operation,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Header {
    version: u8,
    id: NonZeroU64,
    #[serde(rename = "operation")]
    _operation: IgnoredAny,
}

#[derive(Serialize)]
struct Response {
    version: u8,
    id: NonZeroU64,
    outcome: Outcome,
}

#[derive(Serialize)]
#[serde(tag = "type", rename_all = "snake_case")]
enum Outcome {
    Ack,
    Error { code: &'static str },
    Status { state: &'static str },
    Result { output: Completion },
}

#[derive(Serialize)]
#[serde(tag = "type", rename_all = "snake_case")]
enum Completion {
    Completed { output: Proposal },
}

#[derive(Serialize)]
struct Proposal {
    proposal: WordCount,
}

#[derive(Serialize)]
struct WordCount {
    words: usize,
}

#[derive(Default)]
enum Session {
    #[default]
    Fresh,
    Started(String),
    Loaded(String),
    Retired(String),
}

impl Session {
    fn dispatch(
        &mut self,
        operation: Operation,
        configuration: &Configuration,
    ) -> Outcome {
        match operation {
            Operation::Start {
                worker,
                profile,
                resources,
            } => {
                if worker.is_empty() || worker.len() > 128 {
                    return Outcome::Error {
                        code: "invalid_request",
                    };
                }
                if !matches!(self, Self::Fresh) {
                    return Outcome::Error {
                        code: "invalid_state",
                    };
                }
                if profile != configuration.profile {
                    return Outcome::Error {
                        code: "unknown_profile",
                    };
                }
                if resources.gpu_millis != 0 || resources.vram_bytes != 0 {
                    return Outcome::Error {
                        code: "unavailable",
                    };
                }
                *self = Self::Started(worker);
                Outcome::Ack
            },
            Operation::Status { worker } => Outcome::Status {
                state: match self {
                    Self::Started(id) | Self::Loaded(id) if id == &worker => {
                        "ready"
                    },
                    Self::Retired(id) if id == &worker => "absent",
                    _ => "unknown",
                },
            },
            Operation::Load { worker, model }
                if matches!(self, Self::Started(id) | Self::Loaded(id) if id == &worker) &&
                    model == "no-model" =>
            {
                *self = Self::Loaded(worker);
                Outcome::Ack
            },
            Operation::Execute {
                worker,
                entrypoint,
                input,
            } if matches!(self, Self::Loaded(id) if *id == worker) => {
                if entrypoint != configuration.entrypoint ||
                    input.plugin_binding != configuration.binding
                {
                    return Outcome::Error {
                        code: "invalid_request",
                    };
                }
                let words = input.data.split_whitespace().count();
                Outcome::Result {
                    output: Completion::Completed {
                        output: Proposal {
                            proposal: WordCount { words },
                        },
                    },
                }
            },
            Operation::Destroy { worker } if matches!(self, Self::Started(id) | Self::Loaded(id) | Self::Retired(id) if id == &worker) =>
            {
                *self = Self::Retired(worker);
                Outcome::Ack
            },
            _ => Outcome::Error {
                code: "invalid_state",
            },
        }
    }
}

fn invalid_request() -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, "Invalid Signalprobe request")
}

fn serve(
    mut source: impl BufRead,
    mut sink: impl Write,
    configuration: &Configuration,
) -> io::Result<()> {
    let mut buffer = Vec::new();
    let mut session = Session::default();
    loop {
        buffer.clear();
        let bytes = source
            .by_ref()
            .take(MAX_FRAME + 2)
            .read_until(b'\n', &mut buffer)?;
        if bytes == 0 {
            return Ok(());
        }
        if u64::try_from(bytes).map_err(|_| invalid_request())? > MAX_FRAME + 1 ||
            buffer.last() != Some(&b'\n')
        {
            return Err(invalid_request());
        }
        let response = match serde_json::from_slice::<Request>(&buffer) {
            Ok(request) if request.version == 1 => Response {
                version: request.version,
                id: request.id,
                outcome: session.dispatch(request.operation, configuration),
            },
            _ => {
                let header: Header = serde_json::from_slice(&buffer)
                    .map_err(|_| invalid_request())?;
                if header.version != 1 {
                    return Err(invalid_request());
                }
                Response {
                    version: header.version,
                    id: header.id,
                    outcome: Outcome::Error {
                        code: "invalid_request",
                    },
                }
            },
        };
        serde_json::to_writer(&mut sink, &response)?;
        sink.write_all(b"\n")?;
        sink.flush()?;
    }
}

fn main() -> ExitCode {
    match Configuration::parse(std::env::args().skip(1)).and_then(
        |configuration| {
            serve(io::stdin().lock(), io::stdout().lock(), &configuration)
        },
    ) {
        Ok(()) => ExitCode::SUCCESS,
        Err(_) => ExitCode::FAILURE,
    }
}

#[cfg(test)]
#[path = "signalprobe_test.rs"]
mod tests;
