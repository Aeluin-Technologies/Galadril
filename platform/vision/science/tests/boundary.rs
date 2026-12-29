//! Isolate scientific refusals from the existing controlled host decision.
//! Every positive control uses the recovered historical trial. Nothing is
//! written, re-signed or released by these checks.

use anyhow::{Result, ensure};
use eskg_postgres::{
    Action, Authority, Command, Guard, Receipt, Rights, Stage, State,
};
use eskg_science::{Dossier, Verified};

use super::{Host, key};

pub(super) fn verify(
    host: &Host,
    historical: &Dossier,
    correction: &Dossier,
    original: &Command,
    recovered: Receipt,
) -> Result<()> {
    let owner = Verified::new(host, historical);
    let read = Action::ReadCurrent(recovered.head);
    let actions = [
        ("record", Action::Record),
        ("activate", Action::Activate(&recovered.result)),
        ("historical", Action::Read),
        ("current", read),
    ];
    for (_, action) in actions {
        owner.admit(original, action)?;
    }

    // Only the named field changes. The same deterministic host admits
    // both versions, so a failed host check cannot satisfy a refusal.
    let reject = |field: &str, changed: &Command| -> Result<()> {
        for (name, action) in actions {
            host.admit(changed, action)?;
            ensure!(
                owner.admit(changed, action).is_err(),
                "accepted substituted {field} during {name}"
            );
        }
        Ok(())
    };
    let mut changed = original.clone();
    changed.scope.tenant = key("debug_tenant")?;
    reject("tenant", &changed)?;
    changed.scope.tenant.clone_from(&original.scope.tenant);
    changed.scope.purpose = key("pipeline_dispatch")?;
    reject("purpose", &changed)?;
    changed.scope.purpose.clone_from(&original.scope.purpose);
    changed.scope.destination = key("kafka")?;
    reject("destination", &changed)?;
    changed
        .scope
        .destination
        .clone_from(&original.scope.destination);
    changed.scope.operation = key("certify.v2")?;
    reject("operation", &changed)?;
    changed
        .scope
        .operation
        .clone_from(&original.scope.operation);
    changed.business = key(correction.run())?;
    reject("business", &changed)?;
    changed.business.clone_from(&original.business);
    changed.cut = correction.cut();
    reject("cut", &changed)?;
    changed.cut = original.cut;
    changed.payload.clone_from(correction.manifest());
    reject("manifest", &changed)?;

    let mut substituted = recovered.clone();
    substituted.result = correction.candidate(recovered.result.produced_at);
    let activate = Action::Activate(&substituted.result);
    host.admit(original, activate)?;
    ensure!(owner.admit(original, activate).is_err());

    // A read may pass admission before the actual row becomes visible.
    // Check historical and current rights against the observed result.
    let admitted = owner.admit(original, read)?;
    let control = host.admit(original, read)?;
    let intact = State::Active(recovered);
    let wrong = State::Active(substituted);
    for rights in [Rights::Historical, Rights::Current] {
        let accepts = |guard: &dyn Guard, state: &State| {
            guard.check(rights, Stage::Commit, original, read, Some(state))
        };
        ensure!(accepts(&control, &wrong));
        ensure!(accepts(&admitted, &intact));
        ensure!(!accepts(&admitted, &wrong));
    }
    Ok(())
}
