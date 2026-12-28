//! Private Madrid row history control. Payloads are held by exact Ref outside
//! Journal.
#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use std::io::{self, BufRead, BufReader, BufWriter, Write};
use std::time::Instant;

use anyhow::{Result, anyhow, ensure};
use eskg_core::{
    Edit, Entry, Error, Extent, Journal, Kind, Period, Ref, TimeFilter,
};

type Rows = BTreeMap<String, String>;
type Payloads = BTreeMap<Ref, String>;

fn checked<T>(value: Result<T, Error>) -> Result<T> {
    value.map_err(|error| {
        anyhow!("Madrid journal rejected operation: {error:?}")
    })
}

fn pin(key: &str, version: &str) -> Result<Ref> {
    checked(Ref::new("fixture", "madrid", Kind::State, key, version))
}

fn read_inputs(input: impl BufRead) -> Result<(Rows, Rows)> {
    let (mut before, mut after) = (Rows::new(), Rows::new());
    for line in input.lines() {
        let line = line?;
        ensure!(line.len() < 65_536);
        let (tag, row) = line
            .split_once('\t')
            .ok_or_else(|| anyhow!("missing cut"))?;
        let (key, body) =
            row.split_once('\t').ok_or_else(|| anyhow!("missing row"))?;
        ensure!(!body.is_empty() && !body.contains('\t'));
        let rows = match tag {
            "0" => &mut before,
            "1" => &mut after,
            _ => anyhow::bail!("unexpected cut"),
        };
        ensure!(
            rows.len() < 50_000 &&
                rows.insert(key.to_owned(), body.to_owned()).is_none()
        );
    }
    ensure!(!before.is_empty());
    Ok((before, after))
}

fn edits(
    before: &Rows,
    after: &Rows,
    version: &str,
    payloads: &mut Payloads,
) -> Result<Vec<Entry>> {
    let mut batch = Vec::new();
    for (key, body) in after {
        if before.get(key) == Some(body) {
            continue;
        }
        let predecessor = before
            .contains_key(key)
            .then(|| pin(key, "v1"))
            .transpose()?;
        let reference = pin(key, version)?;
        ensure!(payloads.insert(reference.clone(), body.clone()).is_none());
        let edit = Edit::write(predecessor, reference, Extent::Point(1));
        batch.push(checked(Entry::plain(edit))?);
    }
    for key in before.keys().filter(|key| !after.contains_key(*key)) {
        let edit = Edit::retire(pin(key, "v1")?, pin(key, version)?);
        batch.push(checked(Entry::plain(edit))?);
    }
    Ok(batch)
}

fn record(
    journal: &mut Journal,
    entries: Vec<Entry>,
    at: i64,
) -> Result<Vec<u64>> {
    let mut cuts = Vec::new();
    let mut iter = entries.into_iter();
    while iter.len() != 0 {
        cuts.push(checked(
            journal.record(at, iter.by_ref().take(4096).collect()),
        )?);
    }
    Ok(cuts)
}

fn publish(journal: &mut Journal, cuts: &[u64], at: i64) -> Result<()> {
    for &cut in cuts {
        checked(journal.publish(cut, at))?;
    }
    Ok(())
}

fn export(
    journal: &Journal,
    keys: &BTreeSet<&str>,
    payloads: &Payloads,
    tick: i64,
    phase: &str,
    mut output: impl Write,
) -> Result<()> {
    let cut = journal.known_by(tick);
    let valid = TimeFilter::Overlap(checked(Period::new(0, 2))?);
    for &key in keys {
        let address = pin(key, "v1")?;
        let audit = checked(journal.audit(address.stable(), cut))?;
        let found = checked(journal.select(address.stable(), cut, valid))?;
        let Some(row) = audit else {
            ensure!(found.is_none());
            continue;
        };
        let edit = row.head().edit();
        let actual = edit.reference();
        ensure!(actual.stable() == address.stable());
        ensure!(checked(journal.issuance(actual))? == row.head().commit());
        let known =
            row.known_at().ok_or_else(|| anyhow!("unpublished head"))?;
        let prior = edit.expected();
        if let Some(old) = prior {
            ensure!(old == &address);
        }
        let body = if let Some(live) = found {
            ensure!(live.head() == row.head() && live.known_at() == known);
            ensure!(
                live.recorded_at() == row.recorded_at() &&
                    edit.extent() == Some(Extent::Point(1))
            );
            payloads
                .get(actual)
                .ok_or_else(|| anyhow!("missing payload"))?
                .as_str()
        } else {
            ensure!(
                prior.is_some() &&
                    edit.extent().is_none() &&
                    !payloads.contains_key(actual)
            );
            "-"
        };
        writeln!(
            output,
            "{phase}\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{body}",
            actual.tenant(),
            actual.issuer(),
            actual.key(),
            actual.revision(),
            prior.map_or("-", Ref::revision),
            row.recorded_at(),
            known
        )?;
    }
    Ok(())
}

fn main() -> Result<()> {
    let (before, after) = read_inputs(BufReader::new(io::stdin().lock()))?;
    let keys = before
        .keys()
        .chain(after.keys())
        .map(String::as_str)
        .collect();
    let mut output = BufWriter::new(io::stdout().lock());
    let mut journal = checked(Journal::new("fixture", "madrid"))?;
    let mut payloads = Payloads::new();
    let initial = edits(&Rows::new(), &before, "v1", &mut payloads)?;
    let delta = edits(&before, &after, "v2", &mut payloads)?;
    let start = Instant::now();
    let first = record(&mut journal, initial, 9)?;
    publish(&mut journal, &first, 10)?;
    let initial_ns = start.elapsed().as_nanos();
    let base = journal.known_by(10);
    let start = Instant::now();
    let pending = record(&mut journal, delta, 19)?;
    let record_ns = start.elapsed().as_nanos();
    ensure!(journal.known_by(20) == base);
    export(&journal, &keys, &payloads, 20, "pending", &mut output)?;
    let start = Instant::now();
    publish(&mut journal, &pending, 20)?;
    let publish_ns = start.elapsed().as_nanos();
    ensure!(journal.known_by(19) == base);
    ensure!(journal.known_by(20) == base + u64::try_from(pending.len())?);
    export(&journal, &keys, &payloads, 10, "past", &mut output)?;
    export(&journal, &keys, &payloads, 20, "current", &mut output)?;
    writeln!(
        output,
        "timing\t{initial_ns}\t{record_ns}\t{publish_ns}\t{}",
        pending.len()
    )?;
    output.flush()?;
    Ok(())
}
