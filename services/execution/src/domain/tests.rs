//! Independent wide-integer oracle for capacity and adversarial exit
//! schedules.

use super::invariants::{allocate, releasable};

#[test]
fn bounded_grants_never_overcommit_or_wrap() {
    let boundaries = [0, 1, 2, 255, 256, u64::MAX / 2, u64::MAX - 1, u64::MAX];
    for capacity in boundaries {
        for used in boundaries {
            for request in boundaries {
                for ceiling in boundaries {
                    let ask = request.min(ceiling);
                    let fits = u128::from(used) + u128::from(ask) <=
                        u128::from(capacity);
                    assert_eq!(
                        allocate(used, capacity, request, ceiling),
                        (ask != 0 && fits).then_some(ask)
                    );
                }
            }
        }
    }
}

#[test]
fn incomplete_or_foreign_exit_evidence_never_returns_capacity() {
    for bits in 0..16 {
        assert_eq!(
            releasable(
                bits & 1 != 0,
                bits & 2 != 0,
                bits & 4 != 0,
                bits & 8 != 0
            ),
            bits == 15
        );
    }
}

use uuid::Uuid;

use super::{Budget, Ledger, Policy, Slot, Termination, Ticket};
use crate::domain::Profile;

fn budget(cpu: u64) -> Budget {
    Budget {
        cpu_millis: cpu,
        memory_bytes: 4096,
        scratch_bytes: 0,
    }
}

fn ticket(tenant: &str) -> Ticket {
    Ticket {
        id: Uuid::new_v4(),
        service: "service".into(),
        tenant: tenant.into(),
        profile: Profile::Sealed,
        artifact: [1; 32],
        authorization: [2; 32],
        input: [5; 32],
        demand: budget(700),
        expires: 500,
    }
}

#[test]
fn reservations_survive_restart_and_only_confirmed_exit_releases_the_slot()
-> anyhow::Result<()> {
    let policy = Policy {
        per_service: 2,
        per_tenant: 1,
        capacity: Budget {
            memory_bytes: 8192,
            ..budget(1500)
        },
        slots: (0..2)
            .map(|id| Slot {
                name: format!("worker-{id}"),
                service: "service".into(),
                profile: Profile::Sealed,
                artifact: [1; 32],
                budget: budget(500),
            })
            .collect(),
    };
    let mut ledger = Ledger::default();
    let a = ticket("a");
    let lease = ledger.reserve(&policy, &a, 100)?;
    let mut foreign = a.clone();
    foreign.tenant = "b".into();
    assert!(ledger.begin(&lease, &foreign, 100).is_err());
    let mut changed = a.clone();
    changed.artifact.fill(4);
    assert!(ledger.begin(&lease, &changed, 100).is_err());
    changed = a.clone();
    changed.profile = Profile::Workspace;
    assert!(ledger.begin(&lease, &changed, 100).is_err());
    changed = a.clone();
    changed.demand.cpu_millis = 1;
    assert!(ledger.begin(&lease, &changed, 100).is_err());
    changed = a.clone();
    changed.expires += 1;
    assert!(ledger.begin(&lease, &changed, 100).is_err());
    changed = a.clone();
    changed.input.fill(7);
    assert!(ledger.begin(&lease, &changed, 100).is_err());
    ledger.begin(&lease, &a, 100)?;
    assert!(ledger.begin(&lease, &a, 100).is_err());
    assert_eq!(lease.slot.budget, budget(500));
    assert!(ledger.reserve(&policy, &ticket("a"), 100).is_err());
    let b = ledger.reserve(&policy, &ticket("b"), 100)?;
    assert_ne!(lease.slot.name, b.slot.name);
    let mut recovered: Ledger =
        serde_json::from_slice(&serde_json::to_vec(&ledger)?)?;
    assert!(recovered.reserve(&policy, &ticket("c"), 100).is_err());
    assert!(
        recovered
            .finish(
                &lease,
                Termination {
                    id: b.id,
                    reaped: true,
                    empty: true,
                    disposed: true
                }
            )
            .is_err()
    );
    assert!(
        recovered
            .finish(
                &lease,
                Termination {
                    id: lease.id,
                    reaped: true,
                    empty: false,
                    disposed: true
                }
            )
            .is_err()
    );
    assert!(recovered.reserve(&policy, &ticket("c"), 100).is_err());
    recovered.finish(
        &lease,
        Termination {
            id: lease.id,
            reaped: true,
            empty: true,
            disposed: true,
        },
    )?;
    assert!(recovered.reserve(&policy, &a, 100).is_err());
    assert!(recovered.reserve(&policy, &ticket("c"), 100).is_ok());
    assert!(recovered.reserve(&policy, &a, 501).is_err());
    assert!(
        recovered
            .finish(
                &lease,
                Termination {
                    id: lease.id,
                    reaped: true,
                    empty: true,
                    disposed: true
                }
            )
            .is_err()
    );
    assert!(recovered.deny(&[a.authorization]));
    assert!(!recovered.deny(&[]));
    let restarted: Ledger =
        serde_json::from_slice(&serde_json::to_vec(&recovered)?)?;
    assert!(restarted.check_authority(&ticket("b"), 100).is_err());
    Ok(())
}

#[test]
fn profiles_have_non_interchangeable_scratch_policies() -> anyhow::Result<()> {
    for profile in ["sealed.v1", "workspace.v1", "verdict.v1"] {
        for scratch_bytes in [0, 4096] {
            let encoded = serde_json::json!({
                "name":"worker","service":"service","profile":profile,
                "artifact":vec![1;32], "budget":Budget{scratch_bytes,..budget(500)},
            });
            let slot: Slot = serde_json::from_value(encoded)?;
            assert_eq!(
                slot.validate().is_ok(),
                (profile == "workspace.v1") == (scratch_bytes > 0)
            );
        }
    }
    Ok(())
}

/// Check exact limits, including times close to integer wrap and both clocks.
#[test]
fn freshness_uses_an_exclusive_expiry_and_inclusive_horizon() {
    for now in [1, 120_001, u64::MAX - 120_001, u64::MAX] {
        for delta in [0, 1, 119_999, 120_000, 120_001] {
            let Some(expiry) = now.checked_add(delta) else {
                continue;
            };
            for watermark in [0, now, u64::MAX] {
                for revoked in [false, true] {
                    let expected = !revoked &&
                        watermark <= now &&
                        (1..=120_000).contains(&delta);
                    assert_eq!(
                        super::invariants::live(
                            revoked, watermark, now, expiry
                        ),
                        expected
                    );
                }
            }
        }
    }
}

/// The last authorized denial entry fits. The first excess is irreversible.
#[test]
fn the_complete_revocation_budget_is_available_and_never_resets() {
    for cap in [0, 1, 4096, usize::MAX] {
        for observed in [0, cap, cap.saturating_add(1)] {
            let closed = super::invariants::close_epoch(false, observed, cap);
            assert_eq!(closed, observed > cap);
            assert!(super::invariants::close_epoch(true, observed, cap));
        }
    }
}

/// Spare tenant capacity never compensates for exhausted service capacity.
#[test]
fn count_slots_are_independent_even_at_machine_limits() {
    let boundaries = [0, 1, 2, usize::MAX - 1, usize::MAX];
    for service in boundaries {
        for tenant in boundaries {
            for service_cap in boundaries {
                for tenant_cap in boundaries {
                    let expected = service
                        .checked_add(1)
                        .is_some_and(|s| s <= service_cap) &&
                        tenant
                            .checked_add(1)
                            .is_some_and(|t| t <= tenant_cap);
                    assert_eq!(
                        super::invariants::vacancy(
                            tenant,
                            tenant_cap,
                            service,
                            service_cap
                        ),
                        expected
                    );
                }
            }
        }
    }
}

/// The operator may tighten these limits within each immutable version.
#[test]
fn runtime_limits_are_closed_at_the_profile_boundary() {
    use super::{Profile, bounded_runtime};
    for (profile, wall, output) in [
        (Profile::Verdict, 10, 0),
        (Profile::Workspace, 60, 16 << 20),
        (Profile::Sealed, 120, 4 * ((1 << 20) + 1)),
    ] {
        assert!(bounded_runtime(profile, wall, output));
        assert!(bounded_runtime(profile, 1, output));
        assert!(!bounded_runtime(profile, 0, output));
        assert!(!bounded_runtime(profile, wall + 1, output));
        assert!(!bounded_runtime(profile, wall, output + 1));
        assert!(!bounded_runtime(profile, u64::MAX, usize::MAX));
        assert_eq!(
            bounded_runtime(profile, wall, 0),
            profile == Profile::Verdict
        );
    }
}
