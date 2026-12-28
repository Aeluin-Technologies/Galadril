//! Private development host. Only outcome-blind, synthetic pair scores
//! cross into this process. No response or oracle label is accepted.
use std::collections::BTreeSet;
use std::fs::File;
use std::io::{Read, Write};

use li_core::CommitVersion;
use li_storage::ledger::population::handoff::{Archive, BLOCK_BYTES};
use li_storage::ledger::proposals::Right;
use li_storage::postcard_adapter::serialize;

use super::pair::{Booking, Bridge, solve};
use super::{Test, consume_population};
use crate::amarth::journal;

const MAX_PAIRS: usize = 240;
const MAX_INPUT: u64 = 448 * MAX_PAIRS as u64;

fn parse(line: &str) -> Test<Booking<'_>> {
    let collective = line.strip_prefix("T1\t");
    let mut fields = collective.unwrap_or(line).split('\t');
    let input = fields.next().ok_or("missing input")?;
    let model = fields.next().ok_or("missing model")?;
    let bits = fields.next().ok_or("missing score")?.parse::<u64>()?;
    let seed = fields.next().ok_or("missing seed")?.parse::<u64>()?;
    let bridge = if collective.is_some() {
        let mut extra = || -> Test<f64> {
            let value = f64::from_bits(
                fields.next().ok_or("missing score")?.parse::<u64>()?,
            );
            if !(value > 0. && value < 1.) {
                return Err("unavailable comparison".into());
            }
            Ok(value)
        };
        Some(Bridge {
            scores: [extra()?, extra()?],
            roots: [
                fields.next().ok_or("missing 01")?,
                fields.next().ok_or("missing 02")?,
                fields.next().ok_or("missing 12")?,
            ],
        })
    } else {
        None
    };
    let mut distinct = BTreeSet::new();
    for pin in [input, model]
        .into_iter()
        .chain(bridge.iter().flat_map(|b| b.roots))
    {
        if pin.len() != 64 ||
            !distinct.insert(pin) ||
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
        bridge,
    })
}

fn project(row: &Booking<'_>, prefix: &str, output: &mut Vec<u8>) -> Test {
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
            if bytes.len() > BLOCK_BYTES {
                return Err("oversized booking".into());
            }
            if row.bridge.is_some() {
                super::triad::write_summary(
                    &received,
                    prefix,
                    blake3::Hash::from(view.digest),
                    bytes.len(),
                    output,
                )?;
                output.write_all(&bytes)?;
                return Ok(());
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
    let mut seeds = BTreeSet::new();
    let mut evidence = BTreeSet::new();
    let mut context = None;
    let mut rows = Vec::new();
    for line in input.lines() {
        let row = parse(line)?;
        let signature = (row.bridge.is_some(), row.model);
        if line.len() > 447 ||
            !seen.insert(row.input) ||
            seen.len() > MAX_PAIRS ||
            !seeds.insert(row.seed) ||
            *context.get_or_insert(signature) != signature ||
            row.bridge
                .iter()
                .flat_map(|b| b.roots)
                .any(|root| !evidence.insert(root))
        {
            return Err("invalid booking roster".into());
        }
        rows.push((row, line));
    }
    let mut output = Vec::new();
    for (row, line) in rows {
        project(&row, line, &mut output)?;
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
