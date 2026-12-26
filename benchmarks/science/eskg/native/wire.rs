//! Strict LF-delimited, single-projection benchmark frames.
use std::io::{BufRead, Read};

use super::{Arm, Error, Key};

const D: usize = 1024;
pub(super) const LIMIT: usize = 150_000;

pub(super) struct Row {
    pub tokens: Vec<Key>,
    pub vector: Vec<f64>,
}

pub(super) struct Corpus {
    pub rows: Vec<Row>,
    pub dimensions: usize,
}

fn line(input: &mut impl BufRead, limit: usize) -> Result<String, Error> {
    let maximum = u64::try_from(limit).map_err(|_| Error::Budget)?;
    let mut text = String::new();
    input
        .take(maximum + 1)
        .read_line(&mut text)
        .map_err(|_| Error::InvalidTuple)?;
    if text.pop() != Some('\n') ||
        text.contains('\r') ||
        text.trim().is_empty()
    {
        return Err(Error::InvalidTuple);
    }
    Ok(text)
}

fn vector(input: &mut impl BufRead, arm: Arm) -> Result<Vec<f64>, Error> {
    if arm == Arm::Bm25 {
        // Index requires a nonempty vector even for lexical-only access.
        return Ok(vec![0.]);
    }
    let text = line(input, D * 32)?;
    let mut values = Vec::with_capacity(D);
    for value in text.split(' ') {
        if values.len() == D {
            return Err(Error::InvalidTuple);
        }
        values.push(value.parse::<f64>().map_err(|_| Error::InvalidTuple)?);
    }
    let squared = values.iter().map(|v| v * v).sum::<f64>();
    if values.len() != D || !squared.is_finite() || (squared - 1.).abs() > 1e-5
    {
        return Err(Error::InvalidTuple);
    }
    Ok(values)
}

fn tokens(text: &str, budget: usize) -> Result<Vec<Key>, Error> {
    let mut result = Vec::new();
    for word in text
        .to_lowercase()
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| (2..=64).contains(&w.len()))
    {
        if result.len() == budget {
            return Err(Error::Budget);
        }
        result.push(Key::new(word)?);
    }
    Ok(result)
}

impl Corpus {
    pub(super) fn read(
        input: &mut impl BufRead,
        arm: Arm,
    ) -> Result<Self, Error> {
        let header = line(input, 16)?;
        let (count, shape) =
            header.split_once(' ').ok_or(Error::InvalidTuple)?;
        let n = count.parse::<usize>().map_err(|_| Error::InvalidTuple)?;
        if !(1..=128).contains(&n) {
            return Err(Error::Budget);
        }
        let dimensions = match (arm, shape) {
            (Arm::Bm25, "0") => 1,
            (Arm::Walk | Arm::Seeds, "1024") => D,
            _ => return Err(Error::InvalidTuple),
        };
        let mut remaining = LIMIT
            .checked_sub((dimensions + 1) * n)
            .ok_or(Error::Budget)?;
        let mut rows = Vec::with_capacity(n);
        for _ in 0..n {
            let text = line(input, 4 * 16_384)?;
            if text.chars().count() > 16_384 {
                return Err(Error::Budget);
            }
            let tokens = tokens(&text, remaining)?;
            remaining -= tokens.len();
            rows.push(Row {
                tokens,
                vector: vector(input, arm)?,
            });
        }
        Ok(Self { rows, dimensions })
    }
}

pub(super) fn query(input: &mut impl BufRead, arm: Arm) -> Result<Row, Error> {
    let text = line(input, 4 * 2048)?;
    if text.chars().count() > 2048 {
        return Err(Error::Budget);
    }
    let row = Row {
        tokens: tokens(&text, LIMIT)?,
        vector: vector(input, arm)?,
    };
    if !input.fill_buf().map_err(|_| Error::Unavailable)?.is_empty() {
        return Err(Error::InvalidTuple);
    }
    Ok(row)
}
