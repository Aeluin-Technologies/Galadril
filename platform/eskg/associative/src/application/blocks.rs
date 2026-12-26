//! Exact private retrieval from a bounded replayable frame.
mod features;
mod limits;
mod neighbors;

use std::collections::BTreeMap;

use eskg_core::{Cancellation, Error, Key, Ref, Snapshot};
use features::{Corpus, Counts};
pub use features::{Session, SessionFeatures};
pub use limits::BlockStats;
use limits::{DIM, Deadline, SLOT};

use crate::domain::index::{bm25, euclidean, inverse_frequency};
use crate::domain::walk::check;
use crate::{Channel, Hit, Link, Profile, Recall, Signal, Status, recall};

/// One sealed history. The caller must own admission of the complete
/// universe and every derived statistic, feature and comparison. Never
/// reuse across permissions, queries or profiles.
pub struct Blocked<'a> {
    graph: &'a Snapshot,
    corpus: Corpus<'a>,
    links: Vec<Link<'a>>,
    stats: BlockStats,
    deadline: Deadline<'a>,
}

impl<'a> Blocked<'a> {
    /// Seal global statistics and all directed three-neighbor rows before
    /// reading a query. Request 1–127 source vectors. The reservation may
    /// reduce the tile to keep the 150,000-item resident ceiling.
    ///
    /// # Errors
    /// Rejects inconsistent occurrences, invalid features, cancellation or
    /// resource exhaustion. The host must enforce the outer byte and time
    /// limits before allocation, including adapter scratch.
    pub fn build(
        graph: &'a Snapshot,
        docs: &'a [Session<'a>],
        features: &'a dyn SessionFeatures,
        tile: usize,
        cancel: &'a dyn Cancellation,
    ) -> Result<Self, Error> {
        let deadline = Deadline::new(cancel);
        check(&deadline)?;
        let frame = limits::validate(graph, docs, tile)?;
        let corpus = Corpus::collect(docs, features, &deadline)?;
        let stats = BlockStats::reserve(
            docs.len(),
            tile,
            frame,
            corpus.df.len() + corpus.longest,
            corpus.total,
        )?;
        let links = neighbors::neighbors(&corpus, stats, &deadline)?;
        Ok(Self {
            graph,
            corpus,
            links,
            stats,
            deadline,
        })
    }

    /// Private frequencies over all authorized occurrences.
    pub fn frequencies(&self) -> &BTreeMap<Key, u32> {
        &self.corpus.df
    }

    /// Consume the history once, returning complete globally ordered hits.
    ///
    /// # Errors
    /// Propagates malformed input, budget, cancellation and replay errors.
    pub fn query(mut self, text: &str) -> Result<BlockSearch<'a>, Error> {
        check(&self.deadline)?;
        let corpus = &self.corpus;
        let terms = corpus.df.len() + corpus.longest;
        let limit = self.stats.query_limit(text, terms)?;
        let query =
            Counts::read(corpus.features, text, limit, &self.deadline)?;
        self.stats.tokens += query.length;
        self.stats.peak_items =
            self.stats.peak_items.max(terms + query.length + 2 * SLOT);
        let mut qv = vec![0.; DIM];
        corpus.encode(None, &query.terms, &mut qv)?;
        let mut lexical = vec![];
        let mut distances = vec![];
        let mut buffer = vec![0.; DIM];
        for (i, doc) in corpus.docs.iter().enumerate() {
            let row = corpus.replay(i, &mut buffer, &self.deadline)?;
            if let Some(score) = lexical_score(corpus, &query, &row)? {
                lexical.push((doc.id, score));
            }
            distances.push((doc.id, euclidean(&buffer, &qv)?));
        }
        lexical
            .sort_unstable_by(|(a, x), (b, y)| y.total_cmp(x).then(a.cmp(b)));
        distances
            .sort_unstable_by(|(a, x), (b, y)| x.total_cmp(y).then(a.cmp(b)));
        let lexical = lexical
            .into_iter()
            .map(|(target, x)| Hit {
                target,
                signal: Signal::Bm25(x),
            })
            .collect();
        let distances = distances
            .into_iter()
            .map(|(target, x)| Hit {
                target,
                signal: Signal::Distance(x),
            })
            .collect();
        check(&self.deadline)?;
        Ok(BlockSearch {
            graph: self.graph,
            links: self.links,
            lexical,
            distances,
            stats: self.stats,
            deadline: self.deadline,
            remaining: 3,
        })
    }
}

fn lexical_score(
    corpus: &Corpus<'_>,
    query: &Counts,
    row: &Counts,
) -> Result<Option<f64>, Error> {
    let n = f64::from(corpus.n);
    let avg =
        f64::from(u32::try_from(corpus.total).map_err(|_| Error::Budget)?) / n;
    let length =
        f64::from(u32::try_from(row.length).map_err(|_| Error::Budget)?);
    let mut score = None;
    for key in query.terms.keys() {
        if let Some(tf) = row.terms.get(key) {
            let df = *corpus.df.get(key).ok_or(Error::Conflict)?;
            score = Some(bm25(
                score.unwrap_or(0.),
                inverse_frequency(n, f64::from(df)),
                f64::from(*tf),
                length,
                avg,
                1.2,
                0.75,
            )?);
        }
    }
    Ok(score)
}

/// Private output of a single query. Both walk arms must complete before
/// the host considers any handoff. No external authority is established.
pub struct BlockSearch<'a> {
    graph: &'a Snapshot,
    links: Vec<Link<'a>>,
    lexical: Vec<Hit<'a>>,
    distances: Vec<Hit<'a>>,
    stats: BlockStats,
    deadline: Deadline<'a>,
    remaining: u8,
}

impl<'a> BlockSearch<'a> {
    /// Every retained directed similarity in canonical source and rank order.
    pub fn links(&self) -> &[Link<'a>] {
        &self.links
    }

    /// Matching occurrences by decreasing BM25 and exact address.
    pub fn lexical(&self) -> &[Hit<'a>] {
        &self.lexical
    }

    /// All occurrences by increasing Euclidean distance and exact address.
    pub fn distances(&self) -> &[Hit<'a>] {
        &self.distances
    }

    /// Private operation counters.
    pub fn stats(&self) -> BlockStats {
        self.stats
    }

    /// Evaluate the linked or seed-only arm at most once using the existing
    /// cold sparse solver. Discard both arms if either one fails.
    ///
    /// # Errors
    /// Rejects repeated arms, cancellation, invalid bindings or exhaustion.
    pub fn walk(
        &mut self,
        linked: bool,
        run: &Ref,
    ) -> Result<Recall<'a>, Error> {
        let bit = 1 << u8::from(linked);
        let remaining = std::mem::take(&mut self.remaining);
        if bit & remaining == 0 {
            return Err(Error::Conflict);
        }
        let channels =
            [self.lexical(), self.distances()].map(|hits| Channel {
                hits,
                coefficient: 1.,
                cap: 10,
                offset: 1.,
            });
        let links = if linked { self.links() } else { &[] };
        let profile = Profile {
            restart: 0.15,
            tolerance: 1e-11,
            iterations: 200,
            approximate: false,
            max_items: 25_000,
            max_work: 5_000_000,
            coefficients: [1.; 4],
        };
        let result = recall(
            self.graph,
            links,
            &channels,
            run,
            profile,
            &self.deadline,
        )?;
        if result.status != Status::Empirical {
            return Err(Error::Budget);
        }
        self.remaining = remaining & !bit;
        Ok(result)
    }
}
