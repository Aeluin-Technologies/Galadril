//! Deterministic paired comparison over preconstructed, admitted cuts.
use std::collections::BTreeMap;
use std::time::Instant;

use eskg_core::{
    Cancellation, Error, Extent, Influence, InfluenceKind, Key, Kind, Record,
    Ref, Snapshot,
};
use eskg_maintenance::{
    Cut, Dependencies, Owner, Projection, SupportGroups, Work,
};

struct Fixture;
impl Cancellation for Fixture {
    fn cancelled(&self) -> bool {
        false
    }
}
impl Owner for Fixture {
    type Output = SupportGroups;

    fn readmit(&self, _old: Option<&Cut>, next: &Cut) -> Result<(), Error> {
        if next.snapshot().scope().as_str() != "fixture" {
            return Err(Error::Scope);
        }
        Ok(())
    }

    fn evaluate(
        &self,
        work: Work<'_, Self::Output>,
    ) -> Result<Self::Output, Error> {
        work.repair_groups(self)
    }

    fn verify(&self, next: &Cut, value: &Self::Output) -> Result<(), Error> {
        let mut oracle: BTreeMap<_, Vec<_>> = BTreeMap::new();
        for row in next.snapshot().records() {
            for edge in next.dependencies().inputs(&row.reference) {
                if edge.kind == InfluenceKind::Logical {
                    oracle
                        .entry((&row.reference, edge.group))
                        .or_default()
                        .push(edge);
                }
            }
        }
        for members in oracle.values_mut() {
            members.sort_by_key(|e| (e.site, e.occurrence, &e.input));
        }
        for consumer in value.consumers() {
            for (group, members) in value.groups(consumer) {
                let expected = oracle
                    .remove(&(consumer, group))
                    .ok_or(Error::Conflict)?;
                if !members.eq(expected) {
                    return Err(Error::Conflict);
                }
            }
        }
        if !oracle.is_empty() {
            return Err(Error::Unavailable);
        }
        Ok(())
    }
}

#[derive(Clone, Copy, Debug)]
enum Stream {
    Correction,
    Withdrawal,
    Dense,
}

fn record(reference: &Ref) -> Record {
    Record {
        reference: reference.clone(),
        extent: Extent::Point(1),
    }
}

fn cut(stream: Stream, consumers: u32, step: u32) -> Result<Cut, Error> {
    let mut rows = Vec::new();
    let mut edges = Vec::new();
    let anchor =
        Ref::new("tenant", "issuer", Kind::Observation, "anchor", "1")?;
    rows.push(record(&anchor));
    for n in 0..consumers {
        let name = n.to_string();
        let target =
            Ref::new("tenant", "issuer", Kind::Assertion, &name, "1")?;
        let revision = if n == 0 || matches!(stream, Stream::Dense) {
            step
        } else {
            0
        };
        let source = Ref::new(
            "tenant",
            "issuer",
            Kind::Observation,
            &name,
            &revision.to_string(),
        )?;
        let withdrawn =
            matches!(stream, Stream::Withdrawal) && n == 0 && step % 2 == 1;
        rows.push(record(&target));
        if !withdrawn {
            rows.push(record(&source));
        }
        for group in 0..8 {
            if group == 0 && withdrawn {
                continue;
            }
            for site in 0..2 {
                let input = if group == 0 && site == 0 {
                    &source
                } else {
                    &anchor
                };
                edges.push(Influence {
                    input: input.clone(),
                    consumer: target.clone(),
                    kind: InfluenceKind::Logical,
                    site,
                    group,
                    occurrence: 0,
                });
            }
        }
    }
    let frontier = u64::from(step) + 1;
    let snapshot = Snapshot::new(
        "tenant",
        Key::new("fixture")?,
        Key::new("groups")?,
        frontier,
        frontier,
        rows,
        vec![],
    )?;
    Ok(Cut::new(snapshot, Dependencies::new(edges, [])?))
}

fn timed<T>(
    run: impl FnOnce() -> Result<T, Error>,
    samples: &mut Vec<u128>,
) -> Result<T, Error> {
    let start = Instant::now();
    let result = run()?;
    samples.push(start.elapsed().as_nanos());
    Ok(result)
}

fn percentiles(samples: &mut [u128]) -> Result<Vec<u128>, Error> {
    samples.sort_unstable();
    [50, 95, 99]
        .into_iter()
        .map(|rank| {
            let index = (samples.len() * rank)
                .div_ceil(100)
                .checked_sub(1)
                .ok_or(Error::Budget)?;
            samples.get(index).copied().ok_or(Error::Budget)
        })
        .collect()
}

#[test]
fn paired_revision_streams() -> Result<(), Error> {
    let (consumers, steps) = match option_env!("ESKG_HISTORY_PROFILE") {
        Some("large") => (1024, 100),
        None => (64, 12),
        _ => return Err(Error::InvalidTuple),
    };
    for stream in [Stream::Correction, Stream::Withdrawal, Stream::Dense] {
        let mut view =
            Projection::build(cut(stream, consumers, 0)?, &Fixture)?;
        let mut local = Vec::new();
        let mut full = Vec::new();
        for step in 1..=steps {
            let next = cut(stream, consumers, step)?;
            let baseline = cut(stream, consumers, step)?;
            let key = Key::new(&step.to_string())?;
            let update =
                || view.apply(key, next, &Fixture).map(|p| p.dirty().len());
            let cold = || Projection::build(baseline, &Fixture);
            let (dirty, rebuilt) = if step % 2 == 1 {
                (timed(update, &mut local)?, timed(cold, &mut full)?)
            } else {
                let rebuilt = timed(cold, &mut full)?;
                (timed(update, &mut local)?, rebuilt)
            };
            let expected = match stream {
                Stream::Correction => 3,
                Stream::Withdrawal => 2,
                Stream::Dense => 3 * consumers,
            };
            assert_eq!(
                dirty,
                usize::try_from(expected).map_err(|_| Error::Budget)?
            );
            assert_eq!(view.output(&Fixture)?, rebuilt.output(&Fixture)?);
        }
        println!(
            "{stream:?} consumers={consumers} pairs={steps} ns local={:?} full={:?} total_local={} total_full={}",
            percentiles(&mut local)?,
            percentiles(&mut full)?,
            local.iter().sum::<u128>(),
            full.iter().sum::<u128>()
        );
    }
    Ok(())
}
