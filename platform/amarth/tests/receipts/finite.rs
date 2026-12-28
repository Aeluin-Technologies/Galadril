//! Offline identification panel. The host pins the accepted numerical replay
//! independently of the bytes presented during the new GOL read.

use std::io::Read;

use galadril_ontology::Classification;
use galadril_ontology::knowledge::{Partition, ResultKind};
use sha2::{Digest, Sha256};
use study_receipts::{Evidence, Occurrence};

use super::{Error, ReadRefusal, Study, inspect};

const PLAN: &[u8] = include_bytes!("../fixtures/finite-v1.md");
const TABLES: usize = 2048;
const WIDTH: usize = 64;

fn field(
    reader: &mut impl Read,
    length: usize,
    expected: &str,
) -> Result<Vec<u8>, Error> {
    let mut bytes = vec![0; length];
    reader.read_exact(&mut bytes)?;
    if format!("{:x}", Sha256::digest(&bytes)) != expected {
        return Err("unreviewed finite artifact".into());
    }
    Ok(bytes)
}

fn roster(tables: &[u8]) -> Result<Vec<Occurrence>, Error> {
    let (rows, remainder) = tables.as_chunks::<WIDTH>();
    if rows.len() != TABLES || !remainder.is_empty() {
        return Err("incomplete finite roster".into());
    }
    rows.iter()
        .enumerate()
        .map(|(index, table)| {
            Ok(Sha256::new()
                .chain_update(b"amarth.finite.v1/table/")
                .chain_update(u32::try_from(index)?.to_be_bytes())
                .chain_update(table)
                .finalize()
                .into())
        })
        .collect()
}

// Resolve one occurrence per six-query group from the actual native output.
// The host's independent roster follows source table order.
fn selected(
    archive: &[u8],
    roots: &[Occurrence],
) -> Result<Vec<Occurrence>, Error> {
    std::str::from_utf8(archive)?
        .lines()
        .step_by(6)
        .map(|row| {
            let mut fields = row.split(':');
            let mask = fields.next().ok_or("missing mask")?.parse::<u16>()?;
            let offset = match fields.next() {
                Some("2") => 0,
                Some("3") => 1,
                _ => return Err("invalid offset".into()),
            };
            roots
                .get(usize::from(mask) * 2 + offset)
                .copied()
                .ok_or_else(|| "unknown table".into())
        })
        .collect()
}

/// Review one complete identification panel using the existing controlled
/// Read and Release callbacks. The scientific comparison runs upstream.
///
/// # Errors
/// Rejects framing errors, changed artifacts, a different selection or any
/// failed GOL obligation. This fixture has no external authorization powers.
pub fn review_finite(mut reader: impl Read) -> Result<(), Error> {
    let protocol_digest = format!("{:x}", Sha256::digest(PLAN));
    let expected =
        "9d42e8a0f37eb795661ef00a5a39322a64e44a8c790961968cf387e45e1fdeee";
    if protocol_digest != expected {
        return Err("changed finite protocol".into());
    }
    let source = field(
        &mut reader,
        TABLES * WIDTH,
        "d01b07108b884fd810ca7b0dd737c29881b87f8d01a0e9fcf0465a19c08a2e9a",
    )?;
    let exact = field(
        &mut reader,
        366_736,
        "69bb1c2249b4d0f1f5aa4ec9a4e763e4f6ee73f936f7561466db83ec91411267",
    )?;
    let archive = field(
        &mut reader,
        524_547,
        "79724bb463d724efec4c5d4025f4fad5e868c871d60eb77d11efef9f44d12bda",
    )?;
    if reader.read(&mut [0])? != 0 {
        return Err("trailing finite evidence".into());
    }

    let roots = roster(&source)?;
    let admitted = Evidence {
        source: &source,
        plan: PLAN,
        archive: &archive,
        roster: &roots,
        selection: &roots,
    };
    let study = Study {
        subject: ("study.finite", "IdentificationPanel"),
        run: "finite_v1",
        count: u32::try_from(TABLES)?,
        partition: Partition::new(
            Sha256::digest(b"finite-fixture").into(),
            Sha256::digest(admitted.canonical()?).into(),
        )?,
        control: Sha256::new()
            .chain_update(b"amarth.finite.v1/audit/laboratory/")
            .chain_update(Sha256::digest(&exact))
            .finalize()
            .into(),
        classification: Classification::Restricted,
        kinds: &["Identification"],
        seal_override: None,
    };
    let mut selection = selected(&archive, &roots)?;
    let proposed = Evidence {
        selection: &selection,
        ..admitted
    };
    if inspect(&study, admitted, proposed)? != [ResultKind::Identification] {
        return Err("unexpected scientific role".into());
    }
    // A permutation retains the same authorization set. The reviewed GOL
    // presentation must still reject the changed selection order.
    selection.reverse();
    let altered = Evidence {
        selection: &selection,
        ..admitted
    };
    match inspect(&study, admitted, altered) {
        Err(reason) if reason.is::<ReadRefusal>() => Ok(()),
        Err(reason) => Err(reason),
        Ok(_) => Err("reordered selection accepted".into()),
    }
}
