//! Partition requests either read source rows or reuse one authenticated cut.
//! Decode and validate the entire selection before performing any source
//! reads.

use std::collections::BTreeSet;

use anyhow::{Result, ensure};
use serde::Deserialize;

use super::{ModelInput, StoredSource, hexadecimal};

#[derive(Deserialize)]
#[serde(untagged)]
enum Input {
    Object(Reference),
    Stored(StoredSource),
}

#[derive(Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
enum Reference {
    Analytical(Box<ModelInput>),
    Raw { key: String },
    Replay { run_id: String, data_digest: String },
}

pub(super) enum Source {
    Analytical(Box<ModelInput>),
    Raw(String),
    Stored(StoredSource),
}

pub(super) struct Branch {
    pub(super) run_id: String,
    pub(super) data_digest: String,
}

#[derive(Deserialize)]
#[serde(try_from = "Vec<Input>")]
pub(super) enum Inputs {
    Sources(Vec<Source>),
    Replay(Vec<Branch>),
}

impl TryFrom<Vec<Input>> for Inputs {
    type Error = anyhow::Error;

    fn try_from(inputs: Vec<Input>) -> Result<Self> {
        ensure!((1..=16).contains(&inputs.len()), "Invalid input count");
        let mut sources = Vec::new();
        let mut branches = Vec::new();
        for input in inputs {
            match input {
                Input::Object(Reference::Analytical(input)) => {
                    sources.push(Source::Analytical(input))
                },
                Input::Stored(source) => sources.push(Source::Stored(source)),
                Input::Object(Reference::Raw { key }) => {
                    sources.push(Source::Raw(key))
                },
                Input::Object(Reference::Replay {
                    run_id,
                    data_digest,
                }) => {
                    ensure!(
                        hexadecimal(&run_id, 64) &&
                            hexadecimal(&data_digest, 64),
                        "Invalid replay"
                    );
                    branches.push(Branch {
                        run_id,
                        data_digest,
                    });
                },
            }
        }
        if branches.is_empty() {
            return Ok(Self::Sources(sources));
        }
        ensure!(sources.is_empty(), "Cannot mix replay and input sources");
        ensure!(branches.len() <= 4, "Replay branch quota");
        let mut seen = BTreeSet::new();
        ensure!(
            branches.iter().all(|branch| seen.insert(&branch.run_id)),
            "Duplicate branch"
        );
        Ok(Self::Replay(branches))
    }
}
