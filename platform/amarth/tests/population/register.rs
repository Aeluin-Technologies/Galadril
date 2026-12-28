//! Private development host. Only outcome-blind, synthetic pair scores
//! cross into this process. No response or oracle label is accepted.
use std::collections::BTreeSet;
use std::fs::File;
use std::io::{Read, Write};

use li_core::CommitVersion;
use li_storage::ledger::population::handoff::{Archive, BLOCK_BYTES};
use li_storage::ledger::proposals::Right;
use li_storage::postcard_adapter::serialize;

use super::pair::{Booking, solve};
use super::{Test, consume_population};
use crate::amarth::journal;

const MAX_PAIRS: usize = 240;
const MAX_INPUT: u64 = 192 * MAX_PAIRS as u64;

fn parse(line: &str) -> Test<Booking<'_>> {
    let mut fields = line.split('\t');
    let input = fields.next().ok_or("missing input")?;
    let model = fields.next().ok_or("missing model")?;
    let bits = fields.next().ok_or("missing score")?.parse::<u64>()?;
    let seed = fields.next().ok_or("missing seed")?.parse::<u64>()?;
    for pin in [input, model] {
        if pin.len() != 64 ||
            !pin.bytes()
                .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase()) ||
            pin.bytes().all(|b| b == b'0')
        {
            return Err("unavailable lineage".into());
        }
    }
    let score = f64::from_bits(bits);
    if input == model ||
        fields.next().is_some() ||
        !(score > 0.0 && score < 1.0)
    {
        return Err("unavailable pair".into());
    }
    Ok(Booking {
        input,
        model,
        score,
        seed,
    })
}

fn project(row: &Booking<'_>, output: &mut Vec<u8>) -> Test {
    let owner = solve(Some(row))?;
    let store = journal(&owner)?;
    let question = &owner.reviewed.manifest.question;
    store
        .export(question, 1, CommitVersion::new(1), |view| -> Test {
            let archive = Archive::seal(view)?;
            let bytes = serialize(&view)?;
            let received = consume_population(
                &owner,
                &archive,
                bytes.chunks(BLOCK_BYTES),
                None,
            )?;
            if received.proposal() != &owner.reviewed ||
                owner.gate.revoke(Some(Right::Read)).is_ok() ||
                received.draws().len() != 128
            {
                return Err("unavailable transfer".into());
            }
            let [conditional] =
                received.proposal().report.probabilities.as_slice()
            else {
                return Err("missing marginal".into());
            };
            // At n=2 the two prior weights coincide. After removing either
            // endpoint, the one-site conditional equals the supplied odds
            // converted back to a probability, independent of other draws.
            if (conditional - row.score).abs() > 1e-10 {
                return Err("incorrect two-state conditional".into());
            }
            let mut draws = String::with_capacity(128);
            for (labels, weight) in received.draws() {
                if weight != 1.0 / 128.0 {
                    return Err("changed empirical mass".into());
                }
                draws.push(match labels {
                    [0, 0] => '1',
                    [0, 1] => '0',
                    _ => return Err("invalid partition".into()),
                });
            }
            // Every compact decision is followed by the unmodified LI
            // exchange. The receiving process reads only complete
            // successful batches.
            if bytes.len() > BLOCK_BYTES {
                return Err("oversized pair".into());
            }
            writeln!(
                output,
                "{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}",
                row.input,
                row.model,
                row.score.to_bits(),
                row.seed,
                blake3::Hash::from(view.digest),
                draws,
                bytes.len(),
                conditional
            )?;
            output.write_all(&bytes)?;
            Ok(())
        })?
        .ok_or("unavailable revision")??;
    Ok(())
}

fn batch(input: &str) -> Test<Vec<u8>> {
    if input.is_empty() ||
        input.len() > MAX_INPUT as usize ||
        !input.ends_with('\n')
    {
        return Err("invalid batch length".into());
    }
    let mut seen = BTreeSet::new();
    let mut rows = Vec::new();
    for line in input.lines() {
        let row = parse(line)?;
        if !seen.insert(row.input) || seen.len() > MAX_PAIRS {
            return Err("invalid booking roster".into());
        }
        rows.push(row);
    }
    let mut output = Vec::new();
    for row in rows {
        project(&row, &mut output)?;
    }
    Ok(output)
}

#[test]
fn three_record_transfer_requires_a_closed_single_profile() -> Test {
    let half = 0.5_f64.to_bits();
    let unit = format!(
        "T1\t{}\t{}\t{half}\t1673\t{half}\t{half}\t{}\t{}\t{}",
        "a".repeat(64),
        "b".repeat(64),
        "c".repeat(64),
        "d".repeat(64),
        "e".repeat(64)
    );
    let pair = format!("{}\t{}\t{half}\t674", "1".repeat(64), "2".repeat(64));
    let next = unit
        .replace(&"a".repeat(64), &"f".repeat(64))
        .replace(&"c".repeat(64), &"3".repeat(64))
        .replace(&"d".repeat(64), &"4".repeat(64))
        .replace(&"e".repeat(64), &"5".repeat(64));
    let second = next.replace("\t1673\t", "\t1674\t");
    assert!(batch(&format!("{unit}\n{pair}\n")).is_err());
    assert!(batch(&format!("{unit}\n{next}\n")).is_err());
    assert!(
        batch(&format!("{unit}\n{second}\n"))?.starts_with(unit.as_bytes())
    );
    let foreign = second.replace(&"b".repeat(64), &"6".repeat(64));
    assert!(batch(&format!("{unit}\n{foreign}\n")).is_err());
    for bad in [
        unit.replace("T1", "T2"),
        unit.replace(&"c".repeat(64), &"d".repeat(64)),
        unit.replace(&half.to_string(), "0"),
        format!("{unit}\tunexpected"),
    ] {
        assert!(batch(&format!("{bad}\n")).is_err());
    }
    Ok(())
}

#[test]
fn booking_transfer() -> Test {
    if std::env::var_os("AMARTH_REGISTER_BATCH").is_some() {
        let mut input = String::new();
        std::io::stdin()
            .take(MAX_INPUT + 1)
            .read_to_string(&mut input)?;
        let output = batch(&input)?;
        File::create_new("bookings.bin")?.write_all(&output)?;
        return Ok(());
    }

    let row = format!(
        "{}\t{}\t{}\t8673",
        "a".repeat(64),
        "b".repeat(64),
        0.5_f64.to_bits()
    );
    assert!(parse(&format!("{row}\t1")).is_err());
    assert!(batch(&format!("{row}\n{row}\n")).is_err());
    assert!(batch(&row).is_err());
    assert!(!batch(&format!("{row}\n"))?.is_empty());
    let owner = solve(Some(&parse(&row)?))?;
    owner.gate.revoke(Some(Right::Influence))?;
    assert!(journal(&owner).is_err());
    Ok(())
}
