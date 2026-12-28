//! Project the synthetic register to one closed exposure assignment.
//! No LI archive, scores, outcome updates or labels cross the process
//! boundary.
use std::io::{Read, Write};
use std::process::{Command, Stdio};

use li_storage::ledger::population::Manifest;

use super::consumer::{Outcome, Unavailable};

/// This cache belongs to one frozen synthetic register under one live grant.
/// All other occurrences are ancillary by design. Only the two label roles
/// determine exposure, so repeats can share work without losing draw mass.
#[derive(Default)]
pub(super) struct Trial {
    linked: Option<f64>,
    separate: Option<f64>,
}

impl Trial {
    pub(super) fn calls(&self) -> usize {
        usize::from(self.linked.is_some()) +
            usize::from(self.separate.is_some())
    }

    pub(super) fn estimate(
        &mut self,
        manifest: &Manifest,
        labels: &[usize],
    ) -> Result<Outcome, Unavailable> {
        let [subject, registration, ..] = manifest.observations.as_slice()
        else {
            return Err(Unavailable);
        };
        let [a, b, ..] = labels else {
            return Err(Unavailable);
        };
        if manifest.observations.len() != 504 ||
            subject.key() != "r-0" ||
            registration.key() != "r-1" ||
            labels.len() != manifest.observations.len()
        {
            return Err(Unavailable);
        }
        let (slot, assignment) = if a == b {
            (&mut self.linked, "linked")
        } else {
            (&mut self.separate, "separate")
        };
        if let Some(effect) = *slot {
            return Ok(Outcome::Estimate(effect));
        }
        let effect = invoke(assignment).map_err(|_| Unavailable)?;
        *slot = Some(effect);
        Ok(Outcome::Estimate(effect))
    }
}

fn invoke(assignment: &str) -> Result<f64, Box<dyn std::error::Error>> {
    let binary = std::env::var_os("AMARTH_TEST_PROVIDER").ok_or("provider")?;
    let mut child = Command::new("/usr/bin/timeout")
        .args(["--kill-after=5", "60"])
        .arg(binary)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()?;
    let mut response = Vec::new();
    let mut transfer = || -> std::io::Result<()> {
        let mut input = child
            .stdin
            .take()
            .ok_or_else(|| std::io::Error::other("stdin"))?;
        writeln!(input, "{assignment}")?;
        drop(input);
        child
            .stdout
            .take()
            .ok_or_else(|| std::io::Error::other("stdout"))?
            .take(129)
            .read_to_end(&mut response)?;
        Ok(())
    };
    let written = transfer();
    let status = child.wait()?;
    written?;
    if !status.success() || response.len() > 128 {
        return Err("unavailable study".into());
    }
    let text = std::str::from_utf8(&response)?;
    let prefix = format!("{{\"assignment\":\"{assignment}\",\"ate\":");
    let number = text
        .strip_prefix(&prefix)
        .and_then(|s| s.strip_suffix("}\n"))
        .ok_or("unexpected assignment or extra result")?;
    let value = serde_json::from_str::<f64>(number)?;
    let reference = if assignment == "linked" {
        1.0 / 18.0
    } else {
        -1.0 / 18.0
    };
    if !value.is_finite() || (value - reference).abs() > 1e-10 {
        return Err("conditional effect disagrees with the register".into());
    }
    Ok(value)
}
