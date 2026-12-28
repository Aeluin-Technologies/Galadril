//! Test-only projection of public administrative roles. No observation input.
#![forbid(unsafe_code)]

use std::io::{self, Write};

use galadril_ontology::deduction::{Engine, Reference, Scope, verify};
use galadril_ontology::rules::{Polarity, Program};

type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;

const RULES: &str = "
    domain Role = cohort_code | region_code | birth_code | issue_code;
    domain Column = First | Second | Third | Fourth;
    input Intake(Role);
    input Receipt(Column, Role);
    output Compatible(Role, Column);
    rule align: Compatible(?r, ?c) :- Intake(?r), Receipt(?c, ?r);
";
const INTAKE: [&str; 3] = ["cohort_code", "region_code", "birth_code"];
const COLUMNS: [&str; 4] = ["First", "Second", "Third", "Fourth"];
const RECEIPTS: [[&str; 4]; 2] = [
    ["cohort_code", "region_code", "birth_code", "issue_code"],
    ["cohort_code", "region_code", "issue_code", "birth_code"],
];

fn align(program: &Program, receipt: [&str; 4]) -> Result<[usize; 3]> {
    let mut facts = Vec::new();
    for field in INTAKE {
        facts.push(program.atom("Intake", &[field], Polarity::Support)?);
    }
    for (column, field) in COLUMNS.into_iter().zip(receipt) {
        facts.push(program.atom(
            "Receipt",
            &[column, field],
            Polarity::Support,
        )?);
    }
    let scope = Scope::new([1; 32], program.digest()?, 1)?;
    let snapshot = program.snapshot(scope, &facts)?;
    let model = verify(&snapshot, &Reference.derive(&snapshot)?)?;
    let mut projection = [0; 3];
    for (field, index) in INTAKE.into_iter().zip(&mut projection) {
        let mut matched = None;
        for (i, column) in COLUMNS.into_iter().enumerate() {
            let pair = [field, column];
            let atom = program.atom("Compatible", &pair, Polarity::Support)?;
            if model.contains(atom) && matched.replace(i).is_some() {
                return Err("ambiguous register field".into());
            }
        }
        *index = matched.ok_or("incomplete register layout")?;
    }
    Ok(projection)
}

fn profile() -> Result<Vec<u8>> {
    let program = Program::compile(RULES)?;
    let mut rows = Vec::new();
    for (layout, receipt) in RECEIPTS.into_iter().enumerate() {
        let [cohort, region, birth] = align(&program, receipt)?;
        writeln!(rows, "{layout}\t{cohort}\t{region}\t{birth}")?;
    }
    Ok(rows)
}

fn main() -> Result<()> {
    io::stdout().lock().write_all(&profile()?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::{Program, RULES, Result, align, profile};

    #[test]
    fn both_layouts_exclude_issuance() -> Result<()> {
        assert_eq!(profile()?, b"0\t0\t1\t2\n1\t0\t1\t3\n");
        Ok(())
    }

    #[test]
    fn a_field_role_must_have_one_unambiguous_position() -> Result<()> {
        let program = Program::compile(RULES)?;
        for role in ["issue_code", "birth_code", "unknown"] {
            assert!(
                align(&program, ["cohort_code", "region_code", role, role])
                    .is_err()
            );
        }
        Ok(())
    }

    #[test]
    fn projection_follows_roles_under_every_permutation() -> Result<()> {
        let program = Program::compile(RULES)?;
        for cohort in 0..4 {
            for region in 0..4 {
                for birth in 0..4 {
                    if cohort == region || cohort == birth || region == birth {
                        continue;
                    }
                    let fields = std::array::from_fn(|i| match i {
                        _ if i == cohort => "cohort_code",
                        _ if i == region => "region_code",
                        _ if i == birth => "birth_code",
                        _ => "issue_code",
                    });
                    assert_eq!(
                        align(&program, fields)?,
                        [cohort, region, birth]
                    );
                }
            }
        }
        Ok(())
    }
}
