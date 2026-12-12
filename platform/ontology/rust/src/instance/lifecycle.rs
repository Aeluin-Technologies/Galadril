//! Permitted replacements, migrations and terminal retirement.

use super::{Instance, valid_instance_id};
use crate::validation::Error;

/// Checks lifecycle and revision against the previous locked row. Migrations
/// preserve logical identity and require a distinct compiled generation.
/// Retirement freezes the full last body. Key and incoming-link checks belong
/// to the transaction, which must also validate the next body and both pins.
///
/// # Errors
///
/// Rejects a stale revision, implicit migration, changed scope, malformed pin,
/// unsupported state change or resurrection.
pub fn transition(
    previous: Option<&Instance>,
    next: &Instance,
    migrate: bool,
) -> Result<(), Error> {
    next.definition.target()?;
    if !valid_instance_id(&next.instance_id) ||
        [
            &next.tenant_id,
            &next.workspace_id,
            &next.installation_id,
            &next.actor_id,
        ]
        .iter()
        .any(|id| id.trim().is_empty())
    {
        return Err(Error::Invalid);
    }
    let Some(prior) = previous else {
        return if !migrate && next.revision == 1 && next.state == "active" {
            Ok(())
        } else {
            Err(Error::Violation)
        };
    };
    if prior.state != "active" ||
        prior.revision == 0 ||
        prior.revision.checked_add(1) != Some(next.revision) ||
        prior.tenant_id != next.tenant_id ||
        prior.workspace_id != next.workspace_id ||
        prior.installation_id != next.installation_id ||
        prior.instance_id != next.instance_id
    {
        return Err(Error::Violation);
    }
    let old = &prior.definition;
    let new = &next.definition;
    if migrate {
        if next.state != "active" ||
            old.generation == new.generation ||
            old.symbol != new.symbol ||
            old.kind != new.kind ||
            old.ontology_id != new.ontology_id
        {
            return Err(Error::Violation);
        }
    } else if old != new ||
        !(next.state == "active" ||
            (next.state == "retired" && prior.body == next.body))
    {
        return Err(Error::Violation);
    }
    Ok(())
}
