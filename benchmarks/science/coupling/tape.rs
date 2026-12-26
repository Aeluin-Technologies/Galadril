//! Strict decoder for exactly two producer generations and one paired tape.

use super::Test;

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Matching {
    Straight,
    Crossed,
}

impl Matching {
    pub fn first(self) -> bool {
        self == Self::Straight
    }

    pub fn labels(self) -> &'static str {
        match self {
            Self::Straight => "0101",
            Self::Crossed => "0110",
        }
    }
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Run {
    pub revision: u64,
    pub root: &'static str,
    pub quarters: [u32; 2],
    pub draws: Vec<Matching>,
}

impl Run {
    pub fn scenarios(&self) -> [(Matching, u32); 2] {
        let [a, b] = self.quarters;
        [(Matching::Straight, a), (Matching::Crossed, b)]
    }
}

fn word(i: u64) -> u64 {
    let mut z = 42u64.wrapping_add(0x9e3779b97f4a7c15u64.wrapping_mul(i + 1));
    z = (z ^ (z >> 30)).wrapping_mul(0xbf58476d1ce4e5b9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94d049bb133111eb);
    (z ^ (z >> 31)) >> 12
}

fn quantile(bits: u64, quarters: u32) -> Matching {
    if bits < (u64::from(quarters) << 50) {
        Matching::Straight
    } else {
        Matching::Crossed
    }
}

fn support(
    lines: &mut std::str::SplitTerminator<'_, char>,
    partition: Matching,
) -> Test<u32> {
    let line = lines.next().ok_or("missing support")?;
    let weight = line
        .strip_prefix("support ")
        .and_then(|s| s.strip_prefix(partition.labels()))
        .ok_or("partition order")?;
    match weight {
        " 0.75" => Ok(3),
        " 0.25" => Ok(1),
        _ => Err("invalid exact mass".into()),
    }
}

fn parse_run(
    lines: &mut std::str::SplitTerminator<'_, char>,
    revision: u64,
) -> Test<Run> {
    let (header, root, expected) = match revision {
        1 => (
            "run 1 g1 none X1 match1 match-v1 3 1 finite-exhaustive 1e-12 0",
            "X1",
            [3, 1],
        ),
        2 => (
            "run 2 g2 1 X2 match2 match-v1 1 3 finite-exhaustive 1e-12 0",
            "X2",
            [1, 3],
        ),
        _ => return Err("unknown generation".into()),
    };
    if lines.next() != Some(header) {
        return Err("incompatible generation".into());
    }
    let first = support(lines, Matching::Straight)?;
    let second = support(lines, Matching::Crossed)?;
    if [first, second] != expected {
        return Err("wrong cut weights".into());
    }
    let mut draws = Vec::with_capacity(1024);
    for i in 0..1024 {
        let line = lines.next().ok_or("truncated draws")?;
        let label = line
            .strip_prefix(&format!("draw {i} "))
            .and_then(|s| s.strip_suffix(" 0.0009765625"))
            .ok_or("wrong ordinal or draw weight")?;
        let draw = match label {
            "0101" => Matching::Straight,
            "0110" => Matching::Crossed,
            _ => return Err("non-bijective draw".into()),
        };
        if draw != quantile(word(i), first) {
            return Err("draw disagrees with producer tape".into());
        }
        draws.push(draw);
    }
    Ok(Run {
        revision,
        root,
        quarters: [first, second],
        draws,
    })
}

pub fn read(raw: &str) -> Test<[Run; 2]> {
    if raw.len() > 96 * 1024 || !raw.is_ascii() || !raw.ends_with('\n') {
        return Err("invalid envelope".into());
    }
    let mut lines = raw.split_terminator('\n');
    if lines.next() !=
        Some(
            "li-cut-fixture-v1 0 local-synthetic A0 A1 B0 B1 states-none splitmix64-42-cdf52-v1",
        )
    {
        return Err("unsupported profile".into());
    }
    let runs = [parse_run(&mut lines, 1)?, parse_run(&mut lines, 2)?];
    if lines.next().is_some() {
        return Err("trailing data".into());
    }
    Ok(runs)
}

#[test]
fn exact_boundary_enters_the_second_interval() {
    for mass in [1, 3] {
        let limit = u64::from(mass) << 50;
        assert_eq!(quantile(limit - 1, mass), Matching::Straight);
        assert_eq!(quantile(limit, mass), Matching::Crossed);
    }
}
