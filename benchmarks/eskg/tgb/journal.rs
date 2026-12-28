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
    pin: Ref,
    from: i64,
    successor: Option<(i64, Ref)>,
}

#[derive(Default)]
struct Ledger {
    lines: Vec<Line>,
    payloads: BTreeMap<Ref, Event>,
}

impl Ledger {
    fn add(
        &mut self,
        event: Event,
        pin: Ref,
        from: i64,
        successor: Option<(i64, Ref)>,
    ) -> Result<()> {
        ensure!(self.payloads.insert(pin.clone(), event).is_none());
        self.lines.push(Line {
            pin,
            from,
            successor,
        });
        Ok(())
    }
}

fn revise(
    journal: &mut Journal,
    changed: &[(Event, u64)],
    ledger: &mut Ledger,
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
        ledger.add(new, added, 8, None)?;
        let old = event.pin("input", "1")?;
        retire.push(checked(Entry::plain(Edit::retire(
            old,
            event.pin("input", "2")?,
        )))?);
        let fresh = event.pin("restored", "1")?;
        restore.push(event.entry(None, fresh.clone())?);
        let corrected = event.pin("restored", "2")?;
        ledger.add(event, fresh.clone(), 16, Some((20, corrected.clone())))?;
        let backdated = Event {
            at: event.at - 1,
            ..event
        };
        ensure!(
            ledger
                .payloads
                .insert(corrected.clone(), backdated)
                .is_none()
        );
        correct.push(backdated.entry(Some(fresh), corrected)?);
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
    ledger: &Ledger,
    out: &mut impl Write,
) -> Result<()> {
    let filter =
        TimeFilter::Overlap(checked(Period::new(i64::MIN, i64::MAX))?);
    for tick in CUTS {
        let cut = journal.known_by(tick);
        for line in &ledger.lines {
            let mut expected =
                (tick >= line.from).then_some((line.from, &line.pin));
            if let Some((from, pin)) = &line.successor &&
                tick >= *from
            {
                expected = Some((*from, pin));
            }
            let stable = line.pin.stable();
            let audit = checked(journal.audit(stable, cut))?;
            let selected = checked(journal.select(stable, cut, filter))?;
            let Some((from, reference)) = expected else {
                ensure!(audit.is_none() && selected.is_none());
                continue;
            };
            let audit =
                audit.ok_or_else(|| anyhow::anyhow!("missing revision"))?;
            ensure!(
                audit.head().edit().reference() == reference &&
                    audit.known_at() == Some(from) &&
                    audit.recorded_at() == from - 1
            );
            if from == 12 {
                ensure!(
                    selected.is_none() &&
                        audit.head().edit().extent().is_none()
                );
                continue;
            }
            let row = selected
                .ok_or_else(|| anyhow::anyhow!("missing observation"))?;
            let actual = row.head().edit().reference();
            ensure!(
                actual == reference &&
                    row.known_at() == from &&
                    row.recorded_at() == from - 1
            );
            let event = ledger
                .payloads
                .get(actual)
                .ok_or_else(|| anyhow::anyhow!("missing payload"))?;
            let Some(Extent::Point(at)) = row.head().edit().extent() else {
                bail!("unexpected interval")
            };
            ensure!(micros(event.at)? == at);
            event.emit(out, tick, at)?;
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
        let mut ledger = Ledger::default();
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
                let successor = if seen.insert(event.source) && rank < affected
                {
                    changed.push((event, count + rank + 1));
                    Some((12, event.pin("input", "2")?))
                } else {
                    None
                };
                ledger.add(event, pin, 5, successor)?;
            }
        }
        publish(&mut journal, entries, 5)?;
        revise(&mut journal, &changed, &mut ledger)?;
        export(&journal, &ledger, &mut out)?;
        first = end;
    }
    ensure!(seen.len() == keys.len() && input.read(&mut [0])? == 0);
    out.flush()?;
    Ok(())
}

#[test]
fn same_instant_substitution_is_rejected() -> Result<()> {
    let event = Event {
        at: 11,
        ordinal: 1,
        source: 2,
        target: 3,
        relation: 4,
    };
    let mut journal = checked(Journal::new("fixture", "block"))?;
    let pin = event.pin("input", "1")?;
    let substituted = event.pin("input", "other")?;
    publish(
        &mut journal,
        vec![event.entry(None, substituted.clone())?],
        5,
    )?;
    let mut ledger = Ledger::default();
    ledger.add(event, pin, 5, None)?;
    ledger.payloads.insert(
        substituted,
        Event {
            target: 999,
            ..event
        },
    );
    let mut output = Vec::new();
    ensure!(export(&journal, &ledger, &mut output).is_err());
    ensure!(output.is_empty());
    Ok(())
}
