use std::time::Instant;

use eskg_associative::{Index, Segment};
use eskg_core::{Error, Extent, Key, Kind, Record, Snapshot};

use super::{Active, id, snapshot};

const COUNT: u32 = 4096;
const LIMIT: usize = 150_000;
const DIMENSIONS: usize = 8;

struct Document {
    row: Record,
    tokens: Vec<Key>,
    vector: [f64; DIMENSIONS],
}

impl Document {
    fn new(index: u32, changed: bool) -> Result<Self, Error> {
        let revision = if changed { "2" } else { "1" };
        let row = Record {
            reference: id(Kind::Passage, &format!("d{index:05}"), revision)?,
            extent: Extent::Point(i64::from(index)),
        };
        let basis = if changed { index + 113 } else { index };
        let mut tokens = Vec::with_capacity(24);
        for position in 0..24 {
            let term = (basis + position * position) % 257;
            tokens.push(Key::new(&format!("t{term}"))?);
        }
        let mut vector = [0.; DIMENSIONS];
        for (coordinate, slot) in (1..).zip(&mut vector) {
            *slot = f64::from((basis * coordinate) % 997) / 997.;
        }
        Ok(Self {
            row,
            tokens,
            vector,
        })
    }

    fn segment(&self) -> Segment<'_> {
        Segment {
            id: &self.row.reference,
            tokens: &self.tokens,
            vector: &self.vector,
        }
    }
}

fn generation(docs: &[Document], cut: u64) -> Result<Snapshot, Error> {
    snapshot(docs.iter().map(|d| d.row.clone()).collect(), cut)
}

pub(super) struct Stats {
    pub changes: usize,
    pub documents: usize,
    pub replacements: usize,
}

pub(super) fn compare(edits: usize) -> Result<Stats, Error> {
    let n = u32::try_from(edits).map_err(|_| Error::Budget)?;
    if n > COUNT / 2 {
        return Err(Error::Budget);
    }
    let before = (0..COUNT)
        .map(|i| Document::new(i, false))
        .collect::<Result<Vec<_>, _>>()?;
    let after = (n..COUNT + n)
        .map(|i| Document::new(i, i < 2 * n))
        .collect::<Result<Vec<_>, _>>()?;
    let old = generation(&before, 1)?;
    let next = generation(&after, 2)?;
    let changes = old.changes_to(&next, Key::new("batch")?)?;
    let all_before: Vec<_> = before.iter().map(Document::segment).collect();
    let all_after: Vec<_> = after.iter().map(Document::segment).collect();
    let additions: Vec<_> = all_after
        .iter()
        .take(edits)
        .chain(all_after.iter().rev().take(edits))
        .copied()
        .collect();
    let queries = [Key::new("t0")?, Key::new("t113")?, Key::new("t256")?];
    for repetition in 0..4 {
        let initial =
            Index::build(&old, &all_before, DIMENSIONS, LIMIT, &Active)?;
        let advance = || {
            let start = Instant::now();
            let index =
                initial.advance(&next, &changes, &additions, &Active)?;
            Ok::<_, Error>((index, start.elapsed().as_nanos()))
        };
        let rebuild = || {
            let start = Instant::now();
            let index =
                Index::build(&next, &all_after, DIMENSIONS, LIMIT, &Active)?;
            Ok::<_, Error>((index, start.elapsed().as_nanos()))
        };
        let ((incremental, delta_ns), (cold, rebuild_ns)) =
            if repetition % 2 == 0 {
                (advance()?, rebuild()?)
            } else {
                let rebuilt = rebuild()?;
                (advance()?, rebuilt)
            };
        assert!(
            incremental == cold,
            "generation mismatch for {edits} edits per kind"
        );
        let lexical = incremental.lexical(&queries, 1.2, 0.75, &Active)?;
        assert!(!lexical.is_empty());
        assert!(
            lexical == cold.lexical(&queries, 1.2, 0.75, &Active)?,
            "BM25 mismatch"
        );
        let vector = [0.25; DIMENSIONS];
        let exact = incremental.distances(&vector, &Active)?;
        assert_eq!(exact.len(), all_after.len());
        assert!(
            exact == cold.distances(&vector, &Active)?,
            "distance mismatch"
        );
        println!(
            "native_postings repetition={repetition} documents={COUNT} edits_per_kind={edits} delta_ns={delta_ns} rebuild_ns={rebuild_ns} replacements={} lexical_hits={} vector_hits={}",
            additions.len(),
            lexical.len(),
            exact.len()
        );
    }
    Ok(Stats {
        changes: changes.changes().len(),
        documents: all_after.len(),
        replacements: additions.len(),
    })
}
