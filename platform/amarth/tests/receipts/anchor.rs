//! Offline manifest for the synthetic LI journal. The GOL receipt commits
//! to original bytes, including every dependency and unselected partition.

use galadril_ontology::knowledge::{Partition, ResultKind};
use serde::Deserialize;
use sha2::{Digest, Sha256};
use study_receipts::{Evidence, Occurrence};

use super::{Error, Study, inspect};

const PROTOCOL: &[u8] = include_bytes!("../../IDENTITY_STUDY.md");

// Decode only the occurrences of an independently pinned replay. Never
// derive either the expected roster or a permission from submitted JSON.
#[derive(Deserialize)]
struct Export {
    proposal: Proposal,
}

#[derive(Deserialize)]
struct Proposal {
    observations: [Reference; 3],
    basis: Basis,
}

#[derive(Deserialize)]
struct Basis {
    evidence: [Reference; 3],
    dependencies: [Reference; 4],
}

#[derive(Deserialize)]
struct Reference {
    tenant: String,
    issuer: [String; 4],
    kind: u8,
    key: String,
    revision: String,
}

fn occurrences(source: &[u8]) -> Result<Vec<Occurrence>, Error> {
    let Export { proposal } = serde_json::from_slice(source)?;
    let records = proposal
        .observations
        .into_iter()
        .chain(proposal.basis.evidence)
        .chain(proposal.basis.dependencies);
    records
        .map(|r| {
            if r.tenant != "tenantA" ||
                r.issuer != ["li", "node", "view", "study"]
            {
                return Err("unreviewed origin".into());
            }
            let name = serde_json::to_vec(&(
                r.tenant, r.issuer, r.kind, r.key, r.revision,
            ))?;
            Ok(Sha256::digest(name).into())
        })
        .collect()
}

pub(super) fn inspect_cut(
    cut: &str,
    raw: &[u8],
) -> Result<Vec<ResultKind>, Error> {
    let (source, pin, run): (&[u8], _, _) = match cut {
        "anchor-1" => (
            include_bytes!("../fixtures/anchor-1.json"),
            "f0b0507cdb295f90bcbdc42bbbe1966b9fa9aa29fef229d0bb8594a53c9c3793",
            "first",
        ),
        "anchor-2" => (
            include_bytes!("../fixtures/anchor-2.json"),
            "6f3a178293ba802292f1162ae06881f3cfdc39fb48dcc861a98c50d297b89ec3",
            "correction",
        ),
        _ => return Err("unknown cut".into()),
    };
    let digest = Sha256::digest(source);
    if format!("{digest:x}") != pin ||
        format!("{:x}", Sha256::digest(PROTOCOL)) !=
            "0edddb7609fa0e28635b796c188c397b0dcffe1fa610ed23563a31ca5f0e8dee"
    {
        return Err("unreviewed study".into());
    }
    let roster = occurrences(source)?;
    let original = Evidence {
        source,
        plan: PROTOCOL,
        archive: source,
        roster: &roster,
        selection: &roster,
    };
    let study = Study {
        subject: ("li.identity", "ResolutionQuestion"),
        run,
        count: 10,
        // The offline host binds the LI read guard to this synthetic
        // partition. Its fixed grant cannot authorize a service operation.
        control: Sha256::new()
            .chain_update(b"li.read/tenantA/view@1/audit/laboratory/")
            .chain_update(digest)
            .finalize()
            .into(),
        partition: Partition::new(
            Sha256::digest(b"tenantA").into(),
            digest.into(),
        )?,
        kinds: &["IdentityHypothesis"],
        classification: galadril_ontology::Classification::Restricted,
        seal_override: None,
    };
    inspect(
        &study,
        original,
        Evidence {
            archive: raw,
            ..original
        },
    )
}
