//! One isolated matched retrieval attempt over authorized ordinal passages.
#![forbid(unsafe_code)]

use std::io::{self, BufRead, Write};

use eskg_associative::{
    Channel, Hit, Index, Link, Profile, Relation, Segment, Signal, Status,
    recall,
};
use eskg_core::{
    Cancellation, Error, Extent, Key, Kind, Record, Ref, Snapshot,
};

#[cfg(test)]
mod tests;
mod wire;

#[derive(Clone, Copy, PartialEq, Eq)]
enum Arm {
    Bm25,
    Walk,
    Seeds,
}

struct Active;
impl Cancellation for Active {
    fn cancelled(&self) -> bool {
        false
    }
}

fn id(kind: Kind, key: &str) -> Result<Ref, Error> {
    Ref::new("bench", "session", kind, key, "1")
}

fn graph(n: usize) -> Result<Snapshot, Error> {
    let docs = (0..n)
        .map(|i| {
            Ok(Record {
                reference: id(Kind::Passage, &format!("{i:03}"))?,
                extent: Extent::Point(
                    i64::try_from(i).map_err(|_| Error::Budget)?,
                ),
            })
        })
        .collect::<Result<Vec<_>, Error>>()?;
    Snapshot::new(
        "bench",
        Key::new("session")?,
        Key::new("v1")?,
        1,
        1,
        docs,
        vec![id(Kind::Selector, "all")?],
    )
}

fn links<'a>(segments: &[Segment<'a>]) -> Result<Vec<Link<'a>>, Error> {
    let mut links = Vec::new();
    for source in segments {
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
        related
            .sort_unstable_by(|a, b| b.1.total_cmp(&a.1).then(a.0.cmp(b.0)));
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
    Ok(links)
}

fn ordinal(id: &Ref) -> Result<usize, Error> {
    id.key().parse().map_err(|_| Error::InvalidTuple)
}

fn lexical(hits: &[Hit<'_>]) -> Result<Vec<usize>, Error> {
    let mut ordered = Vec::with_capacity(hits.len());
    for hit in hits {
        let Signal::Bm25(score) = hit.signal else {
            return Err(Error::Conflict);
        };
        ordered.push((score, ordinal(hit.target)?));
    }
    ordered.sort_unstable_by(|a, b| b.0.total_cmp(&a.0).then(a.1.cmp(&b.1)));
    Ok(ordered.into_iter().map(|(_, i)| i).collect())
}

fn rank(
    graph: &Snapshot,
    edges: &[Link<'_>],
    words: &[Hit<'_>],
    distances: &[Hit<'_>],
) -> Result<Vec<usize>, Error> {
    let channels = [words, distances].map(|hits| Channel {
        hits,
        coefficient: 1.,
        cap: 10,
        offset: 1.,
    });
    let result = recall(
        graph,
        edges,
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
    result
        .passages()
        .filter(|(_, mass)| mass.value() > 0.)
        .map(|(r, _)| ordinal(r))
        .collect()
}

fn retrieve(
    mut input: impl BufRead,
    arm: Arm,
    seal: impl FnOnce() -> Result<(), Error>,
) -> Result<Vec<usize>, Error> {
    let corpus = wire::Corpus::read(&mut input, arm)?;
    let snapshot = graph(corpus.rows.len())?;
    let docs = snapshot
        .records()
        .iter()
        .zip(&corpus.rows)
        .map(|(r, row)| Segment {
            id: &r.reference,
            tokens: &row.tokens,
            vector: &row.vector,
        })
        .collect::<Vec<_>>();
    let index = Index::build(
        &snapshot,
        &docs,
        corpus.dimensions,
        wire::LIMIT,
        &Active,
    )?;
    let edges = if arm == Arm::Walk {
        links(&docs)?
    } else {
        Vec::new()
    };
    seal()?;
    let query = wire::query(&mut input, arm)?;
    let words = index.lexical(&query.tokens, 1.2, 0.75, &Active)?;
    if arm == Arm::Bm25 {
        return lexical(&words);
    }
    rank(
        &snapshot,
        &edges,
        &words,
        &index.distances(&query.vector, &Active)?,
    )
}

fn send(line: &str) -> Result<(), Error> {
    let mut stdout = io::stdout().lock();
    writeln!(stdout, "{line}")
        .and_then(|()| stdout.flush())
        .map_err(|_| Error::Unavailable)
}

fn main() -> Result<(), Error> {
    let mut args = std::env::args_os().skip(1);
    let source = args.next().ok_or(Error::Scope)?;
    let grader = args.next().ok_or(Error::Scope)?;
    let sibling = args.next().ok_or(Error::Scope)?;
    let arm = match args.next().as_deref().and_then(std::ffi::OsStr::to_str) {
        Some("bm25") => Arm::Bm25,
        Some("walk") => Arm::Walk,
        Some("seeds") => Arm::Seeds,
        _ => return Err(Error::InvalidTuple),
    };
    if args.next().is_some() ||
        source == grader ||
        grader == sibling ||
        sibling == source
    {
        return Err(Error::Scope);
    }
    for file in [source, grader, sibling] {
        if !matches!(std::fs::File::open(file), Err(e) if e.kind()==io::ErrorKind::PermissionDenied)
        {
            return Err(Error::Scope);
        }
    }
    send("DENIED")?;
    serve(io::stdin().lock(), arm, send)
}

fn serve(
    input: impl BufRead,
    arm: Arm,
    mut output: impl FnMut(&str) -> Result<(), Error>,
) -> Result<(), Error> {
    let mut seal_failed = false;
    let ranking = match retrieve(input, arm, || {
        let sent = output("SEALED");
        seal_failed = sent.is_err();
        sent
    }) {
        Ok(value) => value,
        Err(cause) if seal_failed => return Err(cause),
        Err(_) => return output("REFUSED"),
    };
    output(
        &ranking
            .iter()
            .map(usize::to_string)
            .collect::<Vec<_>>()
            .join(" "),
    )
}
