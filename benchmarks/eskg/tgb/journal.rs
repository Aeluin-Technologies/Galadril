//! Private integration control for verified chronological TGB spools.
//! Independent ordinal partitions bound memory. No global publication is
//! implied.
#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use std::io::{self, BufReader, BufWriter, Read, Write};

use anyhow::{Result, bail, ensure};
use eskg_core::{
    Edit, Entry, Error, Extent, Journal, Kind, Period, Ref, TimeFilter,
};

const CUTS: [i64; 5] = [5, 8, 12, 16, 20];
const BLOCK: u64 = 4096;

fn checked<T>(value: Result<T, Error>) -> Result<T> {
    value.map_err(|_| anyhow::anyhow!("journal refused a fixture transition"))
}

fn word(input: &mut impl Read) -> Result<u64> {
    let mut bytes = [0; 8];
    input.read_exact(&mut bytes)?;
    Ok(u64::from_be_bytes(bytes))
}

fn micros(seconds: i64) -> Result<i64> {
    seconds
        .checked_mul(1_000_000)
        .ok_or_else(|| anyhow::anyhow!("timestamp outside profile"))
}

#[derive(Clone, Copy)]
struct Event {
    at: i64,
    ordinal: u64,
    source: u64,
    target: u64,
    relation: u64,
}

impl Event {
    fn read(
        input: &mut impl Read,
        expected: u64,
        previous: i64,
    ) -> Result<Self> {
        let at = i64::try_from(word(input)?)?;
        let ordinal = word(input)?;
        ensure!(at >= previous && ordinal == expected, "foreign occurrence");
        Ok(Self {
            at,
            ordinal,
            source: word(input)?,
            target: word(input)?,
            relation: word(input)?,
        })
    }

    fn pin(self, line: &str, version: &str) -> Result<Ref> {
        let key = format!("{line}-{}", self.ordinal);
        checked(Ref::new("fixture", "tgb", Kind::Observation, &key, version))
    }

    fn entry(self, old: Option<Ref>, pin: Ref) -> Result<Entry> {
        let edit = Edit::write(old, pin, Extent::Point(micros(self.at)?));
        checked(Entry::undated(edit, "source-clock-unreported"))
    }

    fn emit(self, out: &mut impl Write, tick: i64, valid: i64) -> Result<()> {
        ensure!(valid % 1_000_000 == 0);
        out.write_all(&tick.to_be_bytes())?;
        out.write_all(&(valid / 1_000_000).to_be_bytes())?;
        for value in [self.ordinal, self.source, self.target, self.relation] {
            out.write_all(&value.to_be_bytes())?;
        }
        Ok(())
    }
}

fn publish(
    journal: &mut Journal,
    entries: Vec<Entry>,
    tick: i64,
) -> Result<()> {
    let cut = checked(journal.record(tick - 1, entries))?;
    ensure!(journal.known_by(tick) < cut);
    checked(journal.publish(cut, tick))?;
    ensure!(journal.known_by(tick) == cut);
    Ok(())
}

struct Line {
    event: Event,
    pin: Ref,
}

fn revise(
    journal: &mut Journal,
    changed: &[(Event, u64)],
    lines: &mut Vec<Line>,
) -> Result<()> {
    if changed.is_empty() {
        return Ok(());
    }
    let mut insert = Vec::new();
    let mut retire = Vec::new();
    let mut restore = Vec::new();
    let mut correct = Vec::new();
    for &(event, ordinal) in changed {
        let new = Event { ordinal, ..event };
        let added = new.pin("input", "1")?;
        insert.push(new.entry(None, added.clone())?);
        lines.push(Line {
            event: new,
            pin: added,
        });
        let old = event.pin("input", "1")?;
        retire.push(checked(Entry::plain(Edit::retire(
            old,
            event.pin("input", "2")?,
        )))?);
        let fresh = event.pin("restored", "1")?;
        restore.push(event.entry(None, fresh.clone())?);
        lines.push(Line {
            event,
            pin: fresh.clone(),
        });
        let backdated = Event {
            at: event.at - 1,
            ..event
        };
        correct
            .push(backdated.entry(Some(fresh), event.pin("restored", "2")?)?);
    }
    for (tick, batch) in
        [(8, insert), (12, retire), (16, restore), (20, correct)]
    {
        publish(journal, batch, tick)?;
    }
    Ok(())
}

fn export(
    journal: &Journal,
    lines: &[Line],
    out: &mut impl Write,
) -> Result<()> {
    let filter =
        TimeFilter::Overlap(checked(Period::new(i64::MIN, i64::MAX))?);
    for tick in CUTS {
        let cut = journal.known_by(tick);
        for line in lines {
            let Some(row) =
                checked(journal.select(line.pin.stable(), cut, filter))?
            else {
                continue;
            };
            let Some(Extent::Point(at)) = row.head().edit().extent() else {
                bail!("unexpected interval")
            };
            ensure!(
                row.known_at() <= tick && row.recorded_at() < row.known_at()
            );
            line.event.emit(out, tick, at)?;
        }
    }
    Ok(())
}

fn main() -> Result<()> {
    let mut input = BufReader::new(io::stdin().lock());
    let mut out = BufWriter::new(io::stdout().lock());
    let count = word(&mut input)?;
    let selected = word(&mut input)?;
    let affected = word(&mut input)?;
    ensure!((1..=20_000_000).contains(&count));
    ensure!((1..=1024).contains(&selected) && affected <= selected);
    let mut keys = BTreeMap::new();
    for rank in 0..selected {
        ensure!(keys.insert(word(&mut input)?, rank).is_none());
    }
    let mut seen = BTreeSet::new();
    let mut previous = 0;
    let mut matched = 0;
    let mut first = 1;
    while first <= count {
        let mut entries = Vec::new();
        let mut lines = Vec::new();
        let mut changed = Vec::new();
        let mut journal =
            checked(Journal::new("fixture", &format!("block-{first}")))?;
        let end = (first + BLOCK).min(count + 1);
        for ordinal in first..end {
            let event = Event::read(&mut input, ordinal, previous)?;
            previous = event.at;
            let pin = event.pin("input", "1")?;
            entries.push(event.entry(None, pin.clone())?);
            if let Some(&rank) = keys.get(&event.source) {
                matched += 1;
                ensure!(matched <= 1_000_000);
                lines.push(Line { event, pin });
                if seen.insert(event.source) && rank < affected {
                    changed.push((event, count + rank + 1));
                }
            }
        }
        publish(&mut journal, entries, 5)?;
        revise(&mut journal, &changed, &mut lines)?;
        export(&journal, &lines, &mut out)?;
        first = end;
    }
    ensure!(seen.len() == keys.len() && input.read(&mut [0])? == 0);
    out.flush()?;
    Ok(())
}
