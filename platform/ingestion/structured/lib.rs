//! Shared, bounded syntax validation for the sandbox and Intake.

use std::collections::BTreeSet;
use std::fmt;

use anyhow::{Result, bail, ensure};
use serde::de::{
    DeserializeSeed, Deserializer, Error as _, MapAccess, SeqAccess, Visitor,
};

const MAX_ROWS: usize = 50_000;
const MAX_VALUES: usize = 200_000;
const MAX_DEPTH: usize = 64;

/// Check exactly one admitted syntax without inferring a format from names.
///
/// # Errors
/// Returns a generic failure on unknown media, malformed records, duplicate
/// keys, unsafe spreadsheet formulas or exhausted byte and structure limits.
pub fn check(mime: &str, bytes: &[u8]) -> Result<()> {
    ensure!(
        (1..=32 * 1024 * 1024).contains(&bytes.len()),
        "Invalid structured input size"
    );
    match mime {
        "text/csv" => table(bytes, b','),
        "text/tab-separated-values" => table(bytes, b'\t'),
        "application/json" => json(bytes, false),
        "application/x-ndjson" => json(bytes, true),
        _ => bail!("Unsupported structured input"),
    }
    .map_err(|_| anyhow::anyhow!("Invalid structured input"))
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Field {
    Start,
    Plain,
    Quoted,
    Closing,
}

/// The CSV reader tolerates dangling quotes. Establish a strict grammar and
/// a column limit before allocating an index for each field.
fn framing(bytes: &[u8], delimiter: u8) -> Result<()> {
    let mut field = Field::Start;
    let mut columns = 1;
    for &byte in bytes {
        ensure!(byte >= 32 || matches!(byte, b'\t' | b'\r' | b'\n'));
        if field == Field::Quoted {
            if byte == b'"' {
                field = Field::Closing;
            }
        } else if byte == delimiter {
            field = Field::Start;
            columns += 1;
            ensure!(columns <= 512);
        } else if matches!(byte, b'\n' | b'\r') {
            field = Field::Start;
            columns = 1;
        } else if byte == b'"' {
            ensure!(matches!(field, Field::Start | Field::Closing));
            field = Field::Quoted;
        } else {
            ensure!(field != Field::Closing);
            field = Field::Plain;
        }
    }
    ensure!(field != Field::Quoted);
    Ok(())
}

fn cell(value: &str) -> Result<()> {
    ensure!(value.len() <= 65_536);
    let trimmed = value.trim_start();
    if let Ok(number) = trimmed.parse::<f64>() {
        ensure!(number.is_finite());
    } else {
        ensure!(!trimmed.starts_with(['=', '+', '-', '@']));
    }
    Ok(())
}

fn table(bytes: &[u8], delimiter: u8) -> Result<()> {
    framing(
        bytes.strip_prefix(b"\xef\xbb\xbf").unwrap_or(bytes),
        delimiter,
    )?;
    let mut reader = csv::ReaderBuilder::new()
        .delimiter(delimiter)
        .has_headers(true)
        .from_reader(bytes);
    let headers = reader.headers()?;
    let width = headers.len();
    let mut names = BTreeSet::new();
    ensure!((1..=512).contains(&width));
    for name in headers {
        ensure!(
            (1..=128).contains(&name.len()) &&
                name.trim() == name &&
                !name.chars().any(char::is_control) &&
                names.insert(name)
        );
        cell(name)?;
    }
    let id = headers.iter().position(|name| name == "id");
    let mut identities = BTreeSet::new();
    let mut row = csv::StringRecord::new();
    let mut count = 0;
    while reader.read_record(&mut row)? {
        count += 1;
        ensure!(count <= MAX_ROWS && count * width <= MAX_VALUES);
        for value in &row {
            cell(value)?;
        }
        if let Some(column) = id {
            let id = row
                .get(column)
                .ok_or_else(|| anyhow::anyhow!("Missing row identifier"))?;
            ensure!(!id.trim().is_empty() && identities.insert(id.to_owned()));
        }
    }
    ensure!(count > 0);
    Ok(())
}

#[derive(Default)]
struct Budget {
    identities: BTreeSet<String>,
    rows: usize,
    values: usize,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Shape {
    Root,
    Record,
    Nested,
}

struct Scan<'a> {
    budget: &'a mut Budget,
    depth: usize,
    shape: Shape,
}

impl<'de> DeserializeSeed<'de> for Scan<'_> {
    type Value = ();

    fn deserialize<D: Deserializer<'de>>(
        self,
        deserializer: D,
    ) -> Result<(), D::Error> {
        self.budget.values += 1;
        if self.depth > MAX_DEPTH || self.budget.values > MAX_VALUES {
            return Err(D::Error::custom("JSON structure exceeds limits"));
        }
        deserializer.deserialize_any(self)
    }
}

impl Scan<'_> {
    fn scalar<E: serde::de::Error>(self) -> Result<(), E> {
        if self.shape != Shape::Nested {
            return Err(E::custom("Expected a record"));
        }
        Ok(())
    }
}

impl<'de> Visitor<'de> for Scan<'_> {
    type Value = ();

    fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("bounded JSON records")
    }

    fn visit_unit<E: serde::de::Error>(self) -> Result<(), E> {
        self.scalar()
    }

    fn visit_bool<E: serde::de::Error>(self, _: bool) -> Result<(), E> {
        self.scalar()
    }

    fn visit_str<E: serde::de::Error>(self, _: &str) -> Result<(), E> {
        self.scalar()
    }

    fn visit_f64<E: serde::de::Error>(self, _: f64) -> Result<(), E> {
        self.scalar()
    }

    fn visit_i64<E: serde::de::Error>(self, _: i64) -> Result<(), E> {
        self.scalar()
    }

    fn visit_u64<E: serde::de::Error>(self, _: u64) -> Result<(), E> {
        self.scalar()
    }

    fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<(), A::Error> {
        let row = self.shape != Shape::Nested;
        if row {
            self.budget.rows += 1;
            if self.budget.rows > MAX_ROWS {
                return Err(A::Error::custom("Too many rows"));
            }
        }
        let mut keys = BTreeSet::new();
        let mut identity = None;
        while let Some(key) = map.next_key::<String>()? {
            let identifier = row && key == "id";
            if !keys.insert(key) {
                return Err(A::Error::custom("Duplicate field"));
            }
            if identifier {
                identity = Some(map.next_value::<String>()?);
            } else {
                map.next_value_seed(Scan {
                    budget: self.budget,
                    depth: self.depth + 1,
                    shape: Shape::Nested,
                })?;
            }
        }
        if row {
            // Intake falls back to the zero-based row ordinal when id is
            // absent.
            let id =
                identity.unwrap_or_else(|| (self.budget.rows - 1).to_string());
            if id.trim().is_empty() || !self.budget.identities.insert(id) {
                return Err(A::Error::custom(
                    "Empty or repeated record identifier",
                ));
            }
        }
        Ok(())
    }

    fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<(), A::Error> {
        let shape = match self.shape {
            Shape::Root => Shape::Record,
            Shape::Nested => Shape::Nested,
            Shape::Record => {
                return Err(A::Error::custom("Expected an object"));
            },
        };
        while seq
            .next_element_seed(Scan {
                budget: self.budget,
                depth: self.depth + 1,
                shape,
            })?
            .is_some()
        {}
        Ok(())
    }
}

fn json(bytes: &[u8], lines: bool) -> Result<()> {
    let mut budget = Budget::default();
    let mut parse = |part: &[u8], shape| -> Result<()> {
        let mut decoder = serde_json::Deserializer::from_slice(part);
        Scan {
            budget: &mut budget,
            depth: 0,
            shape,
        }
        .deserialize(&mut decoder)?;
        decoder.end()?;
        Ok(())
    };
    if lines {
        for line in bytes.split(|byte| *byte == b'\n') {
            if !line.trim_ascii().is_empty() {
                parse(line, Shape::Record)?;
            }
        }
    } else {
        parse(bytes, Shape::Root)?;
    }
    ensure!(budget.rows > 0);
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn tables_require_a_unique_header_and_finite_non_formula_content()
    -> Result<()> {
        for (mime, delimiter) in
            [("text/csv", ','), ("text/tab-separated-values", '\t')]
        {
            let input = |text: &str| {
                text.replace(',', &delimiter.to_string()).into_bytes()
            };
            check(mime, &input("id,amount\nabc,-12.5"))?;
            for malformed in [
                "id,\n1,2",
                "a,a\n1,2",
                "id,value\nA,1\nA,2",
                "id,value\n ,1",
                "a,b\n1,NaN",
                "a,b\n1,+inf",
                "a,b\n1,  =EXP(2)",
                "a,b\n1,2,3",
                "a,b\n",
                "a,b\n1,\"open",
            ] {
                assert!(
                    check(mime, &input(malformed)).is_err(),
                    "{malformed}"
                );
            }
            assert!(
                check(
                    mime,
                    &input(&format!("column\n{}", "x".repeat(65_537)))
                )
                .is_err()
            );
        }
        Ok(())
    }

    #[test]
    fn json_requires_distinct_keys_bounded_nesting_and_object_records()
    -> Result<()> {
        let json = "application/json";
        check(
            json,
            br#"[{"id":"a","items":[1,true,null,{"nested":[2]}]}]"#,
        )?;
        check("application/x-ndjson", b"{}\n{\"id\":\"other\"}\n")?;
        for malformed in [
            r#"{"a":1,"a":2}"#,
            r#"[{"nested":{"a":1,"\u0061":2}}]"#,
            r#"{"id":123}"#,
            r#"[{"id":"a"},{"id":"a"}]"#,
            r#"[{"id":"1"},{}]"#,
            r#"[{},{"id":"0"}]"#,
            r#"{} {}"#,
            "[]",
            "[null]",
            "false",
            "[[]]",
        ] {
            assert!(check(json, malformed.as_bytes()).is_err(), "{malformed}");
        }
        assert!(
            check(
                json,
                format!(
                    "{{\"nested\":{}0{}}}",
                    "[".repeat(65),
                    "]".repeat(65)
                )
                .as_bytes()
            )
            .is_err()
        );
        assert!(check("application/x-ndjson", b"[]\n").is_err());
        assert!(
            check(
                "application/x-ndjson",
                br#"{"id":"duplicate"}
{"id":"duplicate"}
"#
            )
            .is_err()
        );
        assert!(
            check("application/x-ndjson", "{}\n".repeat(50_001).as_bytes())
                .is_err()
        );
        Ok(())
    }
}
