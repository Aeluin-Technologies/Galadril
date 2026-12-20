//! Exercise real delegation, caller and response authenticators.

use anyhow::{Context, Result};
use ring::rand::{SecureRandom, SystemRandom};

use super::*;

fn fresh_key() -> Result<Key> {
    let mut secret = Zeroizing::new([0_u8; 32]);
    SystemRandom::new()
        .fill(secret.as_mut())
        .map_err(|_| anyhow::anyhow!("random source"))?;
    Ok(Key::new(&secret))
}

#[test]
fn neither_service_nor_stale_delegation_can_substitute_an_input() -> Result<()>
{
    let authority = fresh_key()?;
    let caller = fresh_key()?;
    let claim = Claim {
        service: "gateway".into(),
        tenant: "a".into(),
        profile: "verdict.v1".into(),
        operation_id: vec![1; 16],
        input_sha256: digest(b"data").to_vec(),
        artifact_sha256: vec![2; 32],
        authorization_sha256: vec![3; 32],
        demand: Some(Demand {
            cpu_millis: 500,
            memory_bytes: 1000,
            scratch_bytes: 0,
        }),
        expires_at_ms: 42000,
    };
    let delegation = authority.delegate(&claim);
    let request =
        caller.request(claim.clone(), delegation.clone(), b"data".to_vec());
    assert!(authenticate(&request, &authority, &caller).is_ok());
    assert!(authenticate(&request, &caller, &authority).is_err());
    let mut changed = request;
    changed.input.push(0);
    assert!(authenticate(&changed, &authority, &caller).is_err());
    for field in 0..9 {
        let mut other = claim.clone();
        match field {
            0 => other.tenant.push('b'),
            1 => other.service.push('b'),
            2 => other.artifact_sha256.fill(5),
            3 => other.input_sha256.clear(),
            4 => {
                other.demand.as_mut().context("missing demand")?.cpu_millis +=
                    1
            },
            5 => other.profile.push('x'),
            6 => other.operation_id.clear(),
            7 => other.expires_at_ms += 1,
            _ => other.authorization_sha256.clear(),
        }
        let forged =
            caller.request(other, delegation.clone(), b"data".to_vec());
        assert!(authenticate(&forged, &authority, &caller).is_err());
    }
    let mut receipt = caller.receipt(
        &claim,
        claim.demand.context("missing demand")?,
        b"ok".to_vec(),
    );
    assert!(caller.verify_receipt(&claim, &receipt).is_ok());
    for allocation in [
        Demand {
            cpu_millis: 501,
            memory_bytes: 1000,
            scratch_bytes: 0,
        },
        Demand {
            cpu_millis: 500,
            memory_bytes: 1001,
            scratch_bytes: 0,
        },
        Demand {
            cpu_millis: 500,
            memory_bytes: 1000,
            scratch_bytes: 1,
        },
        Demand {
            cpu_millis: 0,
            memory_bytes: 1000,
            scratch_bytes: 0,
        },
        Demand {
            cpu_millis: 500,
            memory_bytes: 0,
            scratch_bytes: 0,
        },
    ] {
        let over = caller.receipt(&claim, allocation, b"ok".to_vec());
        assert!(caller.verify_receipt(&claim, &over).is_err());
    }
    receipt.output.clear();
    assert!(caller.verify_receipt(&claim, &receipt).is_err());
    Ok(())
}

#[test]
fn same_key_cannot_supply_both_authorities() -> Result<()> {
    let caller = fresh_key()?;
    let claim = Claim {
        service: "gateway".into(),
        tenant: "tenant".into(),
        profile: "verdict.v1".into(),
        operation_id: vec![1; 16],
        input_sha256: digest(b"data").to_vec(),
        artifact_sha256: vec![2; 32],
        authorization_sha256: vec![3; 32],
        demand: Some(Demand {
            cpu_millis: 500,
            memory_bytes: 4096,
            scratch_bytes: 0,
        }),
        expires_at_ms: 42000,
    };
    let delegation = caller.delegate(&claim);
    let request = caller.request(claim, delegation, b"data".to_vec());
    assert!(authenticate(&request, &caller, &caller).is_err());
    Ok(())
}
