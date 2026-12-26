//! Local offline benchmark over numeric fixture inputs only.
#![forbid(unsafe_code)]
use eskg_associative::{
    Channel, Hit, Link, Profile, Relation, Signal, Status, recall,
};
use eskg_core::{
    Cancellation, Error, Extent, Key, Kind, Record, Ref, Snapshot,
};
use std::io::{self, BufRead};

struct Active;
impl Cancellation for Active {
    fn cancelled(&self) -> bool {
        false
    }
}
fn id(kind: Kind, key: &str) -> Result<Ref, Error> {
    Ref::new("bench", "fixture", kind, key, "1")
}
fn solve(line: &str) -> Result<(), Error> {
    let mut fields = line.split_whitespace();
    let mut number = || {
        fields
            .next()
            .and_then(|v| v.parse::<usize>().ok())
            .ok_or(Error::InvalidTuple)
    };
    let count = if std::env::args().nth(1).as_deref() == Some("retail") {
        24u32
    } else {
        10u32
    };
    let mut docs = vec![];
    for i in 0..count {
        docs.push(Record {
            reference: id(Kind::Passage, &format!("p{i:02}"))?,
            extent: Extent::Point(0),
        });
    }
    let view = Snapshot::new(
        "bench",
        Key::new("fixture")?,
        Key::new("v1")?,
        1,
        1,
        docs,
        vec![id(Kind::Selector, "all")?],
    )?;
    let at = |i: usize| {
        view.records()
            .get(i)
            .map(|d| &d.reference)
            .ok_or(Error::Denied)
    };
    let mut hits = vec![];
    for rank in 0..count {
        hits.push(Hit {
            target: at(number()?)?,
            signal: Signal::Distance(f64::from(rank)),
        });
    }
    let mut links = vec![];
    for ordinal in 0..number()? {
        let a = at(number()?)?;
        let b = at(number()?)?;
        for (from, to) in [(a, b), (b, a)] {
            links.push(Link {
                from,
                to,
                evidence: a,
                ordinal: u32::try_from(ordinal).map_err(|_| Error::Budget)?,
                channel: Relation::Mention,
                weight: 1.,
            });
        }
    }
    if fields.next().is_some() {
        return Err(Error::InvalidTuple);
    }
    let result = recall(
        &view,
        &links,
        &[Channel {
            hits: &hits,
            coefficient: 1.,
            cap: count,
            offset: 1.,
        }],
        &id(Kind::Run, "cold")?,
        Profile {
            restart: 0.15,
            tolerance: 1e-11,
            iterations: 200,
            approximate: false,
            max_items: 25_000,
            max_work: 5_000_000,
            coefficients: [1.; 4],
        },
        &Active,
    )?;
    if result.status != Status::Empirical {
        return Err(Error::Budget);
    }
    for doc in view.records() {
        print!(
            "{} ",
            result
                .score(&doc.reference)
                .ok_or(Error::Unavailable)?
                .value()
        );
    }
    println!();
    Ok(())
}
fn main() -> Result<(), Error> {
    for line in io::stdin().lock().lines() {
        solve(&line.map_err(|_| Error::Unavailable)?)?;
    }
    Ok(())
}
