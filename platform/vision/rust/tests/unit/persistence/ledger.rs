//! Contract tests for execution identities and bounded lease configuration.

use std::collections::HashSet;
use std::time::Duration;

use uuid::Uuid;

use crate::execution_policy::InvalidLeaseDuration;
use crate::ledger::{
    CompletedResult, ExecutionCommand, LeaseDuration, LedgerError,
    NativePreparationCapability, ResultWire, VerifiedNativeInput,
};
use crate::publication::PublicationId;

#[test]
fn verified_native_input_requires_exact_delivery_without_effect_scope()
-> Result<(), Box<dyn std::error::Error>> {
    let publication =
        PublicationId::new("tenant", "pipeline", "revision-00000000001")?;
    let command = |correlation, step, attempt| {
        ExecutionCommand::new(
            publication.clone(),
            Uuid::from_u128(1),
            Uuid::from_u128(correlation),
            step,
            attempt,
        )
    };
    let original = command(2, "native", 0)?;
    let verified = VerifiedNativeInput::from_gateway(
        &original,
        "fresh-admission",
        NativePreparationCapability::Forward,
        [7; 32],
    )?;
    verified.check(&original)?;
    assert_eq!(verified.input_digest(), &[7; 32]);
    assert_eq!(verified.capability(), "forward");
    for changed in [
        command(3, "native", 0)?,
        command(2, "other-step", 0)?,
        command(2, "native", 1)?,
        original
            .with_sink_scope("fresh-admission", &serde_json::Map::new())?,
    ] {
        assert!(matches!(
            verified.check(&changed),
            Err(LedgerError::ScopeConflict)
        ));
    }

    Ok(())
}

#[test]
fn result_wire_binds_exact_bytes_without_transient_authority()
-> Result<(), Box<dyn std::error::Error>> {
    let floating = ResultWire::new(&serde_json::from_str("{\"value\":1e0}")?)?;
    let integer = ResultWire::new(&serde_json::from_str("{\"value\":1}")?)?;
    assert_ne!(floating.digest(), integer.digest());
    assert_eq!(
        floating.decode()?,
        serde_json::from_str::<serde_json::Value>(floating.as_str())?
    );
    assert!(matches!(
        ResultWire::new(&serde_json::json!({"admission": "private"})),
        Err(LedgerError::InvalidResult)
    ));
    assert!(CompletedResult::new(integer, Some(String::new())).is_err());
    Ok(())
}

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
        Err(InvalidLeaseDuration)
    ));
    assert!(matches!(
        LeaseDuration::new(Duration::from_millis(1500)),
        Err(InvalidLeaseDuration)
    ));
    assert!(matches!(
        LeaseDuration::new(Duration::from_secs(u64::from(u32::MAX))),
        Err(InvalidLeaseDuration)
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
