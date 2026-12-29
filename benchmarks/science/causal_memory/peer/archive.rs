//! A generation publishes all corrections together. Each live assertion
//! cites an observation of a supplied row, never proof of its mechanism.

use std::collections::{BTreeMap, BTreeSet};

use eskg_core::{
    Dependency, DependencyRole, Edit, Entry, Error, Journal, Justification,
    Kind, Provenance, Ref,
};

use super::wire::{Batch, Row};
use super::{DOMAIN, TENANT, authority, binding, pin};

pub(super) struct Archive<'a> {
    pub journal: Journal,
    pub graph: Provenance,
    pub rows: BTreeMap<Ref, Row<'a>>,
    pub custody: BTreeSet<(Ref, Ref)>,
}

fn acquire(
    row: Row<'_>,
    output: Ref,
    entries: &mut Vec<Entry>,
    proofs: &mut Vec<Justification>,
) -> Result<(), Error> {
    let cut = row.generation;
    let key = format!("capture:{}:{cut}", row.key);
    let reading = pin(Kind::Observation, &key, cut)?;
    entries.push(Entry::undated(
        Edit::write(None, reading.clone(), row.tuple.extent),
        "no_capture_clock",
    )?);
    proofs.push(Justification::new(
        pin(Kind::Evidence, &key, cut)?,
        reading.clone(),
        pin(Kind::Activity, &key, cut)?,
        vec![Dependency::new(
            DependencyRole::Source,
            pin(Kind::Source, row.source, 1)?,
        )?],
    )?);
    let mut inputs =
        vec![Dependency::new(DependencyRole::Observation, reading)?];
    for control in binding::controls(row, output.clone())? {
        inputs.push(Dependency::new(DependencyRole::Control, control)?);
    }
    proofs.push(Justification::new(
        pin(Kind::Evidence, row.key, cut)?,
        output,
        pin(Kind::Activity, row.key, cut)?,
        inputs,
    )?);
    Ok(())
}

fn append(
    row: Row<'_>,
    previous: Option<Row<'_>>,
    output: Ref,
    entries: &mut Vec<Entry>,
    proofs: &mut Vec<Justification>,
) -> Result<(), Error> {
    if previous.is_none() != (row.generation == 1) ||
        previous.is_some_and(|p| p.retired)
    {
        return Err(Error::Conflict);
    }
    let prior = previous
        .map(|p| pin(Kind::Assertion, p.key, p.generation))
        .transpose()?;
    let edit = if row.retired {
        let last = previous.ok_or(Error::Conflict)?;
        if row.tuple != last.tuple || row.source == last.source {
            return Err(Error::Conflict);
        }
        Edit::retire(prior.ok_or(Error::Conflict)?, output)
    } else {
        acquire(row, output.clone(), entries, proofs)?;
        Edit::write(prior, output, row.tuple.extent)
    };
    entries.push(Entry::plain(edit)?);
    Ok(())
}

fn freeze<'a>(batch: &Batch<'a>) -> Result<Archive<'a>, Error> {
    let mut journal = Journal::new(TENANT, DOMAIN)?;
    let mut latest = BTreeMap::new();
    let mut rows = BTreeMap::new();
    let mut proofs = Vec::new();
    for generation in batch.rows.chunk_by(|a, b| a.generation == b.generation)
    {
        let cut = generation.first().ok_or(Error::Unavailable)?.generation;
        let mut entries = Vec::new();
        for &row in generation {
            let output = pin(Kind::Assertion, row.key, cut)?;
            let previous = latest.insert(row.key, row);
            append(row, previous, output.clone(), &mut entries, &mut proofs)?;
            if rows.insert(output, row).is_some() {
                return Err(Error::Conflict);
            }
        }
        let at = i64::try_from(cut).map_err(|_| Error::Budget)? * 2;
        if journal.record(at, entries)? != cut {
            return Err(Error::Conflict);
        }
        journal.publish(cut, at + 1)?;
    }
    // Validate the entire packet above. The release guard sees only the
    // selected prefix of proof occurrences, including replaced assertions.
    let mut prefix = Vec::new();
    for proof in proofs {
        if journal.issuance(proof.output())? <= batch.cut {
            prefix.push(proof);
        }
    }
    let mut custody = BTreeSet::new();
    for proof in &prefix {
        for reference in [proof.id(), proof.activity()]
            .into_iter()
            .chain(proof.inputs().iter().map(Dependency::reference))
        {
            custody.insert((proof.output().clone(), reference.clone()));
        }
    }
    Ok(Archive {
        journal,
        graph: Provenance::new(TENANT, prefix, 1024)?,
        rows,
        custody,
    })
}

/// Stage every key, including empty selections, before writing any bytes.
pub(super) fn deliver(batch: &Batch<'_>) -> Result<String, Error> {
    let archive = freeze(batch)?;
    let mut result = String::new();
    for row in batch.rows.iter().take_while(|r| r.generation == 1) {
        if let Some(selected) = authority::read(&archive, batch, row.key)? {
            let live =
                archive.rows.get(&selected).ok_or(Error::Unavailable)?;
            if live.retired ||
                live.key != row.key ||
                live.generation > batch.cut
            {
                return Err(Error::Denied);
            }
            result.push_str(live.raw);
            result.push('\n');
        }
    }
    Ok(result)
}
