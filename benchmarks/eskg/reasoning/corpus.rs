//! Compact export of the verified finite oracle, including all substitutions.

use super::*;

#[derive(Default)]
pub(super) struct Masks {
    pub(super) edge: u64,
    pub(super) opposed: u64,
    pub(super) reach: u64,
    pub(super) refuted: u64,
    pub(super) extensions: u64,
}

fn node(value: &str) -> Result<u32> {
    match value {
        "A" => Ok(0),
        "B" => Ok(1),
        "C" => Ok(2),
        "D" => Ok(3),
        _ => anyhow::bail!("unexpected corpus node"),
    }
}

pub(super) fn masks(program: &Program, model: &Model) -> Result<Masks> {
    let mut result = Masks::default();
    for &atom in model.atoms() {
        let tuple = program.tuple(atom).context("missing corpus tuple")?;
        let [source, target] = tuple.values() else {
            anyhow::bail!("unexpected tuple arity")
        };
        let bit = 1 << (4 * node(source)? + node(target)?);
        match (tuple.predicate(), tuple.polarity()) {
            ("Edge", Polarity::Support) => result.edge |= bit,
            ("Edge", Polarity::Refute) => result.opposed |= bit,
            ("Reach", Polarity::Support) => result.reach |= bit,
            ("Reach", Polarity::Refute) => result.refuted |= bit,
            _ => anyhow::bail!("unknown corpus predicate"),
        }
    }

    let mut seeds = 0;
    let mut negatives = 0;
    for &id in model.supports() {
        let source = program.origin(id).context("missing grounding")?;
        let bind = |variable: &str| {
            node(source.bindings().get(variable).context("missing binding")?)
        };
        let pair = 4 * bind("x")? + bind("y")?;
        match source.rule() {
            "seed" => seeds |= 1_u64 << pair,
            "negative" => negatives |= 1_u64 << pair,
            "step" => result.extensions |= 1_u64 << (4 * pair + bind("z")?),
            _ => anyhow::bail!("unknown ground rule"),
        }
    }
    ensure!(
        seeds == result.edge && negatives == result.opposed,
        "seed coverage mismatch"
    );
    Ok(result)
}
