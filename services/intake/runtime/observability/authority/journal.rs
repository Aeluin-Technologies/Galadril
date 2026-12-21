//! A finite script for known fixture objects. Never linked into the worker.

use anyhow::{Context, Result, bail, ensure};
use serde::Deserialize;
use serde_json::Value;

#[derive(Clone, Copy, Deserialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum Phase {
    Read,
    Publish,
    Published,
    Rejected,
}

#[derive(Debug, Eq, PartialEq)]
pub(crate) enum Decision {
    Grant,
    Deny,
    Fail,
}

enum Stage {
    Waiting,
    Failed(String),
    Reading(String),
    Reserved(String),
    Closed,
}

pub(crate) struct Entry {
    slot: u8,
    facts: Value,
    stage: Stage,
}

impl Entry {
    pub(crate) fn new(slot: u8, facts: Value) -> Self {
        Self {
            slot,
            facts,
            stage: Stage::Waiting,
        }
    }

    pub(crate) fn check(
        &mut self,
        mut request: Value,
    ) -> Result<(u8, Phase, Decision)> {
        let map = request.as_object_mut().context("missing request")?;
        let phase = serde_json::from_value(
            map.remove("phase").context("missing phase")?,
        )?;
        let attempt = map.remove("attempt_id").context("missing attempt")?;
        let id = attempt.as_str().context("invalid attempt")?;
        ensure!(uuid::Uuid::parse_str(id)?.get_version_num() == 4);
        ensure!(request == self.facts, "fixture evidence mismatch");
        Ok((self.slot, phase, self.decide(phase, id)?))
    }

    pub(crate) fn decide(
        &mut self,
        phase: Phase,
        id: &str,
    ) -> Result<Decision> {
        use Stage::{Closed, Failed, Reading, Reserved, Waiting};

        self.stage = match (&self.stage, phase) {
            (Waiting, Phase::Read) => match self.slot {
                40 | 41 | 45 => return Ok(Decision::Deny),
                44 => {
                    self.stage = Failed(id.into());
                    return Ok(Decision::Fail);
                },
                _ => Reading(id.into()),
            },
            (Failed(old), Phase::Read) if old != id => Reading(id.into()),
            (Reading(old), Phase::Rejected)
                if old == id && matches!(self.slot, 42 | 43) =>
            {
                Closed
            },
            (Reading(old) | Reserved(old), Phase::Publish)
                if old == id && !matches!(self.slot, 42 | 43) =>
            {
                Reserved(id.into())
            },
            (Reserved(old), Phase::Published) if old == id => Closed,
            _ => bail!("unexpected fixture transition"),
        };
        Ok(Decision::Grant)
    }
}
