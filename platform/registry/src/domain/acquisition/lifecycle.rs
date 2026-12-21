//! Legal transitions and generation fencing.

use std::collections::BTreeMap;

use anyhow::{Context, Result, bail, ensure};

use super::{Source, SourceAction, SourceChange, SourceState, Sources, slug};
use crate::domain::identity::valid_revision;

const MAX_IDENTITIES: usize = 512;
const MAX_LIVE: usize = 32;

#[derive(Debug)]
pub(crate) enum SourceError {
    Conflict,
    Quota,
    Transition,
    Unknown,
}

impl std::fmt::Display for SourceError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(match self {
            Self::Conflict => "Tenant revision changed",
            Self::Quota => "Source quota exceeded",
            Self::Transition => "Invalid source transition",
            Self::Unknown => "Unknown source",
        })
    }
}

impl std::error::Error for SourceError {}

impl Sources {
    pub(crate) fn verify(&self) -> Result<()> {
        ensure!(
            valid_revision(&self.revision) &&
                self.items.len() <= MAX_IDENTITIES &&
                self.items.iter().filter(|item| item.live()).count() <=
                    MAX_LIVE &&
                self.items.is_sorted_by(|left, right| left.id < right.id),
            "Invalid source snapshot"
        );
        for source in &self.items {
            ensure!(
                slug(&source.id) &&
                    source.version > 0 &&
                    valid_author(&source.owner),
                "Invalid source generation"
            );
            source.spec.validate()?;
        }
        Ok(())
    }
}

pub(super) fn valid_author(author: &str) -> bool {
    (1..=256).contains(&author.len()) &&
        author.trim() == author &&
        !author.chars().any(char::is_control)
}

fn transition(
    state: SourceState,
    action: SourceAction,
) -> Result<SourceState> {
    use SourceAction::{Activate, Delete, Revoke, Suspend, Update, Validate};
    use SourceState::{Active, Deleted, Draft, Revoked, Suspended, Validated};
    Ok(match (state, action) {
        (Draft | Validated | Suspended, Update) => Draft,
        (Draft, Validate) => Validated,
        (Validated | Suspended, Activate) => Active,
        (Active, Suspend) => Suspended,
        (Draft | Validated | Active | Suspended, Revoke) => Revoked,
        (Revoked, Delete) => Deleted,
        _ => bail!(SourceError::Transition),
    })
}

impl SourceChange {
    pub(crate) fn apply(
        self,
        sources: &BTreeMap<String, Source>,
        author: &str,
    ) -> Result<Source> {
        ensure!(
            slug(&self.id) && valid_author(author),
            "Invalid acquisition identity"
        );
        let replacement =
            matches!(self.action, SourceAction::Create | SourceAction::Update);
        ensure!(
            replacement == self.spec.is_some(),
            "Invalid source replacement"
        );
        if let Some(spec) = self.spec.as_ref() {
            spec.validate()?;
        }
        let Some(previous) = sources.get(&self.id) else {
            ensure!(self.action == SourceAction::Create, SourceError::Unknown);
            ensure!(
                sources.len() < MAX_IDENTITIES &&
                    sources.values().filter(|source| source.live()).count() <
                        MAX_LIVE,
                SourceError::Quota
            );
            return Ok(Source {
                id: self.id,
                state: SourceState::Draft,
                version: 1,
                owner: author.to_owned(),
                spec: self.spec.context("Missing source specification")?,
            });
        };
        let state = transition(previous.state, self.action)?;
        let version = previous
            .version
            .checked_add(1)
            .context("Source version exhausted")?;
        let (owner, spec) = if let Some(spec) = self.spec {
            (author.to_owned(), spec)
        } else {
            (previous.owner.clone(), previous.spec.clone())
        };
        Ok(Source {
            id: self.id,
            version,
            owner,
            state,
            spec,
        })
    }
}

impl Source {
    fn live(&self) -> bool {
        !matches!(self.state, SourceState::Revoked | SourceState::Deleted)
    }
}
