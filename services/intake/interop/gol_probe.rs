//! Test-only process boundary for the shared compiler. No source or
//! diagnostics leave the process. Unknown failures use the generic status.

use std::io::{self, Read};
use std::process::ExitCode;

use galadril_ontology::ExternalTypeRegistry;
use galadril_ontology::semantic::{Code, Environment, analyze_project};
use galadril_ontology::syntax::{ErrorCode, parse_source};

const MAX_SOURCE_BYTES: u64 = 1024;
const SYNTAX: u8 = 20;
const TYPE_MISMATCH: u8 = 21;

fn main() -> ExitCode {
    let mut source = String::new();
    let mut input = io::stdin().lock().take(MAX_SOURCE_BYTES + 1);
    if input.read_to_string(&mut source).is_err() ||
        source.is_empty() ||
        input.limit() == 0
    {
        return ExitCode::FAILURE;
    }

    let tree = match parse_source("synthetic.gol", &source) {
        Ok(tree) => tree,
        Err(error) if error.code() == ErrorCode::Syntax => {
            return ExitCode::from(SYNTAX);
        },
        Err(_) => return ExitCode::FAILURE,
    };

    let registry = ExternalTypeRegistry::default();
    match analyze_project(&[tree], &Environment::new(&registry)) {
        Ok(_) => ExitCode::SUCCESS,
        Err(errors)
            if errors.iter().any(|d| d.code() == Code::TypeMismatch) =>
        {
            ExitCode::from(TYPE_MISMATCH)
        },
        Err(_) => ExitCode::FAILURE,
    }
}
