use std::time::{Duration, Instant};

use eskg_core::{Cancellation, Error, Kind, Snapshot};

use super::Session;

pub(super) const DIM: usize = 1024;
pub(super) const ITEMS: usize = 150_000;
pub(super) const SLOT: usize = DIM + 1;
const FRAME: usize = 1 << 24;
const BYTES: usize = 1 << 28;
pub(super) const TOKENS: usize = 1 << 25;

/// Private reservation counters, excluding allocator overhead.
#[derive(Clone, Copy, Debug)]
pub struct BlockStats {
    /// Source vectors retained together.
    pub tile: usize,
    /// Number of unordered pairs.
    pub pairs: usize,
    /// Conservative high-water reservation for logical index items.
    pub peak_items: usize,
    /// Upper bound including statistics and query scoring.
    pub passes: usize,
    /// Cumulative reserved replay bytes.
    pub bytes: usize,
    /// Cumulative reserved token occurrences.
    pub tokens: usize,
    frame: usize,
}

pub(super) struct Deadline<'a> {
    caller: &'a dyn Cancellation,
    start: Instant,
}
impl<'a> Deadline<'a> {
    pub fn new(caller: &'a dyn Cancellation) -> Self {
        Self {
            caller,
            start: Instant::now(),
        }
    }
}
impl Cancellation for Deadline<'_> {
    fn cancelled(&self) -> bool {
        self.caller.cancelled() ||
            self.start.elapsed() >= Duration::from_secs(30)
    }
}

fn line(text: &str) -> Result<usize, Error> {
    if text.len() >= 1 << 20 || text.contains(['\n', '\r']) {
        return Err(Error::Budget);
    }
    let folded = text
        .chars()
        .flat_map(char::to_lowercase)
        .map(char::len_utf8)
        .sum::<usize>();
    if text.len() + folded + 1 > 1 << 20 {
        return Err(Error::Budget);
    }
    Ok(text.len() + 1)
}

pub(super) fn validate(
    graph: &Snapshot,
    docs: &[Session<'_>],
    tile: usize,
) -> Result<usize, Error> {
    let n = docs.len();
    if !(1..=512).contains(&n) || !(1..=127).contains(&tile) {
        return Err(Error::Budget);
    }
    if graph.selectors().len() != 1 || graph.records().len() != n {
        return Err(Error::Scope);
    }
    let mut bytes = n.to_string().len() + 1;
    for (record, doc) in graph.records().iter().zip(docs) {
        if doc.id.kind() != Kind::Passage || &record.reference != doc.id {
            return Err(Error::Scope);
        }
        bytes = bytes
            .checked_add(line(doc.text)?)
            .filter(|b| *b < FRAME)
            .ok_or(Error::Budget)?;
    }
    Ok(bytes)
}

impl BlockStats {
    pub(super) fn reserve(
        n: usize,
        requested: usize,
        frame: usize,
        terms: usize,
        total: usize,
    ) -> Result<Self, Error> {
        let available = ITEMS.checked_sub(terms).ok_or(Error::Budget)?;
        let tile = requested.min(n).min((available / SLOT).saturating_sub(1));
        if tile == 0 {
            return Err(Error::Budget);
        }
        let passes = n.div_ceil(tile) + 2;
        let bytes = passes.checked_mul(frame).ok_or(Error::Budget)?;
        let tokens = passes.checked_mul(total).ok_or(Error::Budget)?;
        let pairs = n * (n - 1) / 2;
        if passes > 32 ||
            bytes >= BYTES ||
            tokens > TOKENS ||
            pairs * DIM > 1 << 27
        {
            return Err(Error::Budget);
        }
        Ok(Self {
            tile,
            pairs,
            peak_items: terms + (tile + 1) * SLOT,
            passes,
            bytes,
            tokens,
            frame,
        })
    }

    pub(super) fn query_limit(
        &mut self,
        text: &str,
        terms: usize,
    ) -> Result<usize, Error> {
        let additional = line(text)?;
        self.bytes += additional;
        if self.frame + additional > FRAME || self.bytes > BYTES {
            return Err(Error::Budget);
        }
        Ok((ITEMS - terms - 2 * SLOT).min(TOKENS - self.tokens))
    }
}

#[cfg(test)]
mod tests;
