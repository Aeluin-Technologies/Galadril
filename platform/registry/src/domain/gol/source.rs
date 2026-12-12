//! Draft lifecycle rules for tenant-authored and installed GOL packages.

use anyhow::{Result, ensure};

use super::GolPackageOrigin;
use crate::domain::identity::valid_revision;
use crate::domain::state::GolSourceRecord;

pub(crate) enum GolSourceSave {
    Reuse,
    Commit {
        display_name: String,
        package_source_digest: Option<String>,
    },
}

/// Decides whether a source save can reuse or replace the current draft.
///
/// Package retries can reuse matching source before checking the revision.
/// A package upgrade requires an untouched installed base from the same
/// plugin. Tenant edits retain the original installation provenance.
///
/// # Errors
///
/// Returns an error for a fenced draft, a stale or missing revision, or an
/// upgrade that would replace customized sources.
pub(crate) fn plan_source_save(
    current: Option<&GolSourceRecord>,
    origin: Option<&GolPackageOrigin>,
    source_digest: &str,
    display_name: &str,
    expected_revision: Option<&str>,
    head_revision: &str,
) -> Result<GolSourceSave> {
    ensure!(
        current.is_none_or(|record| record.deletion_base.is_none()),
        "ontology deletion is pending"
    );
    if let (Some(origin), Some(record)) = (origin, current) &&
        record.origin.as_ref() == Some(origin) &&
        record.source_digest == source_digest
    {
        return Ok(GolSourceSave::Reuse);
    }

    if let Some(expected) = expected_revision {
        ensure!(
            valid_revision(expected) && expected == head_revision,
            "registry revision changed"
        );
        ensure!(current.is_some(), "ontology unavailable");
    } else {
        ensure!(
            current.is_none(),
            "expected revision is required for existing ontology"
        );
    }

    let (display_name, package_source_digest) = match (origin, current) {
        (Some(origin), Some(record)) => {
            ensure!(
                record.origin.as_ref().is_some_and(|previous| {
                    previous.plugin_id == origin.plugin_id &&
                        previous != origin
                }) && record.package_source_digest.as_ref() ==
                    Some(&record.source_digest),
                "installed GOL sources differ from the selected plugin package"
            );
            (record.display_name.clone(), Some(source_digest.to_owned()))
        },
        (Some(_), None) => {
            (display_name.to_owned(), Some(source_digest.to_owned()))
        },
        (None, record) => (
            display_name.to_owned(),
            record.and_then(|record| record.package_source_digest.clone()),
        ),
    };
    Ok(GolSourceSave::Commit {
        display_name,
        package_source_digest,
    })
}
