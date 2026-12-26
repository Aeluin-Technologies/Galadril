//! Private session retrieval process with a mandatory source-denial check.
#![forbid(unsafe_code)]
use eskg_associative::{
    Channel, Hit, Index, Link, Profile, Relation, Segment, Signal, Status,
    recall,
};
use eskg_core::{
    Cancellation, Error, Extent, Key, Kind, Record, Ref, Snapshot,
};
use std::collections::BTreeMap;
use std::io::{self, BufRead};

struct Active;
impl Cancellation for Active {
    fn cancelled(&self) -> bool {
        false
    }
}
fn id(kind: Kind, name: &str) -> Result<Ref, Error> {
    Ref::new("bench", "session", kind, name, "1")
}

fn tokens(line: &str) -> Result<Vec<Key>, Error> {
    line.to_lowercase()
        .split(|c: char| !c.is_alphanumeric())
        .filter(|t| (2..=64).contains(&t.len()))
        .map(Key::new)
        .collect()
}
fn freq(tokens: &[Key]) -> BTreeMap<&Key, u32> {
    let mut counts = BTreeMap::new();
    for token in tokens {
        *counts.entry(token).or_default() += 1;
    }
    counts
}
fn vector(
    counts: &BTreeMap<&Key, u32>,
    df: &BTreeMap<&Key, u32>,
    n: u32,
) -> Vec<f64> {
    let mut v = vec![0.; 1024];
    for (term, tf) in counts {
        let hash =
            term.as_str().bytes().fold(14695981039346656037u64, |h, b| {
                (h ^ u64::from(b)).wrapping_mul(1099511628211)
            });
        let idf = 1.
            + ((1. + f64::from(n))
                / (1. + f64::from(df.get(term).copied().unwrap_or(0))))
            .ln();
        if let Some(bucket) = v.get_mut((hash % 1024) as usize) {
            *bucket += if hash >> 63 == 0 { 1. } else { -1. }
                * (1. + f64::from(*tf).ln())
                * idf;
        }
    }
    let norm = v.iter().map(|x| x * x).sum::<f64>().sqrt();
    if norm > 0. {
        for x in &mut v {
            *x /= norm;
        }
    }
    v
}
fn emit<'a>(ids: impl Iterator<Item = &'a Ref>) {
    let out = ids.take(5).map(|id| id.key()).collect::<Vec<_>>().join(" ");
    println!("{out}");
}
fn main() -> Result<(), Error> {
    match std::fs::File::open(std::env::args_os().nth(1).ok_or(Error::Scope)?)
    {
        Err(e) if e.kind() == io::ErrorKind::PermissionDenied => {
            println!("DENIED")
        },
        _ => return Err(Error::Scope),
    }
    let stdin = io::stdin();
    let mut lines = stdin.lock().lines();
    let mut next = || {
        lines
            .next()
            .ok_or(Error::Unavailable)?
            .map_err(|_| Error::InvalidTuple)
    };
    let n = next()?.parse::<u32>().map_err(|_| Error::InvalidTuple)?;
    if !(1..=128).contains(&n) {
        return Err(Error::Budget);
    }
    let mut docs = vec![];
    let mut words = vec![];
    for i in 0..n {
        docs.push(Record {
            reference: id(Kind::Passage, &format!("{i:03}"))?,
            extent: Extent::Point(i64::from(i)),
        });
        words.push(tokens(&next()?)?);
    }
    let graph = Snapshot::new(
        "bench",
        Key::new("session")?,
        Key::new("v1")?,
        1,
        1,
        docs,
        vec![id(Kind::Selector, "all")?],
    )?;
    let counts = words.iter().map(|w| freq(w)).collect::<Vec<_>>();
    let mut df = BTreeMap::new();
    for row in &counts {
        for term in row.keys() {
            *df.entry(*term).or_default() += 1;
        }
    }
    let vectors = counts.iter().map(|c| vector(c, &df, n)).collect::<Vec<_>>();
    let segments = graph
        .records()
        .iter()
        .zip(&words)
        .zip(&vectors)
        .map(|((r, w), v)| Segment {
            id: &r.reference,
            tokens: w,
            vector: v,
        })
        .collect::<Vec<_>>();
    let index = Index::build(&graph, &segments, 1024, 150_000, &Active)?;
    let mut links = vec![];
    for source in &segments {
        let mut related = segments
            .iter()
            .filter(|s| s.id != source.id)
            .map(|s| {
                let score = source
                    .vector
                    .iter()
                    .zip(s.vector)
                    .map(|(a, b)| a * b)
                    .sum::<f64>();
                (s.id, score)
            })
            .filter(|(_, sim)| *sim > 0.)
            .collect::<Vec<_>>();
        related.sort_by(|a, b| b.1.total_cmp(&a.1).then(a.0.cmp(b.0)));
        for (ordinal, (to, weight)) in related.into_iter().take(3).enumerate()
        {
            links.push(Link {
                from: source.id,
                to,
                evidence: source.id,
                ordinal: u32::try_from(ordinal).map_err(|_| Error::Budget)?,
                channel: Relation::Similarity,
                weight,
            });
        }
    }
    let q = tokens(&next()?)?;
    let mut lex = index.lexical(&q, 1.2, 0.75, &Active)?;
    let mut dense = index.distances(&vector(&freq(&q), &df, n), &Active)?;
    let order = |s: Signal| match s {
        Signal::Bm25(x) => -x,
        Signal::Distance(x) => x,
        _ => 0.,
    };
    for hits in [&mut lex, &mut dense] {
        hits.sort_by(|a, b| {
            order(a.signal)
                .total_cmp(&order(b.signal))
                .then(a.target.cmp(b.target))
        });
    }
    emit(segments.iter().rev().map(|d| d.id));
    emit(lex.iter().map(|h| h.target));
    emit(dense.iter().map(|h| h.target));
    let channels =
        [lex.as_slice(), dense.as_slice()].map(|hits: &[Hit<'_>]| Channel {
            hits,
            coefficient: 1.,
            cap: 10,
            offset: 1.,
        });
    for arcs in [&[][..], links.as_slice()] {
        let result = recall(
            &graph,
            arcs,
            &channels,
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
        emit(
            result
                .passages()
                .filter(|(_, mass)| mass.value() > 0.)
                .map(|(r, _)| r),
        );
    }
    Ok(())
}
