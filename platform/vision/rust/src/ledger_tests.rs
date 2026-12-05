//! Contract tests for execution identities and bounded lease configuration.

use std::collections::HashSet;
use std::time::Duration;

use uuid::Uuid;

use crate::ledger::{ExecutionCommand, LeaseDuration, LedgerError};
use crate::publication::PublicationId;

#[test]
fn logical_keys_distinguish_tenants_and_immutable_revisions()
-> Result<(), Box<dyn std::error::Error>> {
    let mut keys = HashSet::new();
    for tenant_index in 0..8 {
        for revision_index in 0..8 {
            for step in ["step", "step/child", "étape"] {
                let revision = format!("rev-{revision_index:016}");
                let tenant = format!("tenant-{tenant_index}");
                let publication =
                    PublicationId::new(&tenant, "pipeline", &revision)?;
                let command = ExecutionCommand::new(
                    publication.clone(),
                    Uuid::from_u128(1),
                    Uuid::from_u128(2),
                    step,
                    0,
                )?;
                let retry = ExecutionCommand::new(
                    publication,
                    Uuid::from_u128(1),
                    Uuid::from_u128(2),
                    step,
                    1,
                )?;
                assert!(keys.insert(command.idempotency_key().to_owned()));
                assert_eq!(command.idempotency_key(), retry.idempotency_key());
                assert_eq!(
                    command.legacy_key(),
                    format!(
                        "{}:{tenant}/pipeline/{revision}:{step}",
                        command.command_id()
                    )
                );
            }
        }
    }

    Ok(())
}

#[test]
fn lease_duration_requires_a_positive_integer_second_in_db_range() {
    assert!(matches!(
        LeaseDuration::new(Duration::ZERO),
        Err(LedgerError::InvalidLeaseDuration)
    ));
    assert!(matches!(
        LeaseDuration::new(Duration::from_millis(1500)),
        Err(LedgerError::InvalidLeaseDuration)
    ));
    assert!(matches!(
        LeaseDuration::new(Duration::from_secs(u64::from(u32::MAX))),
        Err(LedgerError::InvalidLeaseDuration)
    ));
    assert!(LeaseDuration::new(Duration::from_secs(900)).is_ok());
}

#[test]
fn ledger_rejects_noncanonical_steps_and_out_of_range_attempts()
-> Result<(), Box<dyn std::error::Error>> {
    let publication =
        PublicationId::new("tenant", "pipeline", "revision-00000000001")?;
    for step in ["", " step", "step ", "step\0x", &"x".repeat(256)] {
        let command = ExecutionCommand::new(
            publication.clone(),
            Uuid::from_u128(1),
            Uuid::from_u128(2),
            step,
            0,
        );
        assert!(matches!(command, Err(LedgerError::InvalidCommand)));
    }

    assert!(matches!(
        ExecutionCommand::new(
            publication,
            Uuid::from_u128(1),
            Uuid::from_u128(2),
            "step",
            u32::MAX,
        ),
        Err(LedgerError::InvalidCommand)
    ));
    Ok(())
}
