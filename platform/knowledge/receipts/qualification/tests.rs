//! Synthetic framing and occurrence controls. No operational inputs.

use std::error::Error;

use sha2::{Digest, Sha256};
use study_receipts::{Evidence, Occurrence};

use super::check;

type Failure = Box<dyn Error>;

const PLAN: &[u8] = br#"{"version":1}"#;
const ARCHIVE: &[u8] = b"{\"effect\":0.00100}\n";

fn frame(fields: &[&[u8]]) -> Result<Vec<u8>, Failure> {
    let mut packet = Vec::new();
    for field in fields {
        packet.extend(u32::try_from(field.len())?.to_be_bytes());
        packet.extend_from_slice(field);
    }
    Ok(packet)
}

fn sample(
    rows: u64,
    offset: u64,
) -> Result<(Vec<u8>, Vec<Occurrence>), Failure> {
    let mut source = b"amarth.scalar.roster.v1\0".to_vec();
    let mut ids = Vec::new();
    for row in 0..rows {
        let payload = format!(
            r#"["state:e{row}:E2E_OBSERVATION","node","2026-01-01T00:00:{row:02}+00:00","E2E_OBSERVATION",{{"x":1.0,"y":2.0,"z":0.0}}]"#
        );
        let length = u64::try_from(payload.len())?.to_be_bytes();
        source.extend(length);
        source.extend(payload.as_bytes());
        ids.push(
            Sha256::new()
                .chain_update(b"vision.scalar.occurrence.v1\0")
                .chain_update((row + offset).to_be_bytes())
                .chain_update(length)
                .chain_update(payload.as_bytes())
                .finalize()
                .into(),
        );
    }
    Ok((source, ids))
}

#[test]
fn emits_only_the_exact_library_document() -> Result<(), Failure> {
    let (source, ids) = sample(30, 0)?;
    let document = Evidence {
        source: &source,
        plan: PLAN,
        archive: ARCHIVE,
        roster: &ids,
        selection: &ids,
    }
    .canonical()
    .map_err(|_| "invalid control document")?;
    let sequence = ids.concat();
    let input = frame(&[&source, PLAN, ARCHIVE, &sequence, &sequence])?;
    assert!(check(input.as_slice())? == document);
    Ok(())
}

#[test]
fn reject_valid_general_receipts_outside_the_vision_profile()
-> Result<(), Failure> {
    let (source, ids) = sample(30, 0)?;
    let sequence = ids.concat();
    let reversed = ids.iter().rev().copied().collect::<Vec<_>>().concat();
    let (_, shifted) = sample(30, 1)?;
    let first = ids.first().ok_or("missing fixture")?;
    for (roster, selection) in [
        (&sequence, &reversed),
        (&reversed, &reversed),
        (&sequence, &first.to_vec()),
        (&shifted.concat(), &shifted.concat()),
    ] {
        let input = frame(&[&source, PLAN, ARCHIVE, roster, selection])?;
        assert!(check(input.as_slice()).is_err());
    }
    for count in [29, 31] {
        let (other, roster) = sample(count, 0)?;
        let bytes = roster.concat();
        let input = frame(&[&other, PLAN, ARCHIVE, &bytes, &bytes])?;
        assert!(check(input.as_slice()).is_err());
    }
    Ok(())
}

#[test]
fn reject_truncation_residuals_and_oversized_lengths() -> Result<(), Failure> {
    let (source, ids) = sample(30, 0)?;
    let sequence = ids.concat();
    let mut input = frame(&[&source, PLAN, ARCHIVE, &sequence, &sequence])?;
    input.push(0);
    assert!(check(input.as_slice()).is_err());
    input.truncate(input.len().saturating_sub(2));
    assert!(check(input.as_slice()).is_err());
    for bytes in [0_u32, 1_048_577, u32::MAX] {
        assert!(check(bytes.to_be_bytes().as_slice()).is_err());
    }
    for empty in [
        frame(&[&source, b"", ARCHIVE, &sequence, &sequence])?,
        frame(&[&source, PLAN, b"", &sequence, &sequence])?,
    ] {
        assert!(check(empty.as_slice()).is_err());
    }
    Ok(())
}

#[test]
fn reject_mutated_source_even_if_both_sequences_agree() -> Result<(), Failure>
{
    let (mut source, ids) = sample(30, 0)?;
    let sequence = ids.concat();
    let invalid = |raw: &[u8]| -> Result<(), Failure> {
        let input = frame(&[raw, PLAN, ARCHIVE, &sequence, &sequence])?;
        assert!(check(input.as_slice()).is_err());
        Ok(())
    };
    source.push(0);
    invalid(&source)?;
    source.truncate(source.len().saturating_sub(1));
    *source.last_mut().ok_or("missing payload")? = b' ';
    invalid(&source)?;
    let mut overflow = b"amarth.scalar.roster.v1\0".to_vec();
    overflow.extend(u64::MAX.to_be_bytes());
    invalid(&overflow)?;
    invalid(b"unsupported")?;
    Ok(())
}

#[test]
fn enforce_caps_before_consuming_declared_bodies() -> Result<(), Failure> {
    let (source, ids) = sample(30, 0)?;
    let bytes = ids.concat();
    let largest = vec![b' '; 1_048_576];
    let packet = frame(&[&source, &largest, &largest, &bytes, &bytes])?;
    assert!(check(packet.as_slice()).is_ok());
    for (prefix, invalid) in [
        (Vec::new(), 1_048_577_u32),
        (frame(&[&source])?, 1_048_577),
        (frame(&[&source, PLAN])?, 1_048_577),
        (frame(&[&source, PLAN, ARCHIVE])?, 961),
        (frame(&[&source, PLAN, ARCHIVE, &bytes])?, 959),
    ] {
        let mut packet = prefix;
        packet.extend(invalid.to_be_bytes());
        packet.extend(b"unread");
        let mut rest = packet.as_slice();
        assert!(check(&mut rest).is_err());
        assert_eq!(rest, b"unread");
    }
    Ok(())
}

#[test]
fn reject_zero_size_even_with_a_matching_ordinal_commitment()
-> Result<(), Failure> {
    let mut source = b"amarth.scalar.roster.v1\0".to_vec();
    let mut bytes = Vec::new();
    for row in 0_u64..30 {
        source.extend([0; 8]);
        bytes.extend(
            Sha256::new()
                .chain_update(b"vision.scalar.occurrence.v1\0")
                .chain_update(row.to_be_bytes())
                .chain_update([0; 8])
                .finalize(),
        );
    }
    let packet = frame(&[&source, PLAN, ARCHIVE, &bytes, &bytes])?;
    assert!(check(packet.as_slice()).is_err());
    Ok(())
}
