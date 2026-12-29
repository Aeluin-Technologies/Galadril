//! Parse a closed, strictly ordered fixture. Retain the exact source line.

use eskg_core::{Error, Extent, Mode, Polarity};

use super::LIMIT;

#[derive(Clone, Copy, Eq, PartialEq)]
pub(super) struct Tuple<'a> {
    pub predicate: &'a str,
    pub subject: &'a str,
    pub object: &'a str,
    pub context: &'a str,
    pub sign: Polarity,
    pub extent: Extent,
    pub mode: Mode,
}

#[derive(Clone, Copy)]
pub(super) struct Row<'a> {
    pub generation: u64,
    pub key: &'a str,
    pub retired: bool,
    pub tuple: Tuple<'a>,
    pub source: &'a str,
    pub raw: &'a str,
}

pub(super) struct Batch<'a> {
    pub cut: u64,
    pub valid: i64,
    pub denied: Option<&'a str>,
    pub rows: Vec<Row<'a>>,
}

fn fields<const N: usize>(raw: &str) -> Result<[&str; N], Error> {
    raw.split('\t')
        .collect::<Vec<_>>()
        .try_into()
        .map_err(|_| Error::InvalidTuple)
}

fn token(raw: &str) -> Result<&str, Error> {
    if raw.len() > 32
        || !raw.starts_with(|c: char| c.is_ascii_lowercase())
        || !raw
            .bytes()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'_')
    {
        return Err(Error::InvalidKey);
    }
    Ok(raw)
}

fn number(raw: &str, maximum: u8) -> Result<u8, Error> {
    let value = raw.parse::<u8>().map_err(|_| Error::InvalidTuple)?;
    if value == 0 || value > maximum || raw != value.to_string() {
        return Err(Error::InvalidTuple);
    }
    Ok(value)
}

impl<'a> Row<'a> {
    fn parse(raw: &'a str) -> Result<Self, Error> {
        let [
            generation,
            key,
            op,
            predicate,
            subject,
            object,
            context,
            sign,
            begin,
            end,
            source,
        ] = fields(raw)?;
        let retired = match op {
            "put" => false,
            "drop" => true,
            _ => return Err(Error::InvalidTuple),
        };
        let mode = match predicate {
            "edge" | "candidate" | "invariant" => Mode::Hypothesis,
            "relation" => Mode::Statement,
            "observe" => Mode::Observation,
            _ => return Err(Error::InvalidTuple),
        };
        let sign = match sign {
            "pos" => Polarity::Positive,
            "neg" => Polarity::Negative,
            _ => return Err(Error::InvalidTuple),
        };
        if source == "none" {
            return Err(Error::InvalidKey);
        }
        Ok(Self {
            generation: number(generation, 8)?.into(),
            key: token(key)?,
            retired,
            tuple: Tuple {
                predicate,
                subject: token(subject)?,
                object: token(object)?,
                context: token(context)?,
                sign,
                extent: Extent::period(
                    number(begin, 101)?.into(),
                    number(end, 101)?.into(),
                )?,
                mode,
            },
            source: token(source)?,
            raw,
        })
    }
}

impl<'a> Batch<'a> {
    pub(super) fn parse(frame: &'a str) -> Result<Self, Error> {
        if frame.len() > LIMIT || !frame.is_ascii() {
            return Err(Error::Budget);
        }
        let mut lines = frame
            .strip_suffix('\n')
            .ok_or(Error::InvalidTuple)?
            .split('\n');
        let [cut, valid, denied] =
            fields(lines.next().ok_or(Error::InvalidTuple)?)?;
        let cut = u64::from(number(cut, 8)?);
        let mut rows = Vec::new();
        let mut last = (0, "");
        for line in lines {
            if rows.len() == 64 {
                return Err(Error::Budget);
            }
            let row = Row::parse(line)?;
            let order = (row.generation, row.key);
            if order <= last || row.generation > last.0 + 1 {
                return Err(Error::Conflict);
            }
            last = order;
            rows.push(row);
        }
        if cut > last.0 {
            return Err(Error::Unavailable);
        }
        Ok(Self {
            cut,
            valid: number(valid, 100)?.into(),
            denied: (denied != "none").then_some(token(denied)?),
            rows,
        })
    }
}
