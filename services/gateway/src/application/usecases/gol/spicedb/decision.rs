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

/// Only static labels and a presence bit may cross the diagnostics boundary.
#[derive(Debug, PartialEq, Eq)]
pub(super) struct CheckSignal {
    pub consistency: &'static str,
    pub permission: &'static str,
    pub permissionship: &'static str,
    pub checked_at_present: bool,
    pub snapshot_match: &'static str,
}

fn permission_label(permission: &str) -> &'static str {
    match permission {
        "read" => "read",
        "write" => "write",
        "execute" => "execute",
        "transfer" => "transfer",
        "describe" => "describe",
        _ => "other",
    }
}

/// Report anomalies in the wire response, independently of admission policy.
pub(super) fn check_signal(
    request: &CheckPermissionRequest,
    response: &CheckPermissionResponse,
) -> Option<CheckSignal> {
    use consistency::Requirement;

    let checked = response
        .checked_at
        .as_ref()
        .filter(|value| !value.token.is_empty());
    let permissionship =
        Permissionship::try_from(response.permissionship).ok();
    let requirement = request
        .consistency
        .as_ref()
        .and_then(|wire| wire.requirement.as_ref());
    let (consistency, snapshot_match) = match requirement {
        Some(Requirement::AtExactSnapshot(expected)) => {
            let comparison = match checked {
                None => "missing",
                Some(actual) if expected.token == actual.token => "equal",
                Some(_) => "different",
            };
            ("at_exact_snapshot", comparison)
        },
        Some(Requirement::AtLeastAsFresh(_)) => {
            ("at_least_as_fresh", "not_applicable")
        },
        Some(Requirement::FullyConsistent(true)) => {
            ("fully_consistent", "not_applicable")
        },
        _ => ("other", "not_applicable"),
    };
    // A revision probe needs a usable token even when no grant exists.
    let probe =
        matches!(requirement, Some(Requirement::FullyConsistent(true))) &&
            request.resource.as_ref().is_some_and(|resource| {
                resource.object_id == "__gol_snapshot"
            }) &&
            permissionship
                .is_some_and(|value| value != Permissionship::Unspecified);
    if checked.is_some_and(|value| value.token.len() <= 4096) &&
        snapshot_match != "different" &&
        (probe || permissionship == Some(Permissionship::HasPermission))
    {
        return None;
    }
    Some(CheckSignal {
        consistency,
        permission: permission_label(&request.permission),
        permissionship: match permissionship {
            Some(Permissionship::HasPermission) => "has_permission",
            Some(Permissionship::NoPermission) => "no_permission",
            Some(Permissionship::ConditionalPermission) => {
                "conditional_permission"
            },
            Some(Permissionship::Unspecified) => "unspecified",
            None => "unknown",
        },
        checked_at_present: checked.is_some(),
        snapshot_match,
    })
}

#[cfg(test)]
mod tests {
    use loth::spicedb::pb::authzed::api::v1::{
        Consistency as WireConsistency, ObjectReference, ZedToken,
    };

    use super::*;

    fn response(
        permission: Permissionship,
        token: &str,
    ) -> CheckPermissionResponse {
        CheckPermissionResponse {
            permissionship: permission as i32,
            checked_at: Some(ZedToken {
                token: token.into(),
            }),
            ..Default::default()
        }
    }

    #[tokio::test]
    async fn mixed_revisions_never_seed_a_cached_grant() {
        let snapshot = ReadSnapshot::default();
        let request = CheckPermissionRequest {
            resource: Some(ObjectReference {
                object_type: "record".into(),
                object_id: "r".into(),
            }),
            consistency: Some(WireConsistency {
                requirement: Some(consistency::Requirement::AtExactSnapshot(
                    ZedToken { token: "A".into() },
                )),
            }),
            ..Default::default()
        };
        let exact = Consistency::AtExactSnapshot("A".into());
        for token in ["B", "A"] {
            let outcome = snapshot
                .check(request.clone(), &exact, |_| async {
                    Some(response(Permissionship::HasPermission, token))
                })
                .await;
            if token == "B" {
                assert!(matches!(outcome, PermissionOutcome::Unavailable));
            } else {
                assert!(
                    matches!(outcome, PermissionOutcome::Allow(revision) if revision == exact)
                );
            }
        }
        let other = Consistency::AtExactSnapshot("B".into());
        assert!(matches!(
            snapshot.check(request, &other, |_| async { None }).await,
            PermissionOutcome::Unavailable
        ));
    }

    #[tokio::test]
    async fn repeated_schema_checks_share_only_one_exact_open() {
        let request = CheckPermissionRequest {
            resource: Some(ObjectReference {
                object_type: "record".into(),
                object_id: "__schema".into(),
            }),
            permission: "describe".into(),
            consistency: Some(WireConsistency {
                requirement: Some(consistency::Requirement::AtExactSnapshot(
                    ZedToken { token: "A".into() },
                )),
            }),
            ..Default::default()
        };
        let exact = Consistency::AtExactSnapshot("A".into());
        let open = ReadSnapshot::default();
        for index in 0..32 {
            let outcome = open
                .check(request.clone(), &exact, |_| async {
                    assert_eq!(index, 0);
                    Some(response(Permissionship::HasPermission, "A"))
                })
                .await;
            assert!(
                matches!(outcome, PermissionOutcome::Allow(revision) if revision == exact)
            );
        }
        let other = CheckPermissionRequest {
            permission: "transfer".into(),
            ..request.clone()
        };
        for (snapshot, rpc) in
            [(&open, other), (&ReadSnapshot::default(), request)]
        {
            let outcome = snapshot
                .check(rpc, &exact, |_| async {
                    Some(response(Permissionship::NoPermission, "A"))
                })
                .await;
            assert!(matches!(outcome, PermissionOutcome::Deny));
        }
    }

    #[test]
    fn exact_response_exposes_only_bounded_evidence() {
        let request = CheckPermissionRequest {
            permission: "private-name".into(),
            consistency: Some(WireConsistency {
                requirement: Some(consistency::Requirement::AtExactSnapshot(
                    ZedToken {
                        token: "private-token".into(),
                    },
                )),
            }),
            ..Default::default()
        };
        let grant = response(Permissionship::HasPermission, "private-token");
        assert_eq!(check_signal(&request, &grant), None);
        for (result, code, present, comparison) in [
            (
                response(Permissionship::NoPermission, "private-token"),
                "no_permission",
                true,
                "equal",
            ),
            (
                response(Permissionship::HasPermission, "other-token"),
                "has_permission",
                true,
                "different",
            ),
            (
                response(Permissionship::ConditionalPermission, ""),
                "conditional_permission",
                false,
                "missing",
            ),
            (
                CheckPermissionResponse::default(),
                "unspecified",
                false,
                "missing",
            ),
        ] {
            assert_eq!(
                check_signal(&request, &result),
                Some(CheckSignal {
                    consistency: "at_exact_snapshot",
                    permission: "other",
                    permissionship: code,
                    checked_at_present: present,
                    snapshot_match: comparison,
                })
            );
        }
    }

    #[test]
    fn extension_permissions_share_a_bounded_telemetry_label() {
        for permission in ["mailbox_owner", "mailbox_owner_transfer", "custom"]
        {
            assert_eq!(super::permission_label(permission), "other");
        }
        for permission in ["read", "write", "execute", "describe", "transfer"]
        {
            assert_eq!(super::permission_label(permission), permission);
        }
    }

    #[test]
    fn ignore_expected_snapshot_probe_denials_only() {
        let mut request = CheckPermissionRequest {
            permission: "write".into(),
            consistency: Some(WireConsistency {
                requirement: Some(consistency::Requirement::FullyConsistent(
                    true,
                )),
            }),
            ..Default::default()
        };
        let denied = response(Permissionship::NoPermission, "private-token");
        assert_eq!(
            check_signal(&request, &denied),
            Some(CheckSignal {
                consistency: "fully_consistent",
                permission: "write",
                permissionship: "no_permission",
                checked_at_present: true,
                snapshot_match: "not_applicable",
            })
        );
        request.resource = Some(ObjectReference {
            object_id: "__gol_snapshot".into(),
            ..Default::default()
        });
        assert_eq!(check_signal(&request, &denied), None);
        assert!(
            check_signal(&request, &CheckPermissionResponse::default())
                .is_some()
        );
    }
}
