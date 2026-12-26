//! Private checkpoints over retained immutable line metadata.
use super::{History, RevisionHead};
use crate::domain::invariants::{full_window, window_start};
use crate::{Error, Ref};

#[derive(Debug)]
pub(super) struct Anchor {
    length: usize,
    head: Ref,
    commit: u64,
}

impl History {
    /// Return a bounded structural replay ending at the exact head of a closed
    /// cut. Reinclude the last verified row. Tombstones remain visible here.
    /// This trusted-owner operation neither authorizes a read nor proves
    /// custody.
    ///
    /// # Errors
    /// Rejects foreign or stale heads, unverified gaps, cuts behind the
    /// current anchor and windows larger than 16 rows.
    pub fn replay(
        &self,
        expected: &Ref,
        cut: u64,
    ) -> Result<&[RevisionHead], Error> {
        let prefix = self.prefix(expected.stable(), cut)?;
        let anchor = self.anchors.get(expected.stable());
        window(prefix, anchor, expected)
    }

    /// Advance the structural index exclusively after verifying a full window.
    /// No committed data, timestamps, admission decisions or receipts change.
    ///
    /// # Errors
    /// Rejects any replay failure and partial or repeated windows.
    pub fn checkpoint(
        &mut self,
        expected: &Ref,
        cut: u64,
    ) -> Result<(), Error> {
        let line = expected.stable();
        let prefix = self.prefix(line, cut)?;
        let rows = window(prefix, self.anchors.get(line), expected)?;
        if !full_window(rows.len()) {
            return Err(Error::Conflict);
        }
        let anchor = Anchor {
            length: prefix.len(),
            head: expected.clone(),
            commit: rows.last().ok_or(Error::Unavailable)?.commit(),
        };
        self.anchors.insert(line.clone(), anchor);
        Ok(())
    }

    /// Return the complete current active prefix for independent custody
    /// validation. Structural checkpoints never shorten this interval.
    /// No selector, receipt or authority is verified here.
    ///
    /// # Errors
    /// Rejects a foreign, missing, retired or stale head and any prefix above
    /// 16.
    pub fn bounded_prefix(
        &self,
        expected: &Ref,
    ) -> Result<&[RevisionHead], Error> {
        let prefix = self.prefix(expected.stable(), self.cut())?;
        let rows = window(prefix, None, expected)?;
        if rows.last().is_none_or(|row| row.edit().extent().is_none()) {
            return Err(Error::Unavailable);
        }
        Ok(rows)
    }
}

fn window<'a>(
    prefix: &'a [RevisionHead],
    anchor: Option<&Anchor>,
    expected: &Ref,
) -> Result<&'a [RevisionHead], Error> {
    let verified = anchor.map_or(0, |a| a.length);
    if verified > prefix.len() ||
        prefix
            .last()
            .is_none_or(|r| r.edit().reference() != expected)
    {
        return Err(Error::Unavailable);
    }
    let start = window_start(verified, prefix.len()).ok_or(Error::Budget)?;
    let rows = prefix.get(start..).ok_or(Error::Unavailable)?;
    let (first, suffix) = rows.split_first().ok_or(Error::Unavailable)?;
    let anchored = match anchor {
        None => first.edit().expected().is_none(),
        Some(a) => {
            a.length > 0 &&
                first.commit() == a.commit &&
                first.edit().reference() == &a.head
        },
    };
    if !anchored ||
        first.commit() == 0 ||
        first.edit().reference().stable() != expected.stable()
    {
        return Err(Error::InvalidLineage);
    }
    let mut prior = first;
    for row in suffix {
        if row.commit() <= prior.commit() ||
            prior.edit().extent().is_none() ||
            row.edit().reference().stable() != expected.stable() ||
            row.edit().expected() != Some(prior.edit().reference())
        {
            return Err(Error::InvalidLineage);
        }
        prior = row;
    }
    Ok(rows)
}
