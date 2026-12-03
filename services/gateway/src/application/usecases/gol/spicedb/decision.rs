//! Reuse confirmed SpiceDB decisions within one exact read revision.

use std::collections::HashMap;
use std::future::Future;

use galadril_ontology::authorization::{Consistency, PermissionOutcome};
use loth::spicedb::pb::authzed::api::v1::check_permission_response::Permissionship;
use loth::spicedb::pb::authzed::api::v1::{
    CheckPermissionRequest, CheckPermissionResponse, consistency,
};
use tokio::sync::Mutex;

pub(super) fn snapshot_consistency(
    response: CheckPermissionResponse,
) -> Option<Consistency> {
    let permission = Permissionship::try_from(response.permissionship).ok()?;
    (permission != Permissionship::Unspecified).then_some(())?;
    let token = response.checked_at?.token;
    (!token.is_empty() && token.len() <= 4096)
        .then(|| Consistency::AtExactSnapshot(token.into()))
}

#[derive(Default)]
pub(super) struct ReadSnapshot {
    state: Mutex<ReadState>,
}

#[derive(Default)]
struct ReadState {
    checks: HashMap<String, Vec<(CheckPermissionRequest, Permissionship)>>,
    calls: usize,
    reused: usize,
    retained: usize,
}

impl Drop for ReadSnapshot {
    fn drop(&mut self) {
        let state = self.state.get_mut();
        if state.calls != 0 {
            tracing::debug!(
                event.name = "gol.relationship.read_snapshot",
                checks = state.calls,
                reused = state.reused
            );
        }
    }
}

impl ReadSnapshot {
    pub async fn check<F: Future<Output = Option<CheckPermissionResponse>>>(
        &self,
        rpc: CheckPermissionRequest,
        required: &Consistency,
        call: impl FnOnce(CheckPermissionRequest) -> F,
    ) -> PermissionOutcome {
        let Consistency::AtExactSnapshot(revision) = required else {
            return PermissionOutcome::Unavailable;
        };
        if !matches!(
            rpc.consistency.as_ref().and_then(|wire| wire.requirement.as_ref()),
            Some(consistency::Requirement::AtExactSnapshot(token))
                if token.token == revision.as_ref()
        ) {
            return PermissionOutcome::Unavailable;
        }
        let mut state = self.state.lock().await;
        let Some(resource) = rpc.resource.as_ref() else {
            return PermissionOutcome::Unavailable;
        };
        if let Some(permission) =
            state.checks.get(&resource.object_id).and_then(|checks| {
                checks.iter().find_map(|(prior, decision)| {
                    (prior == &rpc).then_some(*decision)
                })
            })
        {
            state.reused += 1;
            return known_outcome(permission, required);
        }
        state.calls += 1;
        let Some(response) = call(rpc.clone()).await else {
            return PermissionOutcome::Unavailable;
        };
        if response
            .checked_at
            .as_ref()
            .is_none_or(|token| token.token != revision.as_ref())
        {
            return PermissionOutcome::Unavailable;
        }
        let Ok(permission) = Permissionship::try_from(response.permissionship)
        else {
            return PermissionOutcome::Unavailable;
        };
        if permission != Permissionship::Unspecified && state.retained < 4096 {
            state
                .checks
                .entry(resource.object_id.clone())
                .or_default()
                .push((rpc, permission));
            state.retained += 1;
        }
        known_outcome(permission, required)
    }
}

fn known_outcome(
    permission: Permissionship,
    required: &Consistency,
) -> PermissionOutcome {
    match permission {
        Permissionship::HasPermission => {
            PermissionOutcome::Allow(required.clone())
        },
        Permissionship::NoPermission => PermissionOutcome::Deny,
        Permissionship::ConditionalPermission => {
            PermissionOutcome::Conditional
        },
        Permissionship::Unspecified => PermissionOutcome::Unavailable,
    }
}

pub(super) fn outcome(
    response: CheckPermissionResponse,
    required: &Consistency,
) -> PermissionOutcome {
    match Permissionship::try_from(response.permissionship) {
        Ok(Permissionship::HasPermission)
            if response.checked_at.is_some_and(|token| {
                !token.token.is_empty() &&
                    match required {
                        Consistency::AtExactSnapshot(revision) => {
                            token.token == revision.as_ref()
                        },
                        _ => true,
                    }
            }) =>
        {
            PermissionOutcome::Allow(required.clone())
        },
        Ok(Permissionship::NoPermission) => PermissionOutcome::Deny,
        Ok(Permissionship::ConditionalPermission) => {
            PermissionOutcome::Conditional
        },
        _ => PermissionOutcome::Unavailable,
    }
}
