use eskg_core::{Cancellation, Error};

use super::features::Corpus;
use super::limits::{BlockStats, DIM};
use crate::domain::walk::check;
use crate::{Link, Relation};

#[derive(Default)]
struct Row(Vec<(usize, f64)>);

impl Row {
    fn offer(&mut self, neighbor: usize, weight: f64) {
        let index = self.0.partition_point(|(id, score)| {
            *score > weight || (*score == weight && *id < neighbor)
        });
        if index < 3 {
            self.0.truncate(2);
            self.0.insert(index, (neighbor, weight));
        }
    }
}

fn pair(
    rows: &mut [Row],
    left: usize,
    right: usize,
    a: &[f64],
    b: &[f64],
) -> Result<(), Error> {
    let weight = a.iter().zip(b).map(|(x, y)| x * y).sum::<f64>();
    if !weight.is_finite() {
        return Err(Error::InvalidTuple);
    }
    if weight > 0. {
        rows.get_mut(left)
            .ok_or(Error::Conflict)?
            .offer(right, weight);
        rows.get_mut(right)
            .ok_or(Error::Conflict)?
            .offer(left, weight);
    }
    Ok(())
}

pub(super) fn neighbors<'a>(
    corpus: &Corpus<'a>,
    stats: BlockStats,
    cancel: &dyn Cancellation,
) -> Result<Vec<Link<'a>>, Error> {
    let n = corpus.docs.len();
    let mut rows: Vec<_> = (0..n).map(|_| Row::default()).collect();
    let mut tile = vec![vec![0.; DIM]; stats.tile];
    let mut scratch = vec![0.; DIM];
    let mut pairs = 0;
    for start in (0..n).step_by(stats.tile) {
        let end = n.min(start + stats.tile);
        tile.truncate(end - start);
        for (i, v) in (start..end).zip(&mut tile) {
            corpus.replay(i, v, cancel)?;
        }
        for (i, v) in (start..end).zip(&tile) {
            check(cancel)?;
            for (j, w) in (start..end).zip(&tile).skip(i - start + 1) {
                pair(&mut rows, i, j, v, w)?;
                pairs += 1;
            }
        }
        for j in end..n {
            corpus.replay(j, &mut scratch, cancel)?;
            for (i, v) in (start..end).zip(&tile) {
                pair(&mut rows, i, j, v, &scratch)?;
                pairs += 1;
            }
        }
    }
    if pairs != stats.pairs {
        return Err(Error::Conflict);
    }
    let mut links = Vec::new();
    for (doc, row) in corpus.docs.iter().zip(rows) {
        for (ordinal, (index, weight)) in (0..).zip(row.0) {
            let to = corpus.docs.get(index).ok_or(Error::Conflict)?.id;
            links.push(Link {
                from: doc.id,
                to,
                evidence: doc.id,
                ordinal,
                channel: Relation::Similarity,
                weight,
            });
        }
    }
    check(cancel)?;
    Ok(links)
}

#[cfg(test)]
mod tests;
